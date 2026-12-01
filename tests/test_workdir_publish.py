"""workdir.py publish: every branch of the state machine, and the ownership
safety guarantee (a bad pointer never reaches a copy or a delete)."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "skills" / "literature-review" / "scripts"))
import workdir as wd  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(h / ".claude"))
    monkeypatch.delenv("PHILLIT_WORKDIR", raising=False)
    return h


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "ws"
    (w / ".claude").mkdir(parents=True)
    (w / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"allow": [wd.ALLOW_RULE]}}), encoding="utf-8")
    return w.resolve()


@pytest.fixture
def plain(tmp_path):
    """A workspace WITHOUT the allow rule: reviews run in place."""
    w = tmp_path / "plain-ws"
    w.mkdir()
    return w.resolve()


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as e:  # Windows without Developer Mode or elevation
        pytest.skip(f"symlinks need privileges here: {e}")


def _review(ws, name="topic"):
    wd.cmd_init(ws, name)
    local = wd.local_workdir(ws, name)
    (local / f"literature-review-{name}.md").write_text("# Review\n", encoding="utf-8")
    (local / f"literature-{name}.bib").write_text("@misc{a, title={A}}\n", encoding="utf-8")
    (local / "intermediate_files" / "json").mkdir()
    (local / "intermediate_files" / "json" / "s2_d1.json").write_text("{}", encoding="utf-8")
    return local


def _snapshot(*roots):
    return sorted((p.as_posix(), p.read_bytes() if p.is_file() else None)
                  for r in roots if r.exists() for p in r.rglob("*"))


def test_publish_fresh(home, ws):
    local = _review(ws)
    out = wd.cmd_publish(ws, abandon=False)
    dest = ws / "reviews" / "topic"
    assert out["state"] == "published" and out["files"] == 3
    assert (dest / "literature-review-topic.md").read_text(encoding="utf-8") == "# Review\n"
    assert (dest / "intermediate_files" / "json" / "s2_d1.json").is_file()
    marker = json.loads(wd.meta_path(dest).read_text(encoding="utf-8"))
    assert set(marker) == {"format", "review_id", "name", "state", "published"}
    assert marker["state"] == "published"
    assert wd.read_pointer(ws) is None
    assert not local.exists()


def test_destination_marker_holds_no_host_and_no_path(home, ws):
    _review(ws)
    wd.cmd_publish(ws, abandon=False)
    text = wd.meta_path(ws / "reviews" / "topic").read_text(encoding="utf-8")
    assert set(json.loads(text)) == {"format", "review_id", "name", "state", "published"}
    assert str(home) not in text and ws.as_posix() not in text


def test_publish_abandon_local(home, ws):
    _review(ws)
    out = wd.cmd_publish(ws, abandon=True)
    assert out["state"] == "abandoned"
    assert json.loads(wd.meta_path(ws / "reviews" / "topic").read_text(encoding="utf-8"))["state"] == "abandoned"
    # an abandoned local review is resumable in place afterwards
    (ws / "reviews" / "topic" / "task-progress.md").write_text("x", encoding="utf-8")
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"


def test_publish_inplace_archives_the_pointer(home, tmp_path):
    w = tmp_path / "plain"
    w.mkdir()
    wd.cmd_init(w.resolve(), "topic")  # no rule: in place
    out = wd.cmd_publish(w.resolve(), abandon=False)
    assert out == {"mode": "inplace", "state": "published",
                   "published_to": (w.resolve() / "reviews" / "topic").as_posix()}
    assert (w / "reviews" / "topic" / "intermediate_files" / ".completed-review").read_text(
        encoding="utf-8") == "reviews/topic\n"
    assert not (w / "reviews" / ".active-review").exists()


def test_publish_inplace_abandon_keeps_the_review_in_place(home, tmp_path):
    w = (tmp_path / "plain")
    w.mkdir()
    wd.cmd_init(w.resolve(), "topic")
    wd.cmd_publish(w.resolve(), abandon=True)
    assert not (w / "reviews" / ".active-review").exists()
    assert (w / "reviews" / "topic").is_dir()


def test_publish_without_pointer_names_activate(home, ws):
    with pytest.raises(wd.Refusal, match="activate"):
        wd.cmd_publish(ws, abandon=False)


def test_interrupted_copy_rerun_completes(home, ws, monkeypatch):
    local = _review(ws)
    real = wd._copy_file
    calls = {"n": 0}

    def dying(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk went away")
        real(src, dst)

    monkeypatch.setattr(wd, "_copy_file", dying)
    with pytest.raises(OSError):
        wd.cmd_publish(ws, abandon=False)
    assert wd.read_pointer(ws) is not None and local.exists()
    monkeypatch.setattr(wd, "_copy_file", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not local.exists()


def test_source_is_authoritative_over_a_stale_partial_copy(home, ws):
    local = _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    wd._copy_file(wd.meta_path(local), wd.meta_path(dest))
    (dest / "literature-review-topic.md").write_text("stale", encoding="utf-8")
    wd.cmd_publish(ws, abandon=False)
    assert (dest / "literature-review-topic.md").read_text(encoding="utf-8") == "# Review\n"


def test_publish_removes_files_only_the_destination_holds(home, ws):
    # An uncommitted destination carrying this review's metadata is provably
    # ours, and the source is authoritative: a destination-only file goes.
    local = _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    wd._copy_file(wd.meta_path(local), wd.meta_path(dest))
    (dest / "unexpected.txt").write_text("x", encoding="utf-8")
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not (dest / "unexpected.txt").exists()
    assert wd.read_pointer(ws) is None and not local.exists()


def test_a_file_removed_during_the_copy_is_dropped_on_the_rerun(home, ws, monkeypatch):
    local = _review(ws)
    src = local / "intermediate_files" / "json" / "s2_d1.json"
    real = wd._copy_file

    def copy_then_remove(s, d):
        real(s, d)
        if s == src:
            s.unlink()  # renamed away by the review after its copy

    monkeypatch.setattr(wd, "_copy_file", copy_then_remove)
    with pytest.raises(wd.Refusal) as e:
        wd.cmd_publish(ws, abandon=False)
    assert "intermediate_files/json/s2_d1.json" in e.value.extra["changed_during_copy"]
    monkeypatch.setattr(wd, "_copy_file", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not (ws / "reviews" / "topic" / "intermediate_files" / "json" / "s2_d1.json").exists()


def test_os_clutter_in_a_half_published_destination_is_removed(home, ws, monkeypatch):
    _review(ws)
    real = wd._copy_file
    calls = {"n": 0}

    def dying(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk went away")
        real(src, dst)

    monkeypatch.setattr(wd, "_copy_file", dying)
    with pytest.raises(OSError):
        wd.cmd_publish(ws, abandon=False)
    dest = ws / "reviews" / "topic"
    (dest / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")  # a file manager looked in
    monkeypatch.setattr(wd, "_copy_file", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not (dest / ".DS_Store").exists()


def test_a_destination_holding_only_clutter_and_a_stale_temp_is_not_foreign(home, ws):
    local = _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    (dest / "intermediate_files" / ".phillit-review.json.4182.tmp").write_text("{", encoding="utf-8")
    (dest / ".DS_Store").write_bytes(b"\x00")
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not (dest / ".DS_Store").exists()
    assert not list((dest / "intermediate_files").glob("*.tmp"))
    assert not local.exists()


def test_publish_through_a_linked_reviews_folder(home, ws, tmp_path):
    # A linked workspace reviews/ is the user's own layout; no delete touches it.
    real_reviews = tmp_path / "real-reviews"
    real_reviews.mkdir()
    _symlink(ws / "reviews", real_reviews)
    local = _review(ws)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert (real_reviews / "topic" / "literature-review-topic.md").is_file()
    assert not local.exists() and wd.read_pointer(ws) is None


def test_publish_refuses_a_foreign_destination(home, ws):
    _review(ws)
    dest = ws / "reviews" / "topic"
    dest.mkdir(parents=True)
    (dest / "someone-elses.md").write_text("x", encoding="utf-8")
    before = _snapshot(dest, wd.local_root())
    with pytest.raises(wd.Refusal, match="not this review"):
        wd.cmd_publish(ws, abandon=False)
    assert _snapshot(dest, wd.local_root()) == before


@pytest.mark.parametrize("stage", ["intact", "half-deleted", "gone"])
def test_crash_after_commit_recovers(home, ws, stage):
    local = _review(ws)
    ptr = wd.read_pointer(ws)
    real_remove = wd.remove_pointer
    wd.remove_pointer = lambda w: (_ for _ in ()).throw(OSError("crash"))
    try:
        with pytest.raises(OSError):
            wd.cmd_publish(ws, abandon=False)
    finally:
        wd.remove_pointer = real_remove
    assert wd.cmd_status(ws)["committed"] is True
    if stage == "half-deleted":
        (local / "literature-topic.bib").unlink()
    elif stage == "gone":
        wd.delete_workdir(local)
    out = wd.cmd_publish(ws, abandon=False)
    assert out["state"] == "published"
    assert wd.read_pointer(ws) is None and not local.exists()
    assert ptr["review_id"] == json.loads(wd.meta_path(ws / "reviews" / "topic").read_text(encoding="utf-8"))["review_id"]


def test_recovery_refuses_a_working_dir_edited_after_commit(home, ws):
    local = _review(ws)
    real_remove = wd.remove_pointer
    wd.remove_pointer = lambda w: (_ for _ in ()).throw(OSError("crash"))
    try:
        with pytest.raises(OSError):
            wd.cmd_publish(ws, abandon=False)
    finally:
        wd.remove_pointer = real_remove
    (local / "literature-review-topic.md").write_text("# edited later\n", encoding="utf-8")
    with pytest.raises(wd.Refusal) as e:
        wd.cmd_publish(ws, abandon=False)
    assert e.value.extra["differing"] == ["literature-review-topic.md"]
    msg = str(e.value)
    assert f"the working directory {local.as_posix()} and the published copy in reviews/topic/" in msg
    assert "already delivered" in msg and "run publish again" in msg
    assert local.exists()


def test_failed_delete_is_reported_then_collected(home, ws, monkeypatch):
    local = _review(ws)
    real = wd.delete_workdir
    monkeypatch.setattr(wd, "delete_workdir", lambda d: [d.as_posix() + "/locked.json"])
    out = wd.cmd_publish(ws, abandon=False)
    assert out["state"] == "published" and out["leftover"]
    assert wd.read_meta(local)["state"] == "published"
    monkeypatch.setattr(wd, "delete_workdir", real)
    wd.cmd_init(ws, "next")
    assert not local.exists()


# --- ownership safety: nothing copied, nothing deleted -----------------------
def _write_raw_pointer(ws, **fields):
    ptr = wd.read_pointer(ws)
    wd.remove_pointer(ws)
    data = {"format": 1, "mode": "local", "review_id": ptr["review_id"], "name": ptr["name"],
            "host": ptr["host"], "workdir": ptr["workdir"], **fields}
    (ws / "reviews" / ".active-review").write_text(json.dumps(data) + "\n", encoding="utf-8")


@pytest.mark.parametrize("workdir_of", [
    lambda home, ws: str(home),
    lambda home, ws: wd.local_root().as_posix(),
    lambda home, ws: (wd.local_root() / wd.ws_key(ws)).as_posix(),
    lambda home, ws: (wd.local_root() / wd.ws_key(ws) / "topic" / "deeper").as_posix(),
    lambda home, ws: (wd.local_root() / wd.ws_key(ws) / ".." / wd.ws_key(ws) / "topic").as_posix(),
    lambda home, ws: "C:/Users/me/.local/state/phillit/reviews/" + wd.ws_key(ws) + "/topic",
])
def test_publish_refuses_foreign_machine_pointer(home, ws, workdir_of):
    local = _review(ws)
    _write_raw_pointer(ws, workdir=workdir_of(home, ws))
    before = _snapshot(home, ws)
    with pytest.raises(wd.Refusal):
        wd.cmd_publish(ws, abandon=False)
    assert _snapshot(home, ws) == before
    assert local.exists()


def test_publish_refuses_a_symlinked_working_dir(home, ws, tmp_path):
    local = _review(ws)
    real = tmp_path / "elsewhere"
    local.rename(real)
    _symlink(local, real)
    with pytest.raises(wd.Refusal, match="is a link"):
        wd.cmd_publish(ws, abandon=False)
    assert (real / "literature-review-topic.md").is_file()


def test_publish_refuses_a_symlink_inside(home, ws, tmp_path):
    local = _review(ws)
    secret = tmp_path / "secret.txt"
    secret.write_text("s", encoding="utf-8")
    _symlink(local / "leak.txt", secret)
    with pytest.raises(wd.Refusal, match="is a link"):
        wd.cmd_publish(ws, abandon=False)
    assert not (ws / "reviews" / "topic").exists()


@pytest.mark.parametrize("field,value", [("review_id", "ee" * 16), ("workspace", "/another/workspace")])
def test_publish_refuses_mismatched_metadata(home, ws, field, value):
    local = _review(ws)
    meta = wd.read_meta(local)
    meta[field] = value
    wd.write_meta(local, meta)
    with pytest.raises(wd.Refusal):
        wd.cmd_publish(ws, abandon=False)
    assert local.exists() and not (ws / "reviews" / "topic").exists()


def test_publish_inplace_env_meets_local_pointer(home, ws, monkeypatch):
    _review(ws)
    monkeypatch.setenv("PHILLIT_WORKDIR", "inplace")
    with pytest.raises(wd.Refusal, match="unset PHILLIT_WORKDIR"):
        wd.cmd_publish(ws, abandon=False)


def test_publish_refuses_a_file_created_during_the_copy(home, ws, monkeypatch):
    local = _review(ws)
    real = wd._copy_file
    done = {"late": False}

    def copy_then_write(src, dst):
        real(src, dst)
        if not done["late"]:
            done["late"] = True
            (local / "late.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(wd, "_copy_file", copy_then_write)
    with pytest.raises(wd.Refusal) as e:
        wd.cmd_publish(ws, abandon=False)
    assert "late.json" in e.value.extra["changed_during_copy"]
    assert wd.read_pointer(ws) is not None and local.exists()
    assert wd.committed(ws, wd.read_pointer(ws)) is None


def test_publish_refuses_a_source_edited_after_its_copy(home, ws, monkeypatch):
    local = _review(ws)
    real = wd._copy_file

    def copy_then_edit(src, dst):
        real(src, dst)
        if src.name == "literature-review-topic.md":
            src.write_text("# edited mid-copy\n", encoding="utf-8")

    monkeypatch.setattr(wd, "_copy_file", copy_then_edit)
    with pytest.raises(wd.Refusal) as e:
        wd.cmd_publish(ws, abandon=False)
    assert e.value.extra["changed_during_copy"] == ["literature-review-topic.md"]


def test_inplace_publish_refuses_a_linked_intermediate_files(home, tmp_path):
    w = (tmp_path / "plain")
    w.mkdir()
    w = w.resolve()
    wd.cmd_init(w, "topic")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".completed-review").write_text("keep", encoding="utf-8")
    _symlink(w / "reviews" / "topic" / "intermediate_files", outside)
    with pytest.raises(wd.Refusal, match="is a link"):
        wd.cmd_publish(w, abandon=False)
    assert (outside / ".completed-review").read_text(encoding="utf-8") == "keep"
    assert wd.read_pointer(w) is not None


def test_activate_after_a_double_inplace_publish_answers_delivered(home, plain, monkeypatch):
    monkeypatch.setenv("PHILLIT_WORKDIR", "inplace")
    wd.cmd_init(plain, "topic")
    out = wd.cmd_publish(plain, abandon=False)
    assert out["state"] == "published"
    with pytest.raises(wd.Refusal, match="no active review"):
        wd.cmd_publish(plain, abandon=False)
    with pytest.raises(wd.Refusal, match="delivered review"):
        wd.cmd_activate(plain, "topic")


def test_finish_never_writes_a_partial_metadata_record(home, ws, monkeypatch):
    local = _review(ws)
    dest = wd.destination(ws, "topic")
    (dest / "intermediate_files").mkdir(parents=True)
    real_read = wd.read_meta
    monkeypatch.setattr(wd, "read_meta", lambda d: None if d == local else real_read(d))
    monkeypatch.setattr(wd, "delete_workdir", lambda d: [d.as_posix()])  # the delete fails too
    wd._finish(ws, local, "published", dest)
    raw = json.loads(wd.meta_path(local).read_text(encoding="utf-8"))
    assert raw["state"] == "active" and raw["name"] == "topic"


# --- abandon, from the review-round hardening -------------------------------
def test_review_abandoned_after_cleanup_stays_resumable(home, ws):
    wd.cmd_init(ws, "topic")
    local = wd.local_workdir(ws, "topic")
    (local / "intermediate_files" / "task-progress.md").write_text("x", encoding="utf-8")
    wd.cmd_publish(ws, abandon=True)
    listed = wd.cmd_status(ws)["abandoned"]
    assert {"name": "topic", "mode": "inplace",
            "workdir": (ws / "reviews" / "topic").as_posix()} in listed
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"
    assert not wd.meta_path(ws / "reviews" / "topic").exists()


def test_activate_waits_until_an_abandoned_local_review_has_synced(home, ws):
    _review(ws)
    wd.cmd_publish(ws, abandon=True)
    dest = ws / "reviews" / "topic"
    files = wd.read_meta(dest)["files"]
    assert set(files) == {"literature-review-topic.md", "literature-topic.bib",
                          "intermediate_files/json/s2_d1.json"}
    bib = dest / "literature-topic.bib"
    text = bib.read_text(encoding="utf-8")
    bib.unlink()  # sync has not delivered it yet
    with pytest.raises(wd.Refusal, match=r"reviews/topic/ is not complete yet \(still syncing\?\): "
                                         r"1 files missing or different") as e:
        wd.cmd_activate(ws, "topic")
    assert e.value.extra["missing"] == ["literature-topic.bib"]
    assert wd.read_pointer(ws) is None and wd.read_meta(dest)["state"] == "abandoned"
    bib.write_text(text, encoding="utf-8")
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"


def test_activate_waits_until_an_abandoned_inplace_review_has_synced(home, plain):
    wd.cmd_init(plain, "topic")
    d = plain / "reviews" / "topic"
    (d / "lit-review-plan.md").write_text("plan", encoding="utf-8")
    wd.cmd_publish(plain, abandon=True)
    assert wd.read_meta(d)["files"] == {"lit-review-plan.md": [4, wd.file_sha256(d / "lit-review-plan.md")]}
    (d / "lit-review-plan.md").write_text("pl", encoding="utf-8")  # half-synced
    with pytest.raises(wd.Refusal, match="not complete yet"):
        wd.cmd_activate(plain, "topic")
    (d / "lit-review-plan.md").write_text("plan", encoding="utf-8")
    assert wd.cmd_activate(plain, "topic")["mode"] == "inplace"


def test_inplace_abandon_without_a_readable_tree_omits_the_manifest(home, plain, tmp_path):
    wd.cmd_init(plain, "topic")
    d = plain / "reviews" / "topic"
    _symlink(d / "planted", tmp_path)
    wd.cmd_publish(plain, abandon=True)
    marker = wd.read_meta(d)
    assert marker["state"] == "abandoned" and "files" not in marker
    assert wd.read_pointer(plain) is None


def test_inplace_abandon_marks_an_unfinished_review_only(home, plain):
    wd.cmd_init(plain, "topic")
    wd.cmd_publish(plain, abandon=True)
    assert wd.read_meta(plain / "reviews" / "topic")["state"] == "abandoned"
    assert [a["name"] for a in wd.cmd_status(plain)["abandoned"]] == ["topic"]


def test_existing_review_guard_leaves_the_delivered_review_untouched(home, plain, monkeypatch):
    monkeypatch.setenv("PHILLIT_WORKDIR", "inplace")
    d = plain / "reviews" / "topic"
    d.mkdir(parents=True)
    (d / "literature-review-topic.md").write_text("delivered", encoding="utf-8")
    before = sorted(p.as_posix() for p in d.rglob("*"))
    assert wd.cmd_init(plain, "topic")["existing_review"] is True
    wd.cmd_publish(plain, abandon=True)  # what SKILL.md's guard runs
    assert sorted(p.as_posix() for p in d.rglob("*")) == before
    assert wd.read_pointer(plain) is None


def test_committed_review_with_an_unprovable_local_folder_completes(home, ws):
    local = _review(ws)
    real_remove = wd.remove_pointer
    wd.remove_pointer = lambda w: (_ for _ in ()).throw(OSError("crash"))
    try:
        with pytest.raises(OSError):
            wd.cmd_publish(ws, abandon=False)
    finally:
        wd.remove_pointer = real_remove
    wd.meta_path(local).unlink()  # a user "cleaned up" the local folder's metadata
    out = wd.cmd_publish(ws, abandon=False)
    assert out["state"] == "published" and wd.read_pointer(ws) is None
    assert local.exists() and "leftover" not in out
    assert len(out["unproven"]) == 1 and "ownership cannot be proven" in out["unproven"][0]
    assert [s["path"] for s in wd.cmd_status(ws)["stranded"]] == [local.as_posix()]


def test_a_stale_metadata_temp_is_never_published(home, ws):
    local = _review(ws)
    (local / "intermediate_files" / ".phillit-review.json.4182.tmp").write_text("{}", encoding="utf-8")
    wd.cmd_publish(ws, abandon=False)
    assert not (ws / "reviews" / "topic" / "intermediate_files" / ".phillit-review.json.4182.tmp").exists()


def test_a_failed_delete_is_reported_once(home, ws, monkeypatch):
    local = _review(ws)
    monkeypatch.setattr(wd, "delete_workdir", lambda d: [d.as_posix() + "/locked.json"])
    out = wd.cmd_publish(ws, abandon=False)
    assert out["leftover"] == [local.as_posix() + "/locked.json"]


def test_a_read_only_file_never_wedges_publish(home, ws, monkeypatch):
    local = _review(ws)
    ro = local / "literature-topic.bib"
    ro.chmod(0o444)
    real = wd._copy_file

    def dying(src, dst):
        real(src, dst)
        if src == ro:
            raise OSError("crash right after the read-only file was copied")

    monkeypatch.setattr(wd, "_copy_file", dying)
    with pytest.raises(OSError):
        wd.cmd_publish(ws, abandon=False)
    monkeypatch.setattr(wd, "_copy_file", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert (ws / "reviews" / "topic" / "literature-topic.bib").read_text(encoding="utf-8") == "@misc{a, title={A}}\n"
    assert not local.exists()


def test_a_crash_inside_the_metadata_copy_is_not_a_foreign_destination(home, ws, monkeypatch):
    local = _review(ws)
    real = wd._copy_file

    def dying(src, dst):
        if src.name == ".phillit-review.json":
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text('{"format": 1, "rev', encoding="utf-8")  # a torn copy
            raise OSError("killed mid-copy")
        real(src, dst)

    monkeypatch.setattr(wd, "_copy_file", dying)
    with pytest.raises(OSError):
        wd.cmd_publish(ws, abandon=False)
    monkeypatch.setattr(wd, "_copy_file", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not local.exists()
    assert not list((ws / "reviews" / "topic" / "intermediate_files").glob("*.tmp"))


def test_a_crashed_commit_leaves_no_temp_in_the_delivered_review(home, ws, monkeypatch):
    _review(ws)
    real = wd.write_meta

    def dying(workdir, data):
        if workdir == wd.destination(ws, "topic") and data.get("state") == "published":
            wd.meta_path(workdir).with_name(".phillit-review.json.99999.tmp").write_text("{}", encoding="utf-8")
            raise OSError("killed before os.replace")
        real(workdir, data)

    monkeypatch.setattr(wd, "write_meta", dying)
    with pytest.raises(OSError):
        wd.cmd_publish(ws, abandon=False)
    monkeypatch.setattr(wd, "write_meta", real)
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not list((ws / "reviews" / "topic" / "intermediate_files").glob("*.tmp"))


def test_recovery_refuses_a_file_added_after_the_commit(home, ws):
    local = _review(ws)
    real_remove = wd.remove_pointer
    wd.remove_pointer = lambda w: (_ for _ in ()).throw(OSError("crash"))
    try:
        with pytest.raises(OSError):
            wd.cmd_publish(ws, abandon=False)
    finally:
        wd.remove_pointer = real_remove
    (local / "added-later.md").write_text("new", encoding="utf-8")
    with pytest.raises(wd.Refusal) as e:
        wd.cmd_publish(ws, abandon=False)
    assert e.value.extra["differing"] == ["added-later.md"]
    assert local.exists()


def test_inplace_publish_refuses_a_missing_folder(home, plain):
    wd.cmd_init(plain, "topic")
    (plain / "reviews" / "topic").rmdir()
    with pytest.raises(wd.Refusal, match="nothing to publish"):
        wd.cmd_publish(plain, abandon=False)
    assert wd.read_pointer(plain) is not None


def test_inplace_abandon_never_marks_a_delivered_folder(home, plain):
    d = plain / "reviews" / "topic"
    (d / "intermediate_files").mkdir(parents=True)
    (d / "intermediate_files" / ".completed-review").write_text("reviews/topic\n", encoding="utf-8")
    (plain / "reviews" / ".active-review").write_text("reviews/topic\n", encoding="utf-8")
    wd.cmd_publish(plain, abandon=True)
    assert not wd.meta_path(d).exists() and wd.read_pointer(plain) is None


def _locally_published(plain):
    """A review LOCAL mode published (reduced marker, no .completed-review),
    then repointed at in place by an interrupted init."""
    d = plain / "reviews" / "topic"
    (d / "intermediate_files").mkdir(parents=True)
    wd.write_meta(d, {"format": 1, "review_id": "ab" * 16, "name": "topic",
                       "state": "published", "published": "x"})
    (plain / "reviews" / ".active-review").write_text("reviews/topic\n", encoding="utf-8")
    return d


def test_status_reports_delivered_for_a_locally_published_folder(home, plain):
    d = _locally_published(plain)
    assert not (d / "intermediate_files" / ".completed-review").exists()
    out = wd.cmd_status(plain)
    assert out["delivered"] is True and out["mode"] == "inplace"


def test_inplace_publish_refuses_a_locally_published_folder(home, plain):
    d = _locally_published(plain)
    with pytest.raises(wd.Refusal, match="never published again"):
        wd.cmd_publish(plain, abandon=False)
    assert wd.read_pointer(plain) is not None
    assert not (d / "intermediate_files" / ".completed-review").exists()


def test_inplace_abandon_never_marks_a_locally_published_folder(home, plain):
    d = _locally_published(plain)
    wd.cmd_publish(plain, abandon=True)
    assert wd.read_meta(d)["state"] == "published"
    assert wd.read_pointer(plain) is None


def test_activate_after_an_abandon_whose_delete_failed_resumes_in_place(home, ws, monkeypatch):
    local = _review(ws)
    real = wd.delete_workdir
    monkeypatch.setattr(wd, "delete_workdir", lambda d: [d.as_posix() + "/locked"])
    wd.cmd_publish(ws, abandon=True)
    monkeypatch.setattr(wd, "delete_workdir", real)
    (ws / "reviews" / "topic" / "task-progress.md").write_text("x", encoding="utf-8")
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"
    assert not local.exists()


_POSIX_PERMS = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX permission bits, as a non-root user")


@_POSIX_PERMS
def test_an_unlistable_foreign_destination_is_refused_untouched(home, ws):
    _review(ws)
    dest = ws / "reviews" / "topic"
    dest.mkdir(parents=True)
    (dest / "literature-review-topic.md").write_text("someone else's", encoding="utf-8")
    dest.chmod(0o300)  # write+search, no read: the walk cannot list it
    try:
        with pytest.raises(wd.Refusal, match="cannot list"):
            wd.cmd_publish(ws, abandon=False)
    finally:
        dest.chmod(0o755)
    assert (dest / "literature-review-topic.md").read_text(encoding="utf-8") == "someone else's"
    assert wd.read_pointer(ws) is not None


@_POSIX_PERMS
def test_a_readable_foreign_marker_always_refuses(home, ws):
    _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    wd.write_meta(dest, {"format": 1, "review_id": "ff" * 16, "name": "topic", "state": "published"})
    (dest / "intermediate_files").chmod(0o300)  # the marker stays readable by path
    try:
        with pytest.raises(wd.Refusal, match="not this review"):
            wd.cmd_publish(ws, abandon=False)
    finally:
        (dest / "intermediate_files").chmod(0o755)
    assert wd.read_meta(dest)["review_id"] == "ff" * 16


@_POSIX_PERMS
def test_an_unlistable_source_folder_is_never_published_or_deleted(home, ws):
    local = _review(ws)
    hidden = local / "notes"
    hidden.mkdir()
    (hidden / "only-copy.md").write_text("irreplaceable", encoding="utf-8")
    hidden.chmod(0o000)
    try:
        with pytest.raises(wd.Refusal, match="cannot list"):
            wd.cmd_publish(ws, abandon=False)
    finally:
        hidden.chmod(0o755)
    assert (hidden / "only-copy.md").read_text(encoding="utf-8") == "irreplaceable"
    assert wd.read_pointer(ws) is not None


@pytest.fixture
def windows_read_only(monkeypatch):
    """Windows semantics on POSIX: replacing or removing a read-only file
    fails (Access is denied), whatever the folder's permissions."""
    if os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0):
        pytest.skip("simulates Windows on POSIX, as a non-root user")
    real_replace, real_unlink = os.replace, os.unlink

    def guard(p):
        if os.path.isfile(p) and not os.path.islink(p) and not os.access(p, os.W_OK):
            raise PermissionError(13, "Access is denied", str(p))

    def replace(src, dst, *a, **k):
        guard(dst)
        return real_replace(src, dst, *a, **k)

    def unlink(p, *a, **k):
        guard(p)
        return real_unlink(p, *a, **k)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "unlink", unlink)


def test_a_read_only_metadata_file_is_still_replaced(home, ws, windows_read_only):
    local = _review(ws)
    wd.meta_path(local).chmod(0o444)
    wd.write_meta(local, {**wd.read_meta(local), "state": "active"})
    assert wd.read_meta(local)["state"] == "active"


def test_a_read_only_pointer_is_still_removed(home, ws, windows_read_only):
    _review(ws)
    (ws / "reviews" / ".active-review").chmod(0o444)
    wd.remove_pointer(ws)
    assert wd.read_pointer(ws) is None


def test_a_read_only_completed_review_is_still_replaced(home, plain, windows_read_only):
    wd.cmd_init(plain, "topic")
    done = plain / "reviews" / "topic" / "intermediate_files" / ".completed-review"
    done.parent.mkdir(parents=True)
    done.write_text("reviews/stale\n", encoding="utf-8")
    done.chmod(0o444)
    assert wd.cmd_publish(plain, abandon=False)["state"] == "published"
    assert done.read_text(encoding="utf-8") == "reviews/topic\n"


def test_a_read_only_destination_only_file_is_still_removed(home, ws, windows_read_only):
    local = _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    wd._copy_file(wd.meta_path(local), wd.meta_path(dest))
    (dest / "renamed-away.md").write_text("x", encoding="utf-8")
    (dest / "renamed-away.md").chmod(0o444)  # a read-only source's copy keeps its mode
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    assert not (dest / "renamed-away.md").exists()


# --- last round -------------------------------------------------------------
def test_clutter_never_blocks_activate_after_an_inplace_abandon(home, plain):
    wd.cmd_init(plain, "topic")
    d = plain / "reviews" / "topic"
    (d / "lit-review-plan.md").write_text("plan", encoding="utf-8")
    (d / ".DS_Store").write_bytes(b"\x00")
    wd.cmd_publish(plain, abandon=True)
    assert set(wd.read_meta(d)["files"]) == {"lit-review-plan.md"}
    (d / ".DS_Store").unlink()  # the file manager tidied up; sync never carried it
    assert wd.cmd_activate(plain, "topic")["mode"] == "inplace"


def test_clutter_never_blocks_activate_after_a_local_abandon(home, ws):
    local = _review(ws)
    (local / ".DS_Store").write_bytes(b"\x00")
    wd.cmd_publish(ws, abandon=True)
    dest = ws / "reviews" / "topic"
    assert ".DS_Store" not in wd.read_meta(dest)["files"]
    (dest / ".DS_Store").unlink()
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"


def test_an_old_manifest_listing_clutter_never_blocks_activate(home, ws):
    d = ws / "reviews" / "topic"
    (d / "intermediate_files").mkdir(parents=True)
    (d / "a.md").write_text("a", encoding="utf-8")
    wd.write_meta(d, {"format": 1, "review_id": None, "name": "topic", "state": "abandoned",
                      "files": {"a.md": [1, wd.file_sha256(d / "a.md")],
                                ".DS_Store": [6148, "00" * 32], "sub/._a.md": [4096, "11" * 32]}})
    assert wd.cmd_activate(ws, "topic")["mode"] == "inplace"


def test_a_destination_only_file_that_cannot_be_removed_refuses(home, ws, monkeypatch):
    local = _review(ws)
    dest = ws / "reviews" / "topic"
    (dest / "intermediate_files").mkdir(parents=True)
    wd._copy_file(wd.meta_path(local), wd.meta_path(dest))
    stuck = dest / "locked.md"
    stuck.write_text("x", encoding="utf-8")
    real_unlink = os.unlink

    def unlink(p, *a, **k):
        if Path(p) == stuck:
            raise PermissionError(13, "The process cannot access the file", str(p))
        return real_unlink(p, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(wd.Refusal, match=r"could not remove locked\.md from the half-published "
                                         r"copy in .*nothing was committed; run publish again"):
        wd.cmd_publish(ws, abandon=False)
    assert wd.committed(ws, wd.read_pointer(ws)) is None and local.exists()


@_POSIX_PERMS
def test_recovery_leaves_a_working_dir_it_cannot_list(home, ws):
    local = _review(ws)
    real_remove = wd.remove_pointer
    wd.remove_pointer = lambda w: (_ for _ in ()).throw(OSError("crash"))
    try:
        with pytest.raises(OSError):
            wd.cmd_publish(ws, abandon=False)
    finally:
        wd.remove_pointer = real_remove
    hidden = local / "intermediate_files" / "json"
    hidden.chmod(0o000)
    try:
        out = wd.cmd_publish(ws, abandon=False)
    finally:
        hidden.chmod(0o755)
    assert out["state"] == "published" and wd.read_pointer(ws) is None
    assert len(out["unproven"]) == 1 and "cannot list" in out["unproven"][0]
    assert (hidden / "s2_d1.json").is_file() and wd.meta_path(local).is_file()


def test_the_foreign_destination_refusal_names_the_way_out(home, ws):
    _review(ws)
    dest = ws / "reviews" / "topic"
    dest.mkdir(parents=True)
    (dest / "someone-elses.md").write_text("x", encoding="utf-8")
    with pytest.raises(wd.Refusal, match="delete reviews/.active-review") as e:
        wd.cmd_publish(ws, abandon=False)
    assert "listed as abandoned" in str(e.value) and "move or rename it" in str(e.value)
    assert e.value.extra["destination"] == dest.as_posix()


def test_the_still_syncing_refusal_names_its_limit(home, plain):
    wd.cmd_init(plain, "topic")
    d = plain / "reviews" / "topic"
    (d / "notes.md").write_text("n", encoding="utf-8")
    wd.cmd_publish(plain, abandon=True)
    (d / "notes.md").write_text("edited by the user", encoding="utf-8")
    with pytest.raises(wd.Refusal, match="cannot tell your edits from sync lag"):
        wd.cmd_activate(plain, "topic")


def test_a_published_review_keeps_a_verifiable_digest(home, ws):
    """The digest is reported only when the summary record binds it; the real
    publish carries the pipeline's records and the bytes unchanged."""
    sys.path.insert(0, str(Path(__file__).parent.parent / "hooks"))
    import pipeline_finish as fin  # noqa: PLC0415
    from pipeline_store import Store, sha256_file  # noqa: PLC0415
    local = _review(ws)
    for rel, text in ((fin.RUN_SUMMARY_PATH, "# Run summary\n"), (fin.RUN_DIGEST_PATH, "The review passed its checks.\n")):
        (local / rel).write_text(text, encoding="utf-8")
    Store(local).write_record("summary", inputs={}, outputs={
        rel: sha256_file(local / rel) for rel in (fin.RUN_SUMMARY_PATH, fin.RUN_DIGEST_PATH)},
        result={"outcome": "ready"})
    assert wd.cmd_publish(ws, abandon=False)["state"] == "published"
    fin.write_outcome(ws, "topic", {"status": "published", "name": "topic"})
    out = fin.reconcile_outcome(ws, "topic", None)
    dest = ws / "reviews" / "topic"
    assert out["status"] == "published"
    assert out["digest_path"] == (dest / fin.RUN_DIGEST_PATH).as_posix()

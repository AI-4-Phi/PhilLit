#!/usr/bin/env python3
"""Set up a PhilLit review workspace in the current directory.

Creates the .phillit/ marker, scaffolds .env from the plugin's .env.example for any
API keys not already set in the environment (skipped entirely when the environment
has them all), and safely merges PhilLit's permission rules into
./.claude/settings.json (parse, merge, dedupe, back up, write atomically; fail
closed on malformed existing JSON).

Two read-only helper modes for the setup skill's optional full-text sources each
print one JSON object and change nothing: --probe-zotero (does Zotero's local API
answer?) and --check-pdf-dir PATH (does the folder exist and hold PDFs?). The skill
itself writes PHILLIT_ZOTERO / PHILLIT_PDF_DIR into .env, as it does for API keys.
"""
import argparse
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Keys scripts read from .env. The scaffolded file must never contain an ACTIVE
# empty `KEY=` line: every script calls load_dotenv(find_dotenv(usecwd=True),
# override=True), so such a line clobbers the real shell value — whether the key
# is set now or exported later — with "". Keys already set in the environment are
# left there (their values are never copied into .env: the file may sit in a
# synced or committed folder, and a copied value would shadow later key
# rotations); keys still missing stay commented as `# KEY=` fill-in slots.
ENV_KEYS = ("S2_API_KEY", "CROSSREF_MAILTO", "OPENALEX_EMAIL", "BRAVE_API_KEY", "CORE_API_KEY")

# File permission checks match Edit(path) rules only — Edit rules cover all
# file-editing tools (Write, Edit, NotebookEdit). A Write(path) rule is never
# consulted and triggers a startup warning (verified in Claude Code 2.1.210).
#
# No "defaultMode": the permission mode is the user's choice, and project
# settings outrank the user's own ~/.claude/settings.json, so a mode written
# here would silently override it. These rules avoid repeated prompts in any
# mode that respects them.
PHILLIT_RULES = {
    "deny": [
        "Bash(sudo *)", "Bash(dd *)", "Bash(mkfs *)",
        # The evidence-tier attestation authority: hand-writing a ledger record
        # grants a citability tier no fetch corroborated.
        # The scripts that own them write from Python, so nothing honest is
        # blocked. Belt-and-braces with hooks/block_ledger_write.py, which
        # ships with the plugin and so also covers pre-existing workspaces
        # that have not re-run /phillit:setup.
        "Edit(**/enrichment_ledger-*.json)",
        "Edit(**/cleaning_ledger-*.json)",
        # The same two for the local work folder: `**/` is anchored to the
        # project, so the pair above does not reach ~/.local (probed on
        # Claude Code 2.1.282).
        "Edit(~/.local/state/phillit/reviews/**/enrichment_ledger-*.json)",
        "Edit(~/.local/state/phillit/reviews/**/cleaning_ledger-*.json)",
    ],
    "allow": [
        "Read", "Grep", "Glob", "WebSearch", "WebFetch", "Bash",
        "Edit(reviews/**)",
        # Reviews work here and are published into reviews/ when finished
        # (skills/literature-review/scripts/workdir.py, whose ALLOW_RULE must
        # equal this string).
        "Edit(~/.local/state/phillit/reviews/**)",
        # find-literature's search folders: the finder writes its candidates,
        # slug file and report there with the Write tool.
        "Edit(literature-searches/**)",
        "Skill(phillit:literature-review)", "Skill(phillit:philosophy-research)",
        "Skill(phillit:verify-citation)", "Skill(phillit:check-bibliography)",
        "Skill(phillit:find-literature)",
        # find-literature starts the finder itself. Claude Code's rule validator
        # accepts the Agent(<type>) form without a warning, and enforces deny
        # rules of that form when an agent is spawned (2.1.337 binary); what
        # an allow rule adds was not observed.
        "Agent(phillit:literature-finder)",
        # The review runs as this one workflow. A skill's allowed-tools cannot
        # grant it, because the skill's turn ends when the workflow starts.
        "Workflow(phillit:review-pipeline)",
    ],
    "ask": ["Bash(rm *)", "Bash(rmdir *)"],
}

# Environment for every session started in the workspace. The advisor is a
# setting of the user's own Claude Code (`advisorModel`): with it on, every
# agent of a review sends its whole context to the advisor model once or
# twice, about a third of a review's usage, with no measured gain (one review
# without it matched two with it on every structural metric). A value the user
# set for the same key is never replaced.
PHILLIT_ENV = {"CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1"}

DROPPED_MODE_NOTE = ('Removed "defaultMode": "default", which an earlier PhilLit setup wrote; '
                     "this workspace now uses your own permission mode.")

# Rules earlier PhilLit versions shipped that must be removed on re-setup.
# Only PhilLit's own rules go here — user-authored rules are never touched.
OBSOLETE_RULES = {
    "allow": ["Write(reviews/**)"],
}


def _union(existing, new):
    """Existing items first (order preserved), then new items not already present."""
    if existing is None:
        existing = []
    elif isinstance(existing, str):
        # A hand-edited rule list may be a bare string; list() would explode
        # it into single characters.
        existing = [existing]
    out = list(existing)
    for item in new:
        if item not in out:
            out.append(item)
    return out


def merge_permissions(existing: dict, rules: dict) -> dict:
    """Merge `rules` into an existing permissions dict without clobbering user values."""
    merged = dict(existing)
    for key in ("allow", "deny", "ask"):
        union = _union(existing.get(key, []), rules.get(key, []))
        merged[key] = [r for r in union if r not in OBSOLETE_RULES.get(key, [])]
    return merged


def setup_wrote_default_mode(perms: dict, backup_path: Path, setup_ran_before: bool) -> bool:
    """True when `perms["defaultMode"]` is the "default" an earlier setup wrote.

    Setup before PL-40 added "defaultMode": "default" when the file set no mode.
    Evidence, not proof: setup must have run here before (its .phillit marker
    predates this run), and it backs up a pre-existing file before its first
    change, so the key is setup's when there is no backup (setup created the
    file) or when the backup has no defaultMode. A backup it cannot read
    proves nothing: keep the key. Accepted residual: a user who added
    "default" after setup's first backup loses it, and the setup output says so.
    """
    if not setup_ran_before or perms.get("defaultMode") != "default":
        return False
    if not backup_path.exists():
        return True
    try:
        backup = json.loads(backup_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(backup, dict):
        return False
    backup_perms = backup.get("permissions", {})
    return isinstance(backup_perms, dict) and "defaultMode" not in backup_perms


def scaffold_env(example: Path, env_path: Path) -> list[str]:
    """Write .env from .env.example without any active `KEY=` line.

    Keys already set in the environment keep working from there — their lines
    become an explanatory comment and their values are never copied into the
    file. Keys still missing stay commented (`# KEY=`) as fill-in slots, never
    as active empty lines (which would override a value exported later with "").
    Lines for keys PhilLit does not own pass through untouched.
    Returns the names of the environment-provided keys.
    """
    inherited = []
    out_lines = []
    for line in example.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        body = stripped.lstrip("#").strip() if stripped.startswith("#") else stripped
        candidate, _, value = body.partition("=")
        key = candidate.strip() if "=" in body and candidate.strip() in ENV_KEYS else None
        if key and os.environ.get(key):
            out_lines.append(f"# {key} is read from your environment; set it here only if that changes.")
            inherited.append(key)
        elif key and not stripped.startswith("#") and not value.strip():
            out_lines.append(f"# {key}=")
        else:
            out_lines.append(line)
    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return inherited


def _atomic_write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def apply(workspace: Path, plugin_root: Path, dry_run: bool) -> int:
    workspace = Path(workspace)
    plugin_root = Path(plugin_root)
    settings_path = workspace / ".claude" / "settings.json"

    # Read + validate existing settings FIRST so we can fail closed before any writes.
    existing_settings = {}
    if settings_path.exists():
        try:
            existing_settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"ERROR: {settings_path} is not valid JSON ({e}). Aborting; nothing changed.",
                  file=sys.stderr)
            return 2
    if not isinstance(existing_settings, dict) or not isinstance(
        existing_settings.get("permissions", {}), dict
    ):
        print(f"ERROR: {settings_path} does not hold a JSON object with an object-valued "
              f'"permissions" key. Aborting; nothing changed.', file=sys.stderr)
        return 2
    if not isinstance(existing_settings.get("env", {}), dict):
        print(f'ERROR: the "env" key of {settings_path} is not a JSON object. '
              f"Aborting; nothing changed.", file=sys.stderr)
        return 2

    merged_perms = merge_permissions(existing_settings.get("permissions", {}), PHILLIT_RULES)
    dropped_mode = setup_wrote_default_mode(merged_perms, settings_path.with_suffix(".json.bak"),
                                            setup_ran_before=(workspace / ".phillit").is_dir())
    if dropped_mode:
        del merged_perms["defaultMode"]
    new_settings = dict(existing_settings)
    new_settings["permissions"] = merged_perms
    new_settings["env"] = {**PHILLIT_ENV, **existing_settings.get("env", {})}

    inherited = [k for k in ENV_KEYS if os.environ.get(k)]
    missing = [k for k in ENV_KEYS if not os.environ.get(k)]

    if dry_run:
        print("DRY RUN - would create .phillit/, scaffold .env, and write:")
        print(json.dumps(new_settings, indent=2))
        if dropped_mode:
            print(DROPPED_MODE_NOTE.replace("Removed", "Would remove", 1))
        if not missing:
            print("All API keys already set in the environment; would skip .env.")
        elif inherited:
            print(f"Would read from your environment (not copied into .env): {', '.join(inherited)}")
        return 0

    # 1. marker
    (workspace / ".phillit").mkdir(parents=True, exist_ok=True)

    # 2. .env scaffold — only for keys the environment does not already provide,
    # and never overwriting a user's existing .env
    env_path = workspace / ".env"
    example = plugin_root / ".env.example"
    if not env_path.exists() and example.exists():
        if missing:
            inherited = scaffold_env(example, env_path)
            if inherited:
                print(f"Read from your environment (not copied into .env): {', '.join(inherited)}")
        else:
            print("All API keys already set in the environment; skipped creating .env.")

    # 3. settings merge (back up an existing file, then atomic write). Idempotent:
    # when nothing would change, neither rewrite the file nor make a backup — so a
    # re-run never backs up PhilLit's own merged output as if it were pristine.
    # Keep the first backup: a re-run must not overwrite the pristine pre-PhilLit
    # settings with the already-merged file.
    if not settings_path.exists() or new_settings != existing_settings:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path = settings_path.with_suffix(".json.bak")
        if settings_path.exists() and not backup_path.exists():
            shutil.copyfile(settings_path, backup_path)
        _atomic_write_json(settings_path, new_settings)
        if dropped_mode:
            print(DROPPED_MODE_NOTE)
    return 0


ZOTERO_PROBE_URL = "http://localhost:23119/api/users/0/items?limit=1"
ZOTERO_PROBE_TIMEOUT = 5
PDF_SCAN_FILE_LIMIT = 50_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: a 3xx surfaces as an HTTPError instead of being followed."""

    def redirect_request(self, *args, **kwargs):
        return None


def probe_zotero(url: str = ZOTERO_PROBE_URL, timeout: float = ZOTERO_PROBE_TIMEOUT) -> dict:
    """Ask Zotero 7's local API for one item. Never raises.

    No proxy (a proxy variable must not capture a localhost call) and no redirects.
    Returns {"zotero": "ok"|"unavailable", "detail": str}.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(urllib.request.Request(url), timeout=timeout) as resp:
            body = resp.read(1_000_000)
            status = resp.status
    except urllib.error.HTTPError as e:
        if e.code == 403:
            return {"zotero": "unavailable",
                    "detail": "Zotero is running but its local API is switched off (HTTP 403)"}
        return {"zotero": "unavailable", "detail": f"Zotero answered with HTTP {e.code}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return {"zotero": "unavailable",
                "detail": f"No answer from Zotero on this computer ({type(reason).__name__})"}
    except Exception as e:  # http.client errors, e.g. a non-HTTP service on the port
        return {"zotero": "unavailable", "detail": f"Unexpected answer ({type(e).__name__})"}
    if status != 200:
        return {"zotero": "unavailable", "detail": f"Zotero answered with HTTP {status}"}
    try:
        ok = isinstance(json.loads(body.decode("utf-8")), list)
    except (ValueError, UnicodeDecodeError):
        ok = False
    if not ok:
        return {"zotero": "unavailable", "detail": "The service on port 23119 is not Zotero's local API"}
    return {"zotero": "ok", "detail": "Zotero's local API answered"}


def _strip_quotes(text: str) -> str:
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def check_pdf_dir(raw: str, limit: int = PDF_SCAN_FILE_LIMIT) -> dict:
    """Report whether `raw` is a folder and how many PDFs sit under it.

    Counts *.pdf case-insensitively, recursively, skipping symbolic links (files and
    folders), and stops after `limit` files seen. The path is reported absolute with
    forward slashes. Never raises on an unreadable tree.
    """
    text = _strip_quotes(raw)
    path = os.path.abspath(os.path.expanduser(text)) if text else ""
    shown = path.replace("\\", "/")
    is_dir = bool(path) and os.path.isdir(path)
    out = {"exists": bool(path) and os.path.exists(path), "is_dir": is_dir,
           "pdf_count": 0, "truncated": False, "path": shown}
    if not is_dir:
        return out
    seen = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in files:
            seen += 1
            if seen > limit:
                out["truncated"] = True
                return out
            if name.lower().endswith(".pdf") and not os.path.islink(os.path.join(root, name)):
                out["pdf_count"] += 1
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-root", help="required unless --probe-zotero / --check-pdf-dir is used")
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--probe-zotero", action="store_true",
                        help="print whether Zotero's local API answers, as one JSON object")
    parser.add_argument("--check-pdf-dir", metavar="PATH",
                        help="print whether PATH is a folder and how many PDFs it holds, as one JSON object")
    args = parser.parse_args()
    if args.probe_zotero or args.check_pdf_dir is not None:
        if args.probe_zotero and args.check_pdf_dir is not None:
            parser.error("--probe-zotero and --check-pdf-dir are separate calls")
        if args.dry_run or args.plugin_root:
            parser.error("--probe-zotero / --check-pdf-dir do not combine with --plugin-root or --dry-run")
        result = probe_zotero() if args.probe_zotero else check_pdf_dir(args.check_pdf_dir)
        print(json.dumps(result))
        return 0
    if not args.plugin_root:
        parser.error("--plugin-root is required")
    return apply(Path(args.workspace).resolve(), Path(args.plugin_root).resolve(), args.dry_run)


if __name__ == "__main__":
    sys.exit(main())

"""cache_root: the one owner of PhilLit's cache folder."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "philosophy-research" / "scripts"))
from cache_root import cache_root  # noqa: E402


def test_default_is_under_home(monkeypatch):
    monkeypatch.delenv("PHILLIT_CACHE_DIR", raising=False)
    assert cache_root() == Path.home() / ".cache" / "phillit"


def test_empty_or_blank_value_means_default(monkeypatch):
    for value in ("", "   "):
        monkeypatch.setenv("PHILLIT_CACHE_DIR", value)
        assert cache_root() == Path.home() / ".cache" / "phillit"


def test_variable_names_the_root_per_call(tmp_path, monkeypatch):
    monkeypatch.setenv("PHILLIT_CACHE_DIR", str(tmp_path / "a"))
    assert cache_root() == tmp_path / "a"
    monkeypatch.setenv("PHILLIT_CACHE_DIR", str(tmp_path / "b"))
    assert cache_root() == tmp_path / "b"


def test_tilde_is_expanded(monkeypatch):
    monkeypatch.setenv("PHILLIT_CACHE_DIR", "~/phillit-cache")
    assert cache_root() == Path.home() / "phillit-cache"


def test_a_relative_value_is_ignored(monkeypatch):
    """It would name a different folder from each working folder."""
    monkeypatch.setenv("PHILLIT_CACHE_DIR", "rel/cache")
    assert cache_root() == Path.home() / ".cache" / "phillit"


def test_not_created(tmp_path, monkeypatch):
    monkeypatch.setenv("PHILLIT_CACHE_DIR", str(tmp_path / "nope"))
    cache_root()
    assert not (tmp_path / "nope").exists()

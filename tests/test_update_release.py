"""Installed copies: version tags, update notes, applying an update; publishing a release."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from vlogkit import update

ROOT = Path(__file__).resolve().parents[1]


def _release_module():
    spec = importlib.util.spec_from_file_location("release", ROOT / "scripts" / "release.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


CHANGELOG = """# Changelog

## [0.3.0] - 2026-10-09
### Eklendi
- üçüncü

## [0.2.0] - 2026-10-08
### Eklendi
- ikinci

## [0.1.0] - 2026-10-07
- ilk
"""


def test_versions_and_notes_between_two_releases():
    assert update.newest(["v0.9.0", "v0.10.0", "v0.10.0-rc1", "notes"]) == "0.10.0"
    assert update.newest([]) is None
    text = update.notes(CHANGELOG, "0.1.0", "0.3.0")
    assert "- üçüncü" in text and "- ikinci" in text and "- ilk" not in text
    assert update.notes(CHANGELOG, "0.2.0", "0.2.0") == ""


def test_a_developer_checkout_never_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "RELEASE_FILE", tmp_path / ".release")
    assert update.check(force=True) == {
        "channel": False,
        "current": update.__version__,
        "latest": None,
        "available": False,
    }
    with pytest.raises(update.UpdateError):
        update.apply("9.9.9")


def test_a_developer_clone_of_the_release_repo_never_updates(monkeypatch, tmp_path):
    """The release repo is the one code repo: a clone someone develops in carries the tracked
    `.release` too, and `.developer` beside it keeps it a developer copy."""
    from vlogkit.config import installed

    (tmp_path / ".release").write_text('{"repo": "https://example.com/r.git", "version": "1.0.0"}')
    monkeypatch.setattr(update, "RELEASE_FILE", tmp_path / ".release")
    assert installed(tmp_path) and update.channel()["repo"] == "https://example.com/r.git"
    (tmp_path / ".developer").touch()
    assert not installed(tmp_path) and update.channel() is None
    assert update.check(force=True)["channel"] is False
    with pytest.raises(update.UpdateError):
        update.apply("9.9.9")
    (tmp_path / ".release").unlink()
    assert not installed(tmp_path)


def test_developer_marker_stays_out_of_git():
    assert "/.developer" in (ROOT / ".gitignore").read_text().splitlines()


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """A release repo with v0.1.0 and v0.2.0, and an install cloned at v0.1.0."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    git(origin, "config", "user.email", "t@t")
    git(origin, "config", "user.name", "t")
    (origin / ".gitignore").write_text("/projects/*\n!/projects/_template/\n")
    (origin / "projects" / "_template").mkdir(parents=True)
    (origin / "projects" / "_template" / "edit.py").write_text("# şablon\n")
    for v, line in (("0.1.0", "eski"), ("0.2.0", "yeni")):
        (origin / "tool.py").write_text(f"X = {line!r}\n")
        (origin / "CHANGELOG.md").write_text(CHANGELOG)
        (origin / ".release").write_text(json.dumps({"repo": str(origin), "version": v}))
        git(origin, "add", "-A")
        git(origin, "commit", "-q", "-m", v)
        git(origin, "tag", f"v{v}")
    home = tmp_path / "vlogkit"
    git(tmp_path, "clone", "-q", str(origin), str(home))
    git(home, "checkout", "-q", "-B", "main", "v0.1.0")
    monkeypatch.setattr(update, "REPO_ROOT", home)
    monkeypatch.setattr(update, "RELEASE_FILE", home / ".release")
    monkeypatch.setattr(update, "STATE", tmp_path / "update.json")
    monkeypatch.setattr(update, "__version__", "0.1.0")
    monkeypatch.setattr(update, "_uv", lambda: "true")  # no environment to sync here
    return origin, home


def test_check_finds_the_newer_tag_with_its_notes_and_caches(installed, monkeypatch):
    info = update.check(force=True)
    assert info["available"] and info["latest"] == "0.2.0" and "- ikinci" in info["notes"]
    monkeypatch.setattr(update, "remote_tags", lambda repo: pytest.fail("cached"))
    assert update.check()["latest"] == "0.2.0"


def test_apply_keeps_the_users_work_and_stashes_hand_edits(installed):
    _, home = installed
    (home / "projects" / "benim").mkdir()
    (home / "projects" / "benim" / "edit.py").write_text("# kuzenin projesi\n")
    (home / "tool.py").write_text("X = 'elle'\n")  # someone edited vlogkit itself
    summary = update.apply("0.2.0")
    assert "stash" in summary
    assert (home / "tool.py").read_text() == "X = 'yeni'\n"
    assert (home / "projects" / "benim" / "edit.py").read_text() == "# kuzenin projesi\n"
    assert "elle" in git(home, "stash", "show", "-p").stdout
    assert git(home, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    with pytest.raises(update.UpdateError):
        update.apply("not-a-version")


def test_release_drops_the_developers_own_work(tmp_path):
    rel = _release_module()
    snap = tmp_path / "snap"
    for rel_path, text in {
        "projects/_template/edit.py": "t",
        "projects/gezi-vlog01/edit.py": "r",
        "projects/gezi-vlog01/NOTES.md": "özel notlar",
        "tests/test_x.py": "x",
        "recipes/a.md": "a",
        "assets/vocab.txt": "Kaçkar",
        "assets/manifest.toml": "",
        "scripts/install.sh": "#!/bin/bash",
        "README.md": "geliştirici belgesi",
        "docs/public/README.md": "herkese açık sayfa",
        ".gitignore": "build/\n",
        "CHANGELOG.md": (
            "## [1.0.0]\n### Eklendi\n- **Araç:** genel\n- **`gezi-vlog01` varyant 4:** özel\n"
            "  - alt madde\n- **Başka:** genel\n\nİlk video (`gezi-vlog01`) için.\n"
        ),
    }.items():
        p = snap / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    dropped = rel.filter_snapshot(snap, "1.0.0", "https://example.com/r.git")
    assert dropped == ["gezi-vlog01"]
    assert sorted(p.name for p in (snap / "projects").iterdir()) == ["_template"]
    assert not (snap / "tests").exists() and not (snap / "recipes").exists()
    assert not (snap / "assets" / "vocab.txt").exists()
    cl = (snap / "CHANGELOG.md").read_text()
    assert "rize25" not in cl and "alt madde" not in cl
    assert "- **Araç:** genel" in cl and "- **Başka:** genel" in cl and "### Eklendi" in cl
    assert "/projects/*" in (snap / ".gitignore").read_text()
    assert json.loads((snap / ".release").read_text())["version"] == "1.0.0"
    assert (snap / "install.sh").exists()
    assert (snap / "README.md").read_text() == "herkese açık sayfa" and not (
        snap / "docs/public"
    ).exists()
    (snap / "docs").mkdir(exist_ok=True)
    (snap / "docs" / "x.md").write_text(f"bkz. {Path.home()}/yt-vlogs")
    assert rel.leaks(snap) == [f"docs/x.md: {Path.home()}"]


def test_a_failed_update_leaves_everything_as_it_was(installed, monkeypatch):
    _, home = installed
    before = git(home, "rev-parse", "HEAD").stdout
    (home / "tool.py").write_text("X = 'elle'\n")
    monkeypatch.setattr(update, "_uv", lambda: "false")  # the environment cannot be synced
    with pytest.raises(update.UpdateError, match="yerinde kaldı"):
        update.apply("0.2.0")
    assert git(home, "rev-parse", "HEAD").stdout == before
    assert (home / "tool.py").read_text() == "X = 'elle'\n"  # the hand edit came back
    assert git(home, "stash", "list").stdout == ""


def test_commits_made_in_the_copy_are_kept_on_a_branch(installed):
    _, home = installed
    git(home, "config", "user.email", "t@t")
    git(home, "config", "user.name", "t")
    (home / "tool.py").write_text("X = 'ajan'\n")
    git(home, "commit", "-qam", "ajanın commit'i")
    summary = update.apply("0.2.0")
    branch = next(b.strip() for b in git(home, "branch").stdout.splitlines() if "yedek-" in b)
    assert branch in summary
    assert "ajan" in git(home, "show", f"{branch}:tool.py").stdout


def test_public_changelog_and_private_terms(tmp_path):
    rel = _release_module()
    text = (
        "# Changelog\n\n## [0.14.0] - x\n- **Kurulum:** genel\n- **`film-a` v2:** özel\n\n"
        "## [0.13.0] - y\n- eski ve özel\n"
    )
    out = rel.public_changelog(text, ["film-a"])
    assert "Kurulum" in out and "film-a" not in out and "0.13.0" not in out and "# Changelog" in out
    words = rel._words(["ali", "8:15"])
    assert words.search("Ali geldi") and words.search("ali-vlog01") and words.search("süre 8:15")
    assert not words.search("alive") and not words.search("kalite")
    (tmp_path / "a.md").write_text("Ali'nin videosu")
    assert rel.leaks(tmp_path, ["ali"]) == ["a.md: Ali"]


def test_a_copy_unpacked_from_an_archive_joins_git_when_it_can(installed, tmp_path, monkeypatch):
    origin, _ = installed
    home = tmp_path / "arsiv"  # what install.sh unpacks before Apple's developer tools exist
    home.mkdir()
    subprocess.run(f"git -C {origin} archive v0.1.0 | tar -x -C {home}", shell=True, check=True)
    (home / "projects" / "benim").mkdir()
    (home / "projects" / "benim" / "edit.py").write_text("# kendi işim\n")
    monkeypatch.setattr(update, "REPO_ROOT", home)
    monkeypatch.setattr(update, "RELEASE_FILE", home / ".release")
    monkeypatch.setattr(update, "has_git", lambda: False)
    assert update.adopt() is False and not (home / ".git").exists()
    monkeypatch.setattr(update, "has_git", lambda: True)
    assert update.adopt() is True
    assert git(home, "status", "--porcelain").stdout == ""  # same files as the tag, work ignored
    assert update.apply("0.2.0").startswith("0.2.0 kuruldu")
    assert (home / "tool.py").read_text() == "X = 'yeni'\n"
    assert (home / "projects" / "benim" / "edit.py").exists()

"""Installed copies: version tags, update notes, applying an update; releasing a version."""

import importlib.util
import json
import shutil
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


# scripts/release.py: prepare (release PR) and publish (tag)


def test_release_turns_unreleased_into_the_version():
    rel = _release_module()
    text = (
        "# Changelog\n\nFormat: x.\n\n## [Yayınlanmadı]\n\n### Eklendi\n- yeni\n\n"
        "## [0.3.0] - 2026-10-09\n### Eklendi\n- üçüncü\n"
    )
    out = rel.cut_changelog(text, "0.4.0", "2026-12-07")
    assert out.startswith(
        "# Changelog\n\nFormat: x.\n\n## [Yayınlanmadı]\n\n## [0.4.0] - 2026-12-07\n\n"
        "### Eklendi\n- yeni\n\n## [0.3.0] - 2026-10-09\n"
    )
    assert rel.section(out, rel.UNRELEASED) == ""
    assert rel.section(out, "## [0.4.0]") == "### Eklendi\n- yeni"
    shown = update.notes(out, "0.3.0", "0.4.0")  # what the studio shows before the update
    assert shown.startswith("## [0.4.0]") and "- yeni" in shown and "üçüncü" not in shown
    with pytest.raises(SystemExit):
        rel.cut_changelog(out, "0.5.0", "2026-12-08")  # nothing unreleased


def test_release_sets_the_version_in_every_file(tmp_path):
    rel = _release_module()
    files = ("pyproject.toml", "src/vlogkit/__init__.py", "uv.lock")
    for f in (*files, ".release"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, tmp_path / f)
    rel.set_version(tmp_path, "9.8.7")
    for f in files:  # one line each, the version
        old, new = (ROOT / f).read_text().splitlines(), (tmp_path / f).read_text().splitlines()
        changed = [b for a, b in zip(old, new, strict=True) if a != b]
        assert len(changed) == 1 and "9.8.7" in changed[0], f
    release = json.loads((tmp_path / ".release").read_text())
    assert release == {**json.loads((ROOT / ".release").read_text()), "version": "9.8.7"}
    (tmp_path / "uv.lock").write_text("")
    with pytest.raises(SystemExit):
        rel.set_version(tmp_path, "9.8.8")


def test_publish_needs_the_merged_release_and_green_ci():
    rel = _release_module()
    ok = "## [Yayınlanmadı]\n\n## [0.4.0] - x\n- yeni\n"
    assert rel.publish_problems(ok, "0.4.0", False, "success") == []
    assert "zaten" in rel.publish_problems(ok, "0.4.0", True, "success")[0]
    assert (
        "prepare 0.4.0"
        in rel.publish_problems("## [Yayınlanmadı]\n- yeni\n", "0.4.0", False, "success")[0]
    )
    later = "## [Yayınlanmadı]\n- sonra\n\n## [0.4.0] - x\n- yeni\n"
    assert "yayınlanmamış" in rel.publish_problems(later, "0.4.0", False, "success")[0]
    assert "sürüyor" in rel.publish_problems(ok, "0.4.0", False, "pending")[0]
    assert "failure" in rel.publish_problems(ok, "0.4.0", False, "failure")[0]
    assert "missing" in rel.publish_problems(ok, "0.4.0", False, "missing")[0]


def test_private_terms_are_whole_words_and_stop_a_release(tmp_path):
    rel = _release_module()
    words = rel._words(["ali", "8:15"])
    assert words.search("Ali geldi") and words.search("ali-vlog01") and words.search("süre 8:15")
    assert not words.search("alive") and not words.search("kalite")
    (tmp_path / "a.md").write_text("Ali'nin videosu")
    assert rel.leaks(tmp_path, ["ali"]) == ["a.md: Ali"]
    (tmp_path / "b.md").write_text(f"bkz. {Path.home()}/yt-vlogs")
    assert f"b.md: {Path.home()}" in rel.leaks(tmp_path, [])
    (tmp_path / "terms.txt").write_text("# kişiler\nali  # arkadaş\n\n")
    assert rel.private_terms(tmp_path / "terms.txt") == ["ali"]
    assert "/scripts/private-terms.txt" in (ROOT / ".gitignore").read_text().splitlines()


@pytest.fixture
def release_repo(tmp_path, monkeypatch):
    """The release repo at 0.3.0 with unreleased work, and the maintainer's clone of it."""
    rel = _release_module()
    origin = tmp_path / "origin"
    (origin / "src" / "vlogkit").mkdir(parents=True)
    git(origin, "init", "-q", "-b", "main")
    git(origin, "config", "user.email", "t@t")
    git(origin, "config", "user.name", "t")
    (origin / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Yayınlanmadı]\n- yeni\n\n## [0.3.0] - x\n- eski\n"
    )
    (origin / "pyproject.toml").write_text('[project]\nname = "vlogkit"\nversion = "0.3.0"\n')
    (origin / "src" / "vlogkit" / "__init__.py").write_text('__version__ = "0.3.0"\n')
    (origin / "uv.lock").write_text('[[package]]\nname = "vlogkit"\nversion = "0.3.0"\n')
    (origin / ".release").write_text(json.dumps({"repo": "r", "version": "0.3.0"}))
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "0.3.0")
    git(origin, "tag", "-a", "v0.3.0", "-m", "0.3.0")
    git(origin, "checkout", "-q", "-b", "elsewhere")  # pushes to main land in a non-bare repo
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    monkeypatch.setattr(rel, "ROOT", clone)
    monkeypatch.setattr(rel, "REPO", str(origin))
    monkeypatch.setattr(rel, "TERMS", tmp_path / "no-terms.txt")
    monkeypatch.setattr(rel, "identity", lambda: ["-c", "user.name=bot", "-c", "user.email=b@b"])
    monkeypatch.setattr(rel, "signs", lambda: False)
    monkeypatch.setattr(rel, "ci_state", lambda sha: "success")
    made = []
    monkeypatch.setattr(rel, "gh", lambda *a: made.append(a) or "https://example.com/pull/7")
    monkeypatch.setattr(rel, "release_page", lambda *a: made.append(a) and "")
    return rel, origin, clone, made


def test_prepare_opens_a_release_pr_and_publish_tags_it(release_repo, capsys):
    rel, origin, clone, made = release_repo
    rel.prepare("0.4.0", dry_run=True)
    assert "5 files changed" in capsys.readouterr().out and not made
    with pytest.raises(SystemExit):
        rel.prepare("0.3.0", dry_run=True)  # not newer than main
    rel.prepare("0.4.0", dry_run=False)
    assert git(clone, "worktree", "list").stdout.count("\n") == 1  # the temporary one is gone
    pr = made.pop()
    assert (
        pr[:2] == ("pr", "create")
        and "release/0.4.0" in pr
        and "- yeni" in pr[pr.index("--body") + 1]
    )
    head = git(origin, "log", "-1", "--format=%s|%ae", "release/0.4.0").stdout.strip()
    assert head == "vlogkit 0.4.0|b@b"
    with pytest.raises(SystemExit, match=r"v0\.3\.0 zaten yayında"):
        rel.publish(dry_run=True)  # the release PR is not merged yet: main is still 0.3.0
    git(origin, "checkout", "-q", "main")
    git(origin, "merge", "-q", "--ff-only", "release/0.4.0")  # the PR is merged
    git(origin, "checkout", "-q", "elsewhere")
    rel.publish(dry_run=True)
    assert not git(origin, "tag", "--list", "v0.4.0").stdout.strip()
    rel.publish(dry_run=False)
    tag = git(origin, "for-each-ref", "refs/tags/v0.4.0", "--format=%(objecttype) %(taggeremail)")
    assert tag.stdout.strip() == "tag <b@b>"  # annotated, by the noreply identity
    assert (
        git(origin, "rev-parse", "v0.4.0^{commit}").stdout
        == git(origin, "rev-parse", "main").stdout
    )
    assert made[-1][:2] == ("v0.4.0", "0.4.0") and "- yeni" in made[-1][2]
    with pytest.raises(SystemExit, match="zaten yayında"):
        rel.publish(dry_run=False)


def test_installers_start_from_the_newest_release():
    for name in ("install.sh", "install.ps1"):
        root, script = (ROOT / name).read_text(), (ROOT / "scripts" / name).read_text()
        assert root == script, f"{name} ile scripts/{name} aynı olmalı"
        assert "--sort=-v:refname" in script and "refs/tags/" in script
        assert "pull --quiet --ff-only origin main" not in script

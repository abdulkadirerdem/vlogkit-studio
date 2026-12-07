"""Removing an installed copy: never a developer checkout, the user's work backed up first."""

import pytest

from vlogkit import uninstall


@pytest.fixture
def copy(tmp_path, monkeypatch):
    home = tmp_path / "yt-vlogs" / "vlogkit"
    (home / "projects" / "benim").mkdir(parents=True)
    (home / "projects" / "benim" / "edit.py").write_text("# proje\n")
    (home / "projects" / "_template").mkdir()
    (home / "pyproject.toml").write_text("[project]\nname = 'vlogkit'\n")
    (home / ".release").write_text('{"repo": "https://example.com/r.git", "version": "1.0.0"}')
    monkeypatch.setattr(uninstall, "REPO_ROOT", home)
    monkeypatch.setattr(uninstall, "VLOGS_ROOT", home.parent)
    monkeypatch.setattr(
        uninstall,
        "APPS",
        {
            "Masaüstü uygulaması (çöpe)": tmp_path / "Desktop" / "vlogkit Stüdyo.app",
            "Uygulamalar'daki uygulama (çöpe)": tmp_path / "Applications" / "vlogkit Stüdyo.app",
        },
    )
    return home


def test_the_script_backs_up_then_removes_only_the_copy(copy, tmp_path, monkeypatch):
    monkeypatch.setattr(uninstall, "_brew", lambda: "/opt/homebrew/bin/brew")
    monkeypatch.setattr(uninstall, "_found", lambda: set())  # setup installed every package
    backup = tmp_path / "yt-vlogs" / "vlogkit-yedek-x"
    text = uninstall.script("app", backup)
    lines = text.splitlines()
    first_rm = next(
        i for i, ln in enumerate(lines) if ln.startswith("rm -rf") and "_template" not in ln
    )
    assert all("cp -R" not in ln for ln in lines[first_rm:])  # every copy happens before removing
    assert lines[-1] == f"rm -rf {copy}"
    assert any(ln.startswith("set -e") for ln in lines[:4])  # a failed backup stops it all
    assert "brew" not in text and "whisper" not in text  # the app only
    full = uninstall.script("all", backup)
    assert "brew uninstall ffmpeg-full whisper-cpp aubio terminal-notifier " in full
    monkeypatch.setattr(uninstall, "_found", lambda: {"terminal-notifier"})  # the Mac had it
    kept = uninstall.script("all", backup)
    assert "brew uninstall ffmpeg-full whisper-cpp aubio >" in kept
    assert "terminal-notifier" not in kept
    assert "tool uninstall mlx-vlm" in full
    with pytest.raises(ValueError):
        uninstall.script("hepsi", backup)


def test_the_plan_lists_what_goes_and_what_stays(copy):
    p = uninstall.plan("app")
    assert p["remove"][0]["path"] == str(copy) and p["remove"][0]["size"] > 0
    assert any("Videoların" in k for k in p["keep"]) and "vlogkit-yedek-" in p["backup"]


def test_a_developer_checkout_or_an_odd_folder_is_never_removed(copy, monkeypatch):
    (copy / ".developer").touch()  # a clone of the release repo someone develops in
    assert not uninstall.allowed()
    (copy / ".developer").unlink()
    (copy / ".release").unlink()
    assert not uninstall.allowed()
    with pytest.raises(RuntimeError, match="geliştirici"):
        uninstall.start("app")
    (copy / ".release").write_text("{}")
    (copy / "pyproject.toml").unlink()
    with pytest.raises(RuntimeError, match="beklenmedik"):
        uninstall.start("app")

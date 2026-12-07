"""Disk: which build files a cleanup may delete, what it frees, and the check before a build."""

import os
import time
from types import SimpleNamespace

import pytest

from vlogkit import disk
from vlogkit.project import Edit

MB = 1 << 20


def _file(path, size=2 * MB, age_days=0.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.truncate(size)
    t = time.time() - age_days * disk.DAY
    os.utime(path, (t, t))
    return path


@pytest.fixture
def tree(tmp_path):
    build, projects = tmp_path / "build", tmp_path / "projects"
    for name in ("film", "_template", "log"):
        (projects / name).mkdir(parents=True)
        (projects / name / "edit.py").write_text("")
    (projects / "notes-only").mkdir()  # no edit.py: not a project
    old, new = build / "film" / "v1", build / "film" / "v2"
    _file(old / "base.mov", 8 * MB, 20)
    _file(old / "parts" / "001.mov", 4 * MB, 20)
    _file(old / "audio.wav", 2 * MB, 20)
    _file(old / "preview.mp4", 3 * MB, 20)  # could be a delivery: never
    _file(old / "audio.json", 10, 20)
    _file(old / "tiny.wav", 1000, 20)  # not worth a rebuild
    _file(new / "base.mov", 8 * MB, 1)
    _file(build / "reels" / "r1" / "base.mov", 2 * MB, 30)
    _file(build / "log" / "ham" / "a.mov", 9 * MB, 40)  # a tool folder: never
    _file(build / "other" / "v1" / "base.mov", 9 * MB, 40)  # not a project: never
    _file(build / "notes-only" / "v1" / "base.mov", 9 * MB, 40)
    _file(build / "log" / "v1" / "a.wav", 9 * MB, 40)  # a project named like a tool folder
    return build, projects


def test_only_old_project_and_reel_intermediates_go(tree):
    build, projects = tree
    units = disk.scan_all(build, projects)
    assert {u.path.relative_to(build).as_posix() for u in units} == {
        "film/v1",
        "film/v2",
        "reels/r1",
    }
    old = disk.plan(14, units)
    files, freed = disk.removable(old)
    names = sorted(p.relative_to(build).as_posix() for p in files)
    assert names == [
        "film/v1/audio.wav",
        "film/v1/base.mov",
        "film/v1/parts/001.mov",
        "reels/r1/base.mov",
    ]
    assert freed == 16 * MB
    assert disk.clean(old) == freed
    assert (build / "film" / "v1" / "preview.mp4").exists()
    assert (build / "film" / "v1" / "audio.json").exists()
    assert (build / "film" / "v2" / "base.mov").exists()
    assert (build / "log" / "ham" / "a.mov").exists()


def test_a_fresh_file_keeps_the_whole_variant(tree):
    build, projects = tree
    _file(build / "film" / "v1" / "overlay.mov", 2 * MB, 0)  # someone built here today
    assert [u.path.name for u in disk.plan(14, disk.scan_all(build, projects))] == ["r1"]


def test_hardlinks_count_once_and_survive_a_link_outside(tree, tmp_path):
    build, projects = tree
    old = build / "film" / "v1"
    shared = _file(build / "film" / "v3" / "big.mov", 6 * MB, 20)
    os.link(shared, old / "big.mov")  # another old variant shares it
    os.link(old / "base.mov", tmp_path / "film_resolve_base.mov")  # a Resolve folder uses it
    units = disk.scan_all(build, projects)
    assert disk.total(units) == 8 * MB + 4 * MB + 2 * MB + 6 * MB + 8 * MB + 2 * MB
    files, freed = disk.removable(disk.plan(14, units))
    assert old / "base.mov" not in files  # deleting it would free nothing
    assert {old / "big.mov", build / "film" / "v3" / "big.mov"} <= set(files)
    assert freed == 4 * MB + 2 * MB + 6 * MB + 2 * MB


def test_compose_rebuilds_what_a_cleanup_deleted(tmp_path, capsys):
    fake = SimpleNamespace(
        base_path=tmp_path / "base.mov",
        overlay_path=_file(tmp_path / "overlay.mov"),
        audio_path=tmp_path / "audio.wav",
    )
    assert Edit.plan_steps(fake, ["compose"]) == ["base", "audio", "compose"]
    assert "base.mov yok" in capsys.readouterr().out
    assert Edit.plan_steps(fake, ["overlay", "base"]) == ["base", "overlay"]
    with pytest.raises(ValueError):
        Edit.plan_steps(fake, ["render"])


def test_a_build_that_does_not_fit_stops_before_it_starts(monkeypatch, tmp_path):
    need = disk.build_need(3840, 2160, 29.97, 258, ["base", "overlay", "audio", "compose"])
    assert 30e9 < need < 45e9  # base.mov alone was 27 GB for this 4K vlog
    monkeypatch.setattr(disk, "free_bytes", lambda where=None: need + 1e9)
    with pytest.raises(disk.NoSpace, match="vlogkit disk"):
        disk.ensure(need, tmp_path)
    monkeypatch.setattr(disk, "free_bytes", lambda where=None: need + 20e9)
    assert "disk az" in disk.ensure(need, tmp_path)
    monkeypatch.setattr(disk, "free_bytes", lambda where=None: need + 100e9)
    assert disk.ensure(need, tmp_path) is None


def test_a_variant_another_project_reads_from_stays(tree):
    build, projects = tree
    (projects / "shorts").mkdir()
    (projects / "shorts" / "edit.py").write_text(
        'TRIP = BUILD_DIR / "film" / "v1" / "voice_df.wav"\nOLD = "build/reels/r1/plan.json"\n'
    )
    assert disk.borrowed(projects) == {("film", "v1"), ("reels", "r1")}
    assert disk.plan(14, disk.scan_all(build, projects)) == []


def test_a_rebuild_counts_the_files_it_overwrites(tmp_path, monkeypatch):
    work = tmp_path / "w"
    monkeypatch.setattr(disk, "build_need", lambda *a: 10 * MB)
    fake = SimpleNamespace(
        base_path=_file(work / "base.mov", 8 * MB),
        overlay_path=work / "overlay.mov",
        audio_path=work / "audio.wav",
        output_path=work / "out.mp4",
        layout=SimpleNamespace(size=(1920, 1080)),
        fps=30,
        duration=10.0,
    )
    assert Edit.space_needed(fake, ["base"]) == 2 * MB  # base.mov's space comes back
    assert Edit.space_needed(fake, ["overlay"]) == 10 * MB

"""Footage log: chunking, camera-handling rules, notes that survive re-runs, a synthetic run."""

import json
from pathlib import Path

import pytest
from PIL import Image

from vlogkit.analysis import footage, vision
from vlogkit.analysis.footage import Chunk, Clip, Log, Sample
from vlogkit.ff import ffmpeg


def S(t, face=0.0, luma=110.0, sharp=10.0, edge=False):
    return Sample(t, luma, sharp, 0.8, face, edge)


def series(duration, over=None):
    """Samples every 0.5 s; `over` maps a time range (a, b) to Sample overrides."""
    out = []
    for i in range(int(duration * footage.SAMPLE_FPS)):
        t = i / footage.SAMPLE_FPS
        kw = {}
        for (a, b), v in (over or {}).items():
            if a <= t < b:
                kw.update(v)
        out.append(S(t, **kw))
    return out


# --------------------------------------------------------------------------- chunks
def test_chunk_spans_split_long_takes_and_merge_slivers():
    spans = footage.chunk_spans(20.0, [6.0, 6.5], target=4.0)
    assert spans[0] == (0.0, 6.0) or spans[0][1] == pytest.approx(3.0)
    assert all(b - a >= 1.0 for a, b in spans)  # 6.0-6.5 merged into a neighbour
    assert spans[-1][1] == 20.0 and len(spans) >= 5


def test_cuts_from_motion():
    motion = [0.5] * 50
    motion[20] = motion[21] = 12.0  # one cut, two frames over threshold
    motion[40] = 9.0
    assert footage.cuts_from(motion) == [2.0, 4.0]


# --------------------------------------------------------------------------- handling
def test_head_and_tail_handling_until_the_picture_settles():
    # a static room shot: usual face 0.13; the take starts with the creator at the lens (0.3)
    # and ends with them reaching for the button (face 0.33)
    samples = series(
        30.0, {(0, 30): {"face": 0.13}, (0, 1.5): {"face": 0.3}, (28, 30): {"face": 0.33}}
    )
    ms = footage.judge(samples, [0.5] * 300)
    spans = footage.handling(ms, 30.0)
    assert spans[0] == (0.0, pytest.approx(1.5))
    assert spans[-1][0] == pytest.approx(28.0) and spans[-1][1] == 30.0


def test_short_burst_at_the_lens_is_handling_but_a_selfie_is_not():
    # a mid-take burst: covered lens for 2 s
    samples = series(40.0, {(0, 40): {"face": 0.13}, (20, 22): {"luma": 5.0}})
    spans = footage.handling(footage.judge(samples, [0.5] * 400), 40.0)
    assert (20.0, 22.0) in spans
    # a selfie clip: the face is always big, that is the shot itself
    selfie = series(40.0, {(0, 40): {"face": 0.35}, (10, 20): {"face": 0.4}})
    assert footage.handling(footage.judge(selfie, [2.0] * 400), 40.0) == []


def test_a_jolt_then_a_settle_at_the_head():
    samples = series(20.0, {(0, 20): {"face": 0.0}})
    motion = [15.0] * 20 + [1.0] * 180  # grabbing the camera for the first 2 s
    spans = footage.handling(footage.judge(samples, motion), 20.0)
    assert spans and spans[0][0] == 0.0 and 2.0 <= spans[0][1] <= 3.0


def test_chunk_flags():
    m = footage.Measured
    assert footage.chunk_flags([m(0, True, False, False, False)] * 3, 1.0, False) == ["çok yakın"]
    assert footage.chunk_flags([m(0, False, True, True, False)] * 2, 12.0, False) == [
        "karanlık",
        "bulanık",
        "sarsıntı",
    ]
    assert footage.chunk_flags([], 0.0, True) == ["kurulum"]


# --------------------------------------------------------------------------- notes / selects
def _log():
    ks = [
        Chunk("a.mp4", 0.0, 1.5, flags=["kurulum"]),
        Chunk("a.mp4", 1.5, 5.0),
        Chunk("a.mp4", 5.0, 9.0),
        Chunk("a.mp4", 9.0, 10.0, flags=["çok yakın"], keep=True),
        Chunk("b.mp4", 0.0, 4.0, flags=["bulanık"]),
    ]
    return Log(
        "x",
        [
            Clip("a.mp4", "a.mp4", None, 10, 1, 1, [], ks[:4]),
            Clip("b.mp4", "b.mp4", None, 4, 1, 1, [], ks[4:]),
        ],
    )


def test_selects_skip_flags_unless_kept():
    assert footage.selects(_log()) == [("a.mp4", 1.5, 10.0)]


def test_notes_survive_a_rerun(tmp_path):
    old = _log()
    old.clips[0].chunks[2].desc, old.clips[0].chunks[2].beat = "kapıdan çıkıyor", "evden çıkış"
    old.clips[0].chunks[1].keep = False
    path = old.save(tmp_path / "log.json")
    new = footage.merge_notes(_log(), Log.load(path))
    assert new.clips[0].chunks[2].beat == "evden çıkış" and new.clips[0].chunks[1].keep is False
    assert footage.selects(new) == [("a.mp4", 5.0, 10.0)]
    md = footage.markdown(new)
    assert "evden çıkış · kapıdan çıkıyor" in md and "| kurulum |" in md


def test_clip_order_follows_the_recording_time(tmp_path):
    for name in ["DJI_20260928141358_0010_D.MP4", "DJI_20260928130528_0001_D.MP4", "zz.mp4"]:
        (tmp_path / name).write_bytes(b"x")
    names = [p.name for p in footage.clips_in(tmp_path)]
    assert names[:2] == ["DJI_20260928130528_0001_D.MP4", "DJI_20260928141358_0010_D.MP4"]
    assert footage.recorded_at("DJI_20260928130528_0001_D.MP4").hour == 13


# --------------------------------------------------------------------------- real runs
@pytest.mark.ffmpeg
def test_log_of_a_synthetic_take(tmp_path):
    clip_dir = tmp_path / "ham"
    clip_dir.mkdir()
    src = clip_dir / "take.mp4"
    # 1.5 s covered lens, 7 s picture, 1.5 s covered lens: the head and tail are handling
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=30:d=1.5",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=7",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=30:d=1.5",
            "-filter_complex",
            "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
            "-map",
            "[v]",
            "-pix_fmt",
            "yuv420p",
            src,
        ]
    )
    out = tmp_path / "log"
    lg = footage.log(clip_dir, out, speech=False)
    ks = lg.clips[0].chunks
    assert ks[0].flags == ["kurulum"] and ks[0].t0 == 0.0 and ks[0].t1 <= 2.5
    assert ks[-1].flags == ["kurulum"] and ks[-1].t1 == pytest.approx(10.0, abs=0.1)
    assert any(not k.flags for k in ks)
    assert Path(lg.clips[0].sheets[0]).exists() and (out / "log.md").exists()
    # a note written after looking survives a second (cached) run
    d = json.loads((out / "log.json").read_text())
    d["clips"][0]["chunks"][1]["desc"] = "test deseni"
    (out / "log.json").write_text(json.dumps(d))
    again = footage.log(clip_dir, out, speech=False)
    assert again.clips[0].chunks[1].desc == "test deseni"


@pytest.mark.skipif(not vision.available(), reason="Vision needs macOS + swiftc")
def test_vision_reads_a_frame(tmp_path):
    img = tmp_path / "f.png"
    Image.new("RGB", (480, 270), (60, 120, 200)).save(img)
    seen = vision.read([img])[str(img)]
    assert isinstance(seen.faces, list) and isinstance(seen.labels, list)
    assert seen.face_height == 0.0


def _tiled(t, hit_tiles=0, **kw):
    s = S(t, **kw)
    s.tile_luma = [100.0] * 16
    s.tile_sharp = [10.0] * 16
    for i in range(hit_tiles):  # a dark, blurry body in front of part of the lens
        s.tile_luma[i], s.tile_sharp[i] = 40.0, 1.0
    return s


def test_something_at_the_lens_of_a_static_shot():
    med = ([100.0] * 16, [10.0] * 16)
    assert footage.occluded(_tiled(0, 4), *med)
    assert not footage.occluded(_tiled(0, 2), *med)
    # a propped-up camera: someone walks past the lens 10-14 s, then picks the camera up 14-15 s
    samples = [
        _tiled(i / 2, 4 if 20 <= i < 28 else 0, face=0.4 if 28 <= i < 30 else 0.0)
        for i in range(120)
    ]
    ms = footage.judge(samples, [0.3] * 600)
    assert any(m.occluded for m in ms)
    spans = footage.handling(ms, 60.0)
    assert any(a <= 10.0 and b >= 15.0 and b - a <= footage.MAX_BURST for a, b in spans)
    # the same picture from a moving camera: tiles change all the time, no occlusion claim
    moving = footage.judge(samples, [3.0] * 600)
    assert not any(m.occluded for m in moving)


def test_a_long_close_moment_is_content_not_handling():
    # showing a product to the lens for 16 s: "çok yakın" (information), not "kurulum"
    samples = series(60.0, {(0, 60): {"face": 0.12}, (20, 36): {"face": 0.3}})
    ms = footage.judge(samples, [0.5] * 600)
    assert not any(a >= 18 and b <= 38 for a, b in footage.handling(ms, 60.0))
    close = [m for m in ms if 20 <= m.t < 36]
    assert footage.chunk_flags(close, 0.5, False) == ["çok yakın"]


def test_only_blocking_flags_leave_the_selects():
    assert Chunk("a", 0, 1, flags=["çok yakın", "sarsıntı"]).usable
    assert not Chunk("a", 0, 1, flags=["kurulum"]).usable
    assert Chunk("a", 0, 1, flags=["bulanık"], keep=True).usable
    assert not Chunk("a", 0, 1, keep=False).usable

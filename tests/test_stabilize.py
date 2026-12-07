"""video.stabilize: vid.stab two-pass filters; a synthetic shaky clip gets measurably steadier."""

import random
import tempfile
from itertools import pairwise
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat

from vlogkit.ff import ffmpeg, probe
from vlogkit.video import stabilize


def test_filters_and_presets():
    s = stabilize.preset("running")
    assert s.smoothing >= 20 and s.optzoom == 2
    det = s.detect("/tmp/a:b.trf")
    assert det.startswith("vidstabdetect=result='/tmp/a\\:b.trf'") and "shakiness=8" in det
    tr = stabilize.transform_filter("/x.trf", "tripod-ish")
    assert tr.startswith("vidstabtransform=input='/x.trf'") and "tripod=1" in tr
    assert tr.endswith("unsharp=5:5:0.6:3:3:0.3")
    assert "unsharp" not in stabilize.transform_filter("/x.trf", "walking", sharpen=False)
    assert "smoothing=40" in stabilize.transform_filter("/x.trf", "walking", smoothing=40)
    assert set(stabilize.PRESETS) == {"running", "walking", "tripod-ish"}


def _texture(path: Path, size: int = 480) -> Path:
    rnd = random.Random(5)
    im = Image.new("L", (size, size), 128)
    d = ImageDraw.Draw(im)
    for _ in range(400):
        x, y, w, h = (rnd.randrange(size) for _ in range(4))
        d.rectangle((x, y, x + w // 6, y + h // 6), fill=rnd.randrange(256))
    im.convert("RGB").save(path)
    return path


def _shaky(tmp: Path, frames: int = 60) -> Path:
    """A static picture seen through a jittering 320x320 window (known camera shake)."""
    out = tmp / "shaky.mp4"
    x = "80+14*sin(n*0.9)+6*sin(n*2.7)"
    y = "80+10*cos(n*1.3)+5*sin(n*3.1)"
    ffmpeg(["-y", "-loop", "1", "-framerate", "30", "-i", _texture(tmp / "tex.png"),
            "-vf", f"crop=320:320:'{x}':'{y}'", "-frames:v", str(frames),
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "10", out])  # fmt: skip
    return out


def _shift(a: Image.Image, b: Image.Image, search: int = 12) -> tuple[int, int]:
    """Global (dx, dy) that best maps frame a onto frame b (brute force, small images)."""
    w, h = a.size
    best, arg = None, (0, 0)
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            ca = a.crop((max(0, dx), max(0, dy), w + min(0, dx), h + min(0, dy)))
            cb = b.crop((max(0, -dx), max(0, -dy), w + min(0, -dx), h + min(0, -dy)))
            err = ImageStat.Stat(ImageChops.difference(ca, cb)).mean[0]
            if best is None or err < best:
                best, arg = err, (dx, dy)
    return arg


def mean_jitter(path: Path, scale: int = 160) -> float:
    """Mean frame-to-frame global shift in px of a `scale`-wide copy."""
    with tempfile.TemporaryDirectory() as tmp:
        ffmpeg(["-y", "-i", path, "-vf", f"scale={scale}:-2,format=gray", Path(tmp) / "f%04d.png"])
        frames = [Image.open(p).convert("L") for p in sorted(Path(tmp).glob("f*.png"))]
    shifts = [_shift(a, b) for a, b in pairwise(frames)]
    return sum(abs(dx) + abs(dy) for dx, dy in shifts) / len(shifts)


@pytest.mark.ffmpeg
def test_stabilize_reduces_jitter_and_keeps_frames(tmp_path):
    shaky = _shaky(tmp_path)
    out = stabilize.stabilize(shaky, tmp_path / "stab.mov", "tripod-ish")
    info = probe(out, count_frames=True)
    assert info.frames == 60  # frame-accurate: same count as the input
    before, after = mean_jitter(shaky), mean_jitter(out)
    assert before > 2.0
    assert after < 0.3 * before, (before, after)


@pytest.mark.ffmpeg
def test_analyze_then_filter_in_a_chain(tmp_path):
    shaky = _shaky(tmp_path, frames=45)
    trf = stabilize.analyze(shaky, tmp_path / "s.trf", "walking", start=0.5)
    assert trf.stat().st_size > 0
    out = tmp_path / "chain.mp4"
    vf = stabilize.transform_filter(trf, "walking") + ",format=yuv422p10le,format=yuv420p"
    ffmpeg(["-y", "-ss", "0.5", "-i", shaky, "-vf", vf, "-c:v", "libx264", out])
    assert probe(out, count_frames=True).frames == 30  # 45 frames minus the first 0.5 s
    assert mean_jitter(out) < mean_jitter(shaky)

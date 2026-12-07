"""Apple VideoToolbox processing (video/vt.py): command lines, the tone fit, real runs if available."""

import pytest

from vlogkit.ff import ffmpeg, probe
from vlogkit.video import vt


def test_commands():
    assert vt.command("upscale", "a.mov", "b.mov", denoise=True, strength=0.3) == [
        "upscale",
        "a.mov",
        "b.mov",
        "--scale",
        "4",
        "--denoise",
        "--strength",
        "0.3",
    ]
    assert vt.command("upscale", "a", "b") == ["upscale", "a", "b", "--scale", "4"]
    assert vt.command("interpolate", "a", "b", factor=4, slowmo=True)[-3:] == [
        "--factor",
        "4",
        "--slowmo",
    ]
    assert vt.command("interpolate", "a", "b")[-2:] == ["--factor", "2"]
    assert vt.command("motionblur", "a", "b", strength=80)[-2:] == ["--blur", "80"]
    with pytest.raises(ValueError):
        vt.command("sharpen", "a", "b")


def test_fit_levels_undoes_a_tone_shift():
    got = [64 + i % 876 for i in range(5000)]
    target = [round(1.04 * x + 3) for x in got]
    a, b = vt.fit_levels(target, got, step=1)
    assert a == pytest.approx(1.04, abs=1e-3) and b == pytest.approx(3, abs=0.6)
    a, _ = vt.fit_levels([2 * x for x in got], got)
    assert a == 1.15  # never a wild correction
    assert vt.levels_filter(1.04, 3.0) == "lutyuv=y=clip(val*1.04000+3.000\\,64\\,940)"


# --------------------------------------------------------------------------- real runs
needs_vt = pytest.mark.skipif(
    not vt.available(), reason="VTFrameProcessor yok (macOS 26 + Apple silicon)"
)


@pytest.fixture
def clip(tmp_path):
    """1 s of moving test pattern with sound, starting at 0.1 s (a leading empty edit)."""
    p = tmp_path / "src.mov"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:d=1",
            "-vf",
            "setpts=PTS+0.1/TB",
            "-c:v",
            "prores_ks",
            "-profile:v",
            "3",
            "-pix_fmt",
            "yuv422p10le",
            "-c:a",
            "pcm_s16le",
            p,
        ]
    )
    return p


@pytest.mark.ffmpeg
@needs_vt
def test_upscale_keeps_frames_tone_and_sound(clip, tmp_path):
    out = vt.upscale(clip, tmp_path / "up.mov", target=(640, 360))
    info = probe(out, count_frames=True)
    assert (info.width, info.height, info.frames) == (640, 360, 30)  # no extra frame from the edit
    assert info.has_audio
    # tone matched back to the source: same mean luma (the model alone shifts it by a few %)
    ref = vt._prepare(clip, tmp_path / "ref.mov")
    mean = lambda path: sum(sum(p) / len(p) for p in vt._luma(path, [0, 15, 29], (320, 180))) / 3  # noqa: E731
    assert mean(out) == pytest.approx(mean(ref), rel=0.01)


@pytest.mark.ffmpeg
@needs_vt
def test_upscale_with_crop(clip, tmp_path):
    out = vt.upscale(clip, tmp_path / "crop.mov", vf="crop=160:90:0:0", audio=False)
    info = probe(out, count_frames=True)
    assert (info.width, info.height, info.frames) == (640, 360, 30)
    assert not info.has_audio


@pytest.mark.ffmpeg
@needs_vt
def test_denoise_interpolate_motion_blur(clip, tmp_path):
    assert probe(vt.denoise(clip, tmp_path / "dn.mov"), count_frames=True).frames == 30
    slow = probe(vt.interpolate(clip, tmp_path / "slow.mov", factor=2), count_frames=True)
    assert slow.frames == 60 and slow.duration == pytest.approx(2.0, abs=0.05)  # 2x slower
    fast = probe(
        vt.interpolate(clip, tmp_path / "fast.mov", factor=2, slowmo=False), count_frames=True
    )
    assert fast.frames == 60 and fast.duration == pytest.approx(1.0, abs=0.05) and fast.has_audio
    assert (
        probe(vt.motion_blur(clip, tmp_path / "mb.mov", strength=80), count_frames=True).frames
        == 30
    )


@pytest.mark.ffmpeg
@needs_vt
def test_interpolate_can_denoise_the_result(clip, tmp_path):
    slow = vt.interpolate(clip, tmp_path / "slow_dn.mov", factor=2, denoise=1.0)
    info = probe(slow, count_frames=True)
    assert info.frames == 60 and info.duration == pytest.approx(2.0, abs=0.05)
    ref = vt._prepare(clip, tmp_path / "ref.mov")
    mean = lambda path, frames: sum(sum(p) / len(p) for p in vt._luma(path, frames, (320, 180)))  # noqa: E731
    assert mean(slow, [0, 30, 58]) / 3 == pytest.approx(mean(ref, [0, 15, 29]) / 3, rel=0.02)

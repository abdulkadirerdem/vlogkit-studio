"""video.fx: frame-exact speed ramps / freezes and cut transitions that touch only their window.

The ffmpeg tests compare per-frame MD5s (`-f framemd5`) of the effect's output with the
untouched source: frames outside the effect must be bit-identical, frames inside must change.
"""

from itertools import pairwise

import pytest

from vlogkit.audio import synth
from vlogkit.ff import ffmpeg, probe
from vlogkit.video.fx import CutFX, Freeze, Glitch, SpeedRamp, WhipPan, ramp_audio, ramp_whoosh

SRC = "testsrc2=s=320x240:r=30000/1001:d=20"
PIX = "yuv422p10le"  # the pipeline's intermediate format (graph.SEGMENT_TAIL)


def md5s(chain: str | None, frames: int, pix: str = PIX) -> list[str]:
    """Per-frame MD5 of the first `frames` testsrc2 frames, optionally through `chain`."""
    vf = f"trim=end_frame={frames},setpts=PTS-STARTPTS,format={pix}"
    if chain:
        vf += f",{chain}"
    r = ffmpeg(["-f", "lavfi", "-i", SRC, "-vf", vf, "-f", "framemd5", "-"], capture=True)
    return [ln.rsplit(",", 1)[1].strip() for ln in r.stdout.splitlines() if ln and ln[0] != "#"]


# --------------------------------------------------------------------------- pure python
def test_ramp_math():
    r = SpeedRamp.through(3.0, peak=4, ramp=0.6)
    assert r.src_frames == 90
    # 0.6 s eased ramps both ends + 1.8 s at 4x: well under half the source length
    assert 25 <= r.frames <= 40 and r.out_duration == pytest.approx(r.frames / 29.97, abs=1e-3)
    src = r.source_frames()
    assert src[0] == 0 and src[-1] >= 85
    assert all(b >= a for a, b in pairwise(src))  # never goes backwards
    steps = [b - a for a, b in pairwise(src)]
    assert steps[0] == 1 and max(steps) == 4  # starts at 1x, peaks at 4x
    assert r.speed(0.0) == 1 and r.speed(1.5) == 4
    assert 0 < r.peak_time() < r.out_duration


def test_constant_speed_has_an_even_cadence():
    # 2x: exactly every other frame (exact .5 rounding ties must not wobble with float noise)
    r = SpeedRamp(((0.0, 2.0),), 2.0)
    assert r.frames == 30 and r.source_frames() == list(range(0, 60, 2))


def test_whip_profile_eases_into_and_out_of_the_cut():
    prof = WhipPan(50, before=4, after=4).profile()
    assert [k for k, _, _ in prof] == list(range(46, 54))
    offs = [o for _, o, _ in prof]
    assert offs[3] == pytest.approx(0.55) and offs[4] == pytest.approx(-0.55)  # peak at the cut
    assert abs(offs[0]) < abs(offs[1]) < abs(offs[3])  # accelerates out
    assert abs(offs[7]) < abs(offs[5])  # decelerates in


def test_glitch_is_seeded():
    assert Glitch(30, seed=1).filter() == Glitch(30, seed=1).filter()
    assert Glitch(30, seed=1).filter() != Glitch(30, seed=2).filter()


def test_ramp_whoosh_peaks_at_fastest_moment():
    r = SpeedRamp.through(3.0, peak=4, ramp=0.6)
    chain = ramp_whoosh(r, at=10.0, dur=0.5)
    start = 10.0 + r.peak_time() - 0.38
    assert chain == synth.whoosh(start, dur=0.5, gain=0.9)


# --------------------------------------------------------------------------- ffmpeg
pytestmark_ff = pytest.mark.ffmpeg


@pytestmark_ff
@pytest.mark.parametrize(
    "ramp",
    [
        SpeedRamp.through(3.0, peak=4, ramp=0.6),
        # slow motion in the middle: frames repeat
        SpeedRamp(((0.0, 1.0), (0.5, 0.4), (1.5, 0.4), (2.0, 1.0)), 2.0),
        # > 500 source frames: the setpts curve is sampled, the prediction must still match
        SpeedRamp.through(18.0, peak=3, ramp=2.0),
    ],
    ids=["fast", "slow", "long"],
)
def test_speed_ramp_is_frame_exact(ramp):
    src = md5s(None, ramp.src_frames)
    out = md5s(ramp.filter(), ramp.src_frames)
    assert len(out) == ramp.frames
    assert out == [src[i] for i in ramp.source_frames()]


@pytestmark_ff
def test_freeze_holds_one_frame_and_leaves_the_rest():
    fr = Freeze(frame=10, hold=1.0)
    src = md5s(None, 40)
    out = md5s(fr.filter(320, 240), 40)
    a, b = fr.held
    assert len(out) == fr.frames(40) == 40 + 30
    assert out[:a] == src[:a]
    assert out[a : b + 1] == [src[10]] * (b - a + 1)
    assert out[b + 1 :] == src[11:]


@pytestmark_ff
def test_freeze_photo_punch_only_touches_the_hold():
    fr = Freeze(frame=10, hold=0.5, punch=0.1, photo=True)
    src = md5s(None, 30)
    out = md5s(fr.filter(320, 240), 30)
    a, b = fr.held
    assert out[:a] == src[:a] and out[b + 1 :] == src[11:]
    held = out[a : b + 1]
    assert src[10] not in held
    assert len(set(held[:4])) == 4  # the shutter flash fades over 4 frames
    assert held[4] != held[-1]  # then the punch-in moves the picture


@pytestmark_ff
@pytest.mark.parametrize(
    "fx",
    [Glitch(30, before=3, after=4), WhipPan(30, before=4, after=4), WhipPan(30, angle=90)],
    ids=["glitch", "whip", "whip-vertical"],
)
def test_cut_fx_only_changes_its_window(fx):
    src = md5s(None, 60)
    out = md5s(fx.filter(), 60)
    w = fx.window
    assert len(out) == 60
    assert out[: w.start] == src[: w.start] and out[w.stop :] == src[w.stop :]
    assert all(out[k] != src[k] for k in w)


@pytestmark_ff
def test_cut_fx_in_8bit_too():
    fx = CutFX().add(Glitch(10, before=2, after=2)).add(WhipPan(30, before=2, after=2))
    src = md5s(None, 40, pix="yuv420p")
    out = md5s(fx.filter(), 40, pix="yuv420p")
    changed = [k for k in range(40) if out[k] != src[k]]
    assert changed == [8, 9, 10, 11, 28, 29, 30, 31]


@pytestmark_ff
def test_ramp_audio_matches_the_picture(tmp_path):
    wav = tmp_path / "tone.wav"
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=440:d=5:r=48000", "-ac", "2", wav])
    r = SpeedRamp.through(3.0, peak=4, ramp=0.6)
    out = tmp_path / "ramp.wav"
    fc = ramp_audio(r, 0, src_start=1.0, at=0.5) + "[out]"
    ffmpeg(["-y", "-i", wav, "-filter_complex", fc, "-map", "[out]", out])
    assert probe(out).duration == pytest.approx(0.5 + r.out_duration, abs=0.005)
    loud = ffmpeg(
        ["-i", out, "-af", "volumedetect", "-f", "null", "-"], loglevel="info", capture=True
    )
    assert "mean_volume: -inf" not in loud.stderr

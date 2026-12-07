import math
import random
import time
import wave
from array import array

import pytest

from vlogkit.audio.sync import LOW, Sync, _ncc, _peak, _pearson, _xcorr, align_filter, offset
from vlogkit.ff import ffmpeg

RATE = 16000


def _bursts(path, seconds, seed):
    """Noise bursts of random length, loudness and spacing (speech-like, never periodic)."""
    rng = random.Random(seed)
    pcm = array("h", bytes(2 * round(seconds * RATE)))
    t = rng.uniform(0.1, 0.5)
    while t < seconds - 0.5:
        i, n, g = round(t * RATE), round(rng.uniform(0.03, 0.4) * RATE), rng.uniform(0.05, 0.9)
        pcm[i : i + n] = array("h", (int(v * g) for v in array("h", rng.randbytes(2 * n))))
        t += n / RATE + rng.uniform(0.05, 0.8)
    return _write(path, pcm)


def _bed(path, seconds, seed):
    """Quiet continuous noise whose level wanders +-3 dB (a soft music bed): little spread."""
    rng = random.Random(seed)
    pcm = array("h")
    while len(pcm) < seconds * RATE:
        n, g = round(rng.uniform(0.05, 0.3) * RATE), 0.1 * rng.uniform(0.7, 1.3)
        pcm.extend(int(v * g) for v in array("h", rng.randbytes(2 * n)))
    return _write(path, pcm[: seconds * RATE])


def _write(path, pcm):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return path


def _copy(
    src, out, *, skip=0.0, length=None, gain=1.0, eq="", noise=0.0, speed=1.0, rate=RATE,
    stereo=False,
):  # fmt: skip
    """`src` from `skip` s on (`length` s of it): quieter, filtered (`eq`), with white + rumble
    noise, sped up, resampled."""
    end = f":duration={length}" if length else ""
    graph = f"[0:a]atrim=start={skip}{end},asetpts=PTS-STARTPTS,volume={gain}"
    if eq:
        graph += f",{eq}"
    if speed != 1.0:
        graph += f",asetrate={round(RATE * speed)},aresample={RATE}"
    if noise:
        graph += (
            f"[s];anoisesrc=r={RATE}:a={noise}:c=white:seed=7[w];"
            f"anoisesrc=r={RATE}:a={noise * 4}:c=brown:seed=8[b];"
            "[s][w][b]amix=inputs=3:normalize=0:duration=first"
        )
    graph += f",aresample={rate}" + (",pan=stereo|c0=c0|c1=c0" if stereo else "")
    ffmpeg(["-y", "-i", src, "-filter_complex", graph + "[out]", "-map", "[out]", out])
    return out


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return _bursts(tmp_path_factory.mktemp("sync") / "base.wav", 60, seed=1)


@pytest.fixture(scope="module")
def loud_quiet_loud(tmp_path_factory):
    """3 min over a -60 dB noise floor: loud bursts, a quiet bed (60-120 s), loud bursts.
    Standardised over the whole file the bed barely moves, so a raw correlation ranks some
    loud stretch above the true match."""
    d = tmp_path_factory.mktemp("lql")
    parts = [_bursts(d / "0.wav", 60, seed=10), _bed(d / "1.wav", 60, 11),
             _bursts(d / "2.wav", 60, seed=12)]  # fmt: skip
    out = d / "ref.wav"
    graph = (
        "[0:a][1:a][2:a]concat=n=3:v=0:a=1[c];anoisesrc=r=16000:a=0.001:seed=9[n];"
        "[c][n]amix=inputs=2:normalize=0:duration=first[a]"
    )
    ffmpeg(["-y", *(a for p in parts for a in ("-i", p)), "-filter_complex", graph,
            "-map", "[a]", out])  # fmt: skip
    return out


def test_xcorr_matches_the_direct_sum():
    rng = random.Random(3)
    x = [rng.gauss(0, 1) for _ in range(37)]
    y = [rng.gauss(0, 1) for _ in range(20)]
    c = _xcorr(x, y)
    for lag in (-19, -4, 0, 5, 36):
        direct = sum(x[t + lag] * y[t] for t in range(len(y)) if 0 <= t + lag < len(x))
        assert c[lag + len(y) - 1] == pytest.approx(direct)


def test_ncc_is_pearson_over_each_lags_own_overlap():
    rng = random.Random(5)
    x = [rng.gauss(0, 1) for _ in range(80)]
    y = [3 * v + 7 + rng.gauss(0, 0.5) for v in x[30:50]]  # x[30:50], rescaled and noisier
    first, r = _ncc(x, y, need=10)
    assert first == 10 - len(y)
    assert max(range(len(r)), key=r.__getitem__) + first == 30
    for lag in (-5, 12, 30, 65):  # partial and full overlaps
        a, b = max(0, -lag), min(len(y), len(x) - lag)
        assert r[lag - first] == pytest.approx(_pearson(x, y, lag, a, b))


def test_peak_reads_between_the_steps():
    lag, value = _peak(lambda k: -((k - 3.3) ** 2), range(10))
    assert lag == pytest.approx(3.3)
    assert value == pytest.approx(-0.09)


def test_align_filter_delays_a_late_start_and_trims_an_early_one():
    assert align_filter(Sync(3.3456, 0.9, None, 60)) == "adelay=delays=3345.600:all=1"
    assert align_filter(Sync(-2.5, 0.9, None, 60)) == "atrim=start=2.500000,asetpts=PTS-STARTPTS"


@pytest.mark.ffmpeg
def test_a_late_quiet_noisy_copy_is_found_to_the_millisecond(base, tmp_path):
    # the "phone": starts 3.3456 s into the camera recording, 12 dB quieter, under white noise
    # and rumble, 44.1 kHz stereo
    other = _copy(base, tmp_path / "o.wav", skip=3.3456, gain=0.25, noise=0.05, rate=44100,
                  stereo=True)  # fmt: skip
    s = offset(base, other)
    assert s.offset == pytest.approx(3.3456, abs=0.001)
    assert s.reliable and s.confidence > 0.6
    assert s.overlap == pytest.approx(60 - 3.3456, abs=0.01)
    assert abs(s.drift) < 0.001
    # lined up with align_filter it starts with the camera
    aligned = tmp_path / "aligned.wav"
    ffmpeg(["-y", "-i", other, "-af", align_filter(s), aligned])
    assert offset(base, aligned).offset == pytest.approx(0, abs=0.001)


@pytest.mark.ffmpeg
def test_a_copy_that_started_first_has_a_negative_offset(base, tmp_path):
    ref = _copy(base, tmp_path / "ref.wav", skip=2.0417, rate=48000)  # camera started later
    other = _copy(base, tmp_path / "o.wav", gain=3.0)
    s = offset(ref, other)
    assert s.offset == pytest.approx(-2.0417, abs=0.001)
    assert s.reliable
    aligned = tmp_path / "aligned.wav"
    ffmpeg(["-y", "-i", other, "-af", align_filter(s), aligned])
    assert offset(ref, aligned).offset == pytest.approx(0, abs=0.001)


@pytest.mark.ffmpeg
@pytest.mark.parametrize("length", [15, 30])
def test_a_short_phone_clip_of_a_quiet_stretch_is_found_in_a_long_loud_recording(
    loud_quiet_loud, tmp_path, length
):
    # the quiet stretch must win on its own overlap, not lose to a louder, more varied one
    phone = _copy(loud_quiet_loud, tmp_path / "phone.wav", skip=75.25, length=length, gain=0.5,
                  eq="highpass=f=250,lowpass=f=3000", noise=0.01, rate=44100)  # fmt: skip
    s = offset(loud_quiet_loud, phone)
    assert s.offset == pytest.approx(75.25, abs=0.001)
    assert s.reliable


@pytest.mark.ffmpeg
@pytest.mark.parametrize("length", [15, 20, 60])
def test_an_exact_excerpt_is_found_with_high_confidence(loud_quiet_loud, tmp_path, length):
    clip = _copy(loud_quiet_loud, tmp_path / "clip.wav", skip=62.5, length=length)
    s = offset(loud_quiet_loud, clip)
    assert s.offset == pytest.approx(62.5, abs=0.0005)
    assert s.confidence > 0.5


@pytest.mark.ffmpeg
def test_unrelated_recordings_are_reported_as_unreliable(base, tmp_path):
    s = offset(base, _bursts(tmp_path / "other.wav", 40, seed=2))
    assert s.confidence < LOW and not s.reliable
    assert s.drift is None  # nothing to measure it on


@pytest.mark.ffmpeg
def test_max_offset_keeps_the_answer_in_range_and_flags_a_better_one_outside(base, tmp_path):
    other = _copy(base, tmp_path / "o.wav", skip=3.3456)
    s = offset(base, other, max_offset=2)
    assert abs(s.offset) <= 2 and not s.reliable
    assert offset(base, other, max_offset=4).offset == pytest.approx(3.3456, abs=0.001)


@pytest.mark.ffmpeg
def test_start_and_duration_read_part_of_ref_but_answer_in_ref_seconds(base, tmp_path):
    other = _copy(base, tmp_path / "o.wav", skip=3.3456)
    s = offset(base, other, start=20, duration=25)
    assert s.offset == pytest.approx(3.3456, abs=0.001)
    assert s.overlap == pytest.approx(25, abs=0.01)


@pytest.mark.ffmpeg
def test_sound_that_starts_after_the_picture_counts_from_the_file_start(base, tmp_path):
    # mp4 whose audio track begins 0.5 s after the video: ffmpeg decodes from 0.5
    clip = tmp_path / "clip.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30:d=40", "-itsoffset", "0.5",
            "-i", base, "-t", "40", "-c:v", "libx264", "-c:a", "aac", clip])  # fmt: skip
    s = offset(clip, base)
    assert s.offset == pytest.approx(0.5, abs=0.002)


@pytest.mark.ffmpeg
def test_drift_of_a_fast_clock(base, tmp_path):
    # other's clock 500 ppm fast: it slips 0.5 ms per second, ~28 ms over the overlap
    other = _copy(base, tmp_path / "o.wav", skip=1.5, speed=1.0005, noise=0.02)
    s = offset(base, other)
    assert s.drift == pytest.approx(0.0005 * s.overlap, abs=0.003)
    assert s.offset == pytest.approx(1.5 + 0.0005 * s.overlap / 2, abs=0.002)  # its middle


@pytest.mark.ffmpeg
def test_a_few_minutes_take_a_few_seconds(tmp_path):
    ref = _bursts(tmp_path / "ref.wav", 300, seed=4)
    other = _copy(ref, tmp_path / "o.wav", skip=47.123, gain=0.5, noise=0.03)
    t = time.perf_counter()
    s = offset(ref, other)
    took = time.perf_counter() - t
    assert s.offset == pytest.approx(47.123, abs=0.001) and s.reliable
    assert took < 6, f"{took:.1f} s"
    assert not math.isnan(s.drift)

"""audio.denoise (DeepFilterNet 3): big noise reduction, voice kept, timing kept."""

import array
import subprocess

import pytest

from vlogkit.audio import denoise
from vlogkit.audio.voice import noise_floor_db
from vlogkit.config import tools
from vlogkit.ff import ffmpeg, probe


def test_command():
    cmd = denoise.command("deep-filter", "in.wav", "out", atten_db=20, post_filter=True)
    assert cmd[:4] == ["deep-filter", "-D", "-o", "out"]  # -D: compensate the model delay
    assert cmd[cmd.index("-a") + 1] == "20" and "--pf" in cmd and cmd[-1] == "in.wav"
    assert "-a" not in denoise.command("deep-filter", "in.wav", "out", None, False)


def _speechlike(path, seconds=3.2):
    """Vowel-like harmonic bursts (0.5-1.0, 1.5-2.0, 2.5-2.8 s) in white noise."""
    harm = "+".join(
        f"{w}*sin(2*PI*{150 * k}*t)"
        for k, w in [(1, 1), (2, 0.8), (3, 0.6), (4, 0.5), (5, 0.7), (6, 0.4), (8, 0.3)]
    )
    gate = "(between(t,0.5,1.0)+between(t,1.5,2.0)+between(t,2.5,2.8))"
    ffmpeg(["-y", "-f", "lavfi", "-i", f"aevalsrc='0.06*({harm})*{gate}':s=48000:d={seconds}",
            "-f", "lavfi", "-i", f"anoisesrc=c=white:a=0.02:r=48000:d={seconds}:seed=3",
            "-filter_complex", "[0][1]amix=inputs=2:normalize=0", "-c:a", "pcm_s16le", path])  # fmt: skip
    return path


def _envelope(path, win=240):
    raw = subprocess.run(
        [
            tools().ffmpeg,
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
    ).stdout
    a = array.array("h", raw)
    return [sum(abs(x) for x in a[i : i + win]) / win for i in range(0, len(a) - win, win)]


def _onsets(env, step=0.005):
    thr, out, on = max(env) * 0.5, [], False
    for i, v in enumerate(env):
        if not on and v > thr:
            out.append(round(i * step, 3))
            on = True
        elif on and v < thr * 0.5:
            on = False
    return out


@pytest.mark.ffmpeg
@pytest.mark.skipif(not denoise.available(), reason="DeepFilterNet not installed (extras.install)")
def test_deepfilter_cleans_noise_keeps_voice_and_timing(tmp_path):
    src = _speechlike(tmp_path / "noisy.wav")
    out = denoise.deepfilter(src, tmp_path / "clean.wav")
    assert probe(out).duration == pytest.approx(probe(src).duration, abs=0.001)  # padded back
    assert noise_floor_db(out) < noise_floor_db(src) - 20
    e_in, e_out = _envelope(src), _envelope(out)
    assert max(e_out) > 0.7 * max(e_in)  # the "voice" survives (within ~3 dB)
    assert _onsets(e_out) == _onsets(e_in)  # no delay: syllables start on the same 5 ms step
    capped = denoise.deepfilter(src, tmp_path / "capped.wav", atten_db=12)
    assert noise_floor_db(out) < noise_floor_db(capped) < noise_floor_db(src)

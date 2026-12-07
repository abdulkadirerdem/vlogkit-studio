"""audio.voice: the cleanup chain lowers the noise floor and keeps the voice level."""

import re

import pytest

from vlogkit.audio.voice import (
    PRESETS,
    Voice,
    clean_voice,
    noise_floor_db,
    voice_chain,
    voice_for,
)
from vlogkit.ff import ffmpeg


def test_chain_order_and_switches():
    chain = voice_chain("light")
    names = [part.split("=")[0] for part in chain.split(",")]
    assert names == ["highpass", "afftdn", "equalizer", "equalizer", "deesser", "acompressor"]
    assert "tn=1" not in chain  # afftdn's own noise tracking barely works: the floor is set
    assert "arnndn" not in voice_chain("phone")  # RNNoise only with a model file
    rn = voice_chain("light", rnnoise="/m/a:b.rnnn")
    assert "arnndn=m='/m/a\\:b.rnnn'" in rn and rn.index("arnndn") < rn.index("afftdn")
    wind = voice_chain("outdoor-wind")
    assert wind.count("highpass=f=140") == 2 and wind.endswith("lowpass=f=11000")
    assert "nf=-20" in voice_chain("light", noise_floor=-5)  # clamped to afftdn's range
    off = Voice(highpass=None, denoise=None, mud=None, presence=None, deess=None, compress=None)
    assert off.filter() == "anull"
    assert set(PRESETS) == {"light", "phone", "outdoor-wind"}


def _rms_db(path, start: float, end: float) -> float:
    r = ffmpeg(
        [
            "-i",
            path,
            "-af",
            f"atrim={start}:{end},astats=measure_perchannel=none",
            "-f",
            "null",
            "-",
        ],
        loglevel="info",
        capture=True,
    )
    return float(re.findall(r"RMS level dB: (-?[\d.]+|-inf)", r.stderr)[-1])


def _noisy(tmp_path, hiss: float):
    """1 s of hiss (room tone), then a 1 kHz 'voice' (-15 dBFS RMS) over it for 2 s.

    1 kHz sits between the chain's EQ bands (mud cut 250-450 Hz, presence 2.8-3.5 kHz), so the
    level check measures denoise + compressor, not an intended EQ move.
    """
    p = tmp_path / f"noisy{hiss}.wav"
    ffmpeg(
        [
            "-y",
            "-f", "lavfi", "-i", f"anoisesrc=color=white:a={hiss}:d=3:r=48000:seed=3",
            # `sine` has amplitude 1/8: volume=2 -> 0.25 peak
            "-f", "lavfi", "-i", "sine=f=1000:d=2:r=48000,volume=2,adelay=1000",
            "-filter_complex",
            "[0:a][1:a]amix=inputs=2:normalize=0:duration=first,aformat=channel_layouts=mono",
            p,
        ]
    )  # fmt: skip
    return p


pytestmark_ff = pytest.mark.ffmpeg


@pytestmark_ff
def test_noise_floor_is_measured_from_the_quiet_parts(tmp_path):
    src = _noisy(tmp_path, 0.02)
    # the hiss alone is -38.7 dBFS RMS; the tone on top must not pull the estimate up
    assert noise_floor_db(src) == pytest.approx(-38.7, abs=1.5)


@pytestmark_ff
@pytest.mark.parametrize(
    ("preset", "hiss"),
    [("light", 0.005), ("phone", 0.005), ("light", 0.02), ("outdoor-wind", 0.02)],
)
def test_noise_floor_down_voice_kept(tmp_path, preset, hiss):
    src = _noisy(tmp_path, hiss)
    out = clean_voice(src, tmp_path / f"{preset}.wav", voice_for(src, preset))
    noise_before, noise_after = _rms_db(src, 0.5, 0.95), _rms_db(out, 0.5, 0.95)
    tone_before, tone_after = _rms_db(src, 1.5, 2.8), _rms_db(out, 1.5, 2.8)
    assert noise_after < noise_before - 6
    assert abs(tone_after - tone_before) < 3


@pytestmark_ff
def test_outdoor_preset_removes_rumble(tmp_path):
    """Wind/handling rumble sits below ~100 Hz: the steep low cut takes it out."""
    src = tmp_path / "rumble.wav"
    ffmpeg(
        [
            "-y", "-f", "lavfi",
            "-i", "anoisesrc=color=white:a=0.5:d=2:r=48000:seed=5,lowpass=f=70:p=2,lowpass=f=70:p=2",
            src,
        ]
    )  # fmt: skip
    out = clean_voice(src, tmp_path / "wind.wav", "outdoor-wind")
    assert _rms_db(out, 0.5, 1.9) < _rms_db(src, 0.5, 1.9) - 12

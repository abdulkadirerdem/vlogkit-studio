"""extras (optional external tools) + audio.separate (Demucs)."""

import re
import stat

import pytest

from vlogkit import extras
from vlogkit.audio import separate
from vlogkit.ff import ffmpeg, probe


def test_find_prefers_env_then_local_bin(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        extras.find("upscayl")
    monkeypatch.setenv("VLOGKIT_DEEPFILTER", "/opt/x/deep-filter")
    assert extras.find("deepfilter") == "/opt/x/deep-filter"
    monkeypatch.delenv("VLOGKIT_DEEPFILTER")
    monkeypatch.setattr(extras, "BIN_DIR", tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert extras.find("deepfilter") is None
    exe = tmp_path / "deep-filter"
    exe.write_text("#!/bin/sh\necho deep_filter 0.5.6\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    assert extras.find("deepfilter") == str(exe)
    assert extras.install("deepfilter") == str(exe)  # already there: no download
    assert set(extras.status()) == {"deepfilter", "demucs", "vlm"}


def test_install_recipes():
    assert extras.DEEPFILTER_URL.endswith(
        f"v{extras.DEEPFILTER_VERSION}/deep-filter-{extras.DEEPFILTER_VERSION}-aarch64-apple-darwin"
    )
    cmd = extras.DEMUCS_INSTALL
    assert cmd[:3] == ["tool", "install", "demucs"] and "numpy" in cmd  # 4.1.0 forgets numpy
    assert "torchaudio<2.9" in cmd  # 2.9 moved audio loading to torchcodec


def test_separate_command(tmp_path):
    cmd = separate.command("demucs", tmp_path / "in.wav", tmp_path / "out")
    assert cmd[:5] == ["demucs", "-n", "htdemucs", "-d", "mps"]
    assert cmd[cmd.index("--two-stems") + 1] == "vocals" and cmd[-1].endswith("in.wav")
    assert "--two-stems" not in separate.command(
        "demucs", tmp_path / "a.wav", tmp_path, None, "cpu"
    )


def _rms_db(path) -> float:
    r = ffmpeg(["-i", path, "-af", "astats=measure_perchannel=none", "-f", "null", "-"],
               loglevel="info", capture=True)  # fmt: skip
    return float(re.findall(r"RMS level dB: (-?[\d.]+|-inf)", r.stderr)[-1])


@pytest.mark.ffmpeg
@pytest.mark.skipif(not separate.available(), reason="demucs not installed (extras.install)")
def test_separate_stems_add_back_to_the_mix(tmp_path):
    # a vowel-like voice over noise-burst "drums" at 120 BPM, 3 s
    harm = "+".join(f"{w}*sin(2*PI*{150 * k}*t)" for k, w in [(1, 1), (2, 0.7), (3, 0.5), (5, 0.4)])
    voice = f"0.08*({harm})*(between(t,0.4,1.2)+between(t,1.7,2.6))"
    mix = tmp_path / "mix.wav"
    ffmpeg(["-y", "-f", "lavfi", "-i", f"aevalsrc='{voice}':s=44100:d=3",
            "-f", "lavfi", "-i", "anoisesrc=c=pink:a=0.3:r=44100:d=3:seed=2",
            "-filter_complex", "[1]volume='0.5*exp(-30*mod(t,0.5))':eval=frame[d];[0][d]amix=inputs=2:normalize=0",
            "-ac", "2", mix])  # fmt: skip
    stems = separate.separate(mix, tmp_path / "out")
    assert set(stems) == {"vocals", "no_vocals"}
    for p in stems.values():
        info = probe(p)
        assert abs(info.duration - 3.0) < 0.01 and info.sample_rate == 48000
    # two-stems mode: vocals + no_vocals == the input (what one stem loses, the other has)
    resid = tmp_path / "resid.wav"
    ffmpeg(["-y", "-i", mix, "-i", stems["vocals"], "-i", stems["no_vocals"], "-filter_complex",
            "[0]aresample=48000[m];[1]volume=-1[v];[2]volume=-1[n];[m][v][n]amix=inputs=3:normalize=0",
            resid])  # fmt: skip
    assert _rms_db(resid) < _rms_db(mix) - 20

"""aubio crashes on some tracks (a silent screen recording): that must not take `analyze` down."""

from types import SimpleNamespace

import pytest

from vlogkit.analysis import beats as beats_mod
from vlogkit.analysis import report as report_mod
from vlogkit.analysis.beats import BeatsUnavailable
from vlogkit.ff import ffmpeg


def test_aubio_crash_becomes_beats_unavailable(monkeypatch, tmp_path):
    song = tmp_path / "quiet.m4a"
    song.write_bytes(b"")
    monkeypatch.setattr(beats_mod, "tools", lambda: SimpleNamespace(aubio="/usr/bin/aubio"))
    monkeypatch.setattr(
        beats_mod.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=-11, stdout="", stderr=""),
    )
    with pytest.raises(BeatsUnavailable) as e:
        beats_mod.beats(song)
    assert "sinyal 11" in str(e.value) and "quiet.m4a" in str(e.value)


@pytest.mark.ffmpeg
def test_analyze_survives_unreadable_beats(monkeypatch, tmp_path):
    clip = tmp_path / "silent.mp4"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=s=160x120:r=10:d=3",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=3",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            clip,
        ]
    )
    monkeypatch.setattr(
        report_mod,
        "tools",
        lambda: SimpleNamespace(aubio="/usr/bin/aubio", whisper_cli=None, whisper_model=tmp_path),
    )

    def boom(_path):
        raise BeatsUnavailable("aubio beat 'silent.mp4' dosyasını okuyamadı (sinyal 11)")

    monkeypatch.setattr(beats_mod, "beats", boom)

    md = report_mod.analyze(clip, tmp_path / "out", speech=False)
    text = md.read_text()
    assert "Vuruşlar:** okunamadı" in text
    assert "Loş bölgeler" in text  # raporun geri kalanı yine yazıldı

"""Seeing and self-checking: frame grid, strips, cut checks, transcript cache, vocab, SRT input,
project notes and the critic agent."""

from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from vlogkit.analysis import cutcheck, strip, transcribe
from vlogkit.analysis.cutcheck import FrameStat
from vlogkit.analysis.sheets import draw_grid, frame_image, frames_sheet
from vlogkit.analysis.transcribe import Segment
from vlogkit.config import PROJECTS_DIR, REPO_ROOT
from vlogkit.export.subtitles import Cue, parse_srt, to_srt
from vlogkit.ff import ffmpeg, probe
from vlogkit.timecode import FPS_NTSC, frame_at


# --------------------------------------------------------------------------- vocab + cache
def test_vocab_file_comments_duplicates_and_prompt_limit(tmp_path):
    f = tmp_path / "vocab.txt"
    f.write_text("# yerler\nKaçkar\n\nRize  # il\nKaçkar\nSoğanlı\n", encoding="utf-8")
    terms = transcribe.load_vocab(f)
    assert terms == ["Kaçkar", "Rize", "Soğanlı"]
    assert transcribe.vocab_prompt(terms) == "Kaçkar, Rize, Soğanlı."
    assert transcribe.vocab_prompt(terms, limit=14) == "Kaçkar, Rize."
    assert transcribe.vocab_prompt([]) is None
    assert transcribe.load_vocab(tmp_path / "yok.txt") == []


def test_hallucinated_word_runs_are_dropped():
    ws = [
        Segment(0, 1, "Merhaba"),
        Segment(1, 2, "Altyazı"),
        Segment(2, 3, "M.K."),
        Segment(3, 4, "altyazı"),
    ]
    assert [w.text for w in transcribe.drop_hallucinated_words(ws)] == ["Merhaba", "altyazı"]


def test_prompt_echo_is_dropped_but_real_speech_with_the_names_stays():
    prompt = "Kaçkar, Rize, Soğanlı."
    words = [Segment(0, 1, "Kaçkar,"), Segment(1, 2, "Rize,"), Segment(2, 3, "Soğanlı.")]
    real = [Segment(3, 4, "Kaçkar'a"), Segment(4, 5, "gidiyoruz")]
    assert transcribe.drop_prompt_echo([*words, *real], prompt) == real
    line = [Segment(0, 2, "Kaçkar, Rize, Soğanlı."), Segment(2, 4, "Rize çok güzel")]
    assert transcribe.drop_prompt_echo(line, prompt) == line[1:]
    assert transcribe.drop_prompt_echo(real, None) == real


def test_transcripts_are_cached_by_file_and_settings(tmp_path, monkeypatch):
    media = tmp_path / "a.wav"
    media.write_bytes(b"x" * 10)
    monkeypatch.setattr(transcribe, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(transcribe, "VOCAB_FILE", tmp_path / "none.txt")
    calls = []

    def fake(path, lang, words, *rest):
        calls.append((lang, words))
        return [Segment(0.0, 1.0, "merhaba")]

    monkeypatch.setattr(transcribe, "_run_whisper", fake)
    first = transcribe.transcribe(media)
    assert transcribe.transcribe(media) == first and len(calls) == 1  # from the cache
    transcribe.transcribe(media, words=True)  # other settings: whisper again
    assert len(calls) == 2
    media.write_bytes(b"y" * 12)  # the file changed: whisper again
    transcribe.transcribe(media)
    assert len(calls) == 3
    transcribe.transcribe(media, cache=False)
    assert len(calls) == 4


# --------------------------------------------------------------------------- grid, frame, strip
def test_grid_marks_the_centre_lines():
    im = draw_grid(Image.new("RGB", (400, 200), (0, 0, 0)))
    assert im.size == (400, 200) and im.mode == "RGB"
    assert im.getpixel((200, 150)) != (0, 0, 0)  # vertical centre line
    assert im.getpixel((300, 100)) != (0, 0, 0)  # horizontal centre line
    assert im.getpixel((15, 150)) == (0, 0, 0)  # empty cell stays untouched


def test_words_are_spread_over_rows_and_clipped_to_the_span():
    ws = [Segment(0.0, 0.3, "bir"), Segment(0.05, 0.3, "iki"), Segment(0.1, 0.3, "üç")]
    ws += [Segment(0.12, 0.2, "dört"), Segment(9.0, 9.5, "dışarıda")]
    placed = strip.place_words(ws, 0.0, 2.0, 400, lambda s: 30, rows=3)
    assert [r for _, r, _ in placed] == [0, 1, 2]  # 'dört' fits nowhere, 'dışarıda' is outside
    assert [t for *_, t in placed] == ["bir", "iki", "üç"]


def _numbered_clip(path, seconds=4, rate="30000/1001", audio=False):
    """Every frame's brightness = 2 x its frame number (until it saturates)."""
    args = [
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"nullsrc=s=64x36:r={rate}:d={seconds},geq=lum='min(250,N*2)':cb=128:cr=128",
    ]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=f=300:r=48000:d={seconds}", "-c:a", "aac"]
    ffmpeg([*args, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-qp", "0", path])
    return path


@pytest.mark.ffmpeg
def test_frames_sheet_picks_the_exact_frames_after_seeking(tmp_path):
    clip = _numbered_clip(tmp_path / "n.mp4")
    times = [1.0, 3.5]
    sheet = frames_sheet(clip, times, tmp_path / "s.png", size=(64, 36))
    im = Image.open(sheet).convert("L")
    assert im.size == (128, 36)
    for x, t in ((32, times[0]), (96, times[1])):
        y = 2 * frame_at(t, FPS_NTSC)  # the clip's luma (video range) of that exact frame
        assert abs(im.getpixel((x, 18)) - (y - 16) * 255 / 219) <= 2


@pytest.mark.ffmpeg
def test_frame_image_and_strip(tmp_path):
    clip = _numbered_clip(tmp_path / "n.mp4", audio=True)
    png = frame_image(clip, 2.0, tmp_path / "f.png", width=320)
    assert Image.open(png).width == 320
    words = [Segment(0.5, 0.9, "merhaba"), Segment(1.2, 1.6, "dünya")]
    out = strip.strip(clip, tmp_path / "strip.png", 0.0, 3.0, words=words, marks=[1.0])
    assert Image.open(out).width == strip.WIDTH
    with pytest.raises(ValueError):
        strip.strip(clip, tmp_path / "x.png", 2.0, 1.0)


@pytest.mark.ffmpeg
def test_quiet_spans_are_in_source_seconds(tmp_path):
    clip = tmp_path / "q.wav"
    ffmpeg(
        [
            "-y", "-f", "lavfi", "-i", "sine=f=300:r=48000:d=1",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1",
            "-f", "lavfi", "-i", "sine=f=300:r=48000:d=1",
            "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1", clip,
        ]
    )  # fmt: skip
    spans = strip.quiet_spans(clip, 0.5, 2.0)
    assert len(spans) == 1
    a, b = spans[0]
    assert a == pytest.approx(1.0, abs=0.05) and b == pytest.approx(2.0, abs=0.05)


# --------------------------------------------------------------------------- cut checks
def test_stats_log_is_parsed_per_frame():
    log = "\n".join(
        [
            "[Parsed_metadata_3 @ 0x1] frame:0    pts:0       pts_time:0",
            "[Parsed_metadata_3 @ 0x1] lavfi.signalstats.YAVG=16.2",
            "[Parsed_metadata_4 @ 0x2] frame:0    pts:0       pts_time:0",
            "[Parsed_metadata_4 @ 0x2] lavfi.scd.score=0.000",
            "[Parsed_metadata_3 @ 0x1] frame:1    pts:1001    pts_time:0.0333667",
            "[Parsed_metadata_3 @ 0x1] lavfi.signalstats.YAVG=120.5",
            "[Parsed_metadata_4 @ 0x2] frame:1    pts:1001    pts_time:0.0333667",
            "[Parsed_metadata_4 @ 0x2] lavfi.scd.score=55.1",
        ]
    )
    stats = cutcheck.parse_stats(log)
    assert stats == [FrameStat(0.0, 16.2, 0.0), FrameStat(0.0333667, 120.5, 55.1)]


def _stats(spec, fps=30.0):
    """[(frames, luma, score)] -> frame list."""
    out, n = [], 0
    for frames, luma, score in spec:
        for _ in range(frames):
            out.append(FrameStat(n / fps, luma, score))
            n += 1
    return out


def test_cut_findings_from_frame_stats():
    stats = _stats([(30, 100, 1.0), (2, 17, 1.0), (40, 100, 0.0), (30, 100, 1.0)])
    black = cutcheck.black_spans(stats, len(stats) / 30, 30.0)
    assert (
        len(black) == 1
        and black[0][0] == pytest.approx(1.0)
        and black[0][1] == pytest.approx(32 / 30)
    )
    frozen = cutcheck.frozen_spans(stats, 30.0)
    assert len(frozen) == 1 and frozen[0][1] - frozen[0][0] == pytest.approx(40 / 30)
    # a fade to black at the very start is not a finding
    assert cutcheck.black_spans(_stats([(10, 16, 0), (30, 100, 1)]), 40 / 30, 30.0) == []
    assert cutcheck.short_shots([1.0, 1.1, 3.0]) == [(1.0, 1.1)]
    cut = _stats([(10, 100, 0.5), (1, 100, 60.0), (10, 100, 0.5)])
    assert cutcheck.spikes(cut) == [pytest.approx(10 / 30)]
    pan = _stats([(10, 100, 0.5), (20, 100, 25.0), (10, 100, 0.5)])  # whip pan: not cuts
    assert cutcheck.spikes(pan) == []
    flash = _stats([(10, 100, 0.5), (2, 100, 70.0), (10, 100, 0.5)])  # 1-frame flash: 2 cuts
    assert len(cutcheck.spikes(flash)) == 2


def test_level_jump_needs_sound_on_both_sides():
    loud = [(t / 10, -20.0 if t < 50 else -32.0) for t in range(100)]
    assert cutcheck.level_jumps([5.0], loud) == [(5.0, -12.0)]
    quiet = [(t / 10, -20.0 if t < 50 else -60.0) for t in range(100)]
    assert cutcheck.level_jumps([5.0], quiet) == []  # silence after the cut: not a jump


def test_sheet_times_stay_inside_the_neighbouring_shots():
    from fractions import Fraction

    t = cutcheck.sheet_times(2.0, 10.0, Fraction(30), prev=1.6, nxt=2.4)
    assert t[0] == pytest.approx(1.6) and t[3] == pytest.approx(2.4 - 1 / 30)
    t = cutcheck.sheet_times(0.5, 10.0, Fraction(30))
    assert t[0] == 0.0 and t[1] == pytest.approx(0.5 - 1 / 30)


@pytest.mark.ffmpeg
def test_cut_check_on_a_render_with_a_sliver_and_black_frames(tmp_path):
    clip = tmp_path / "c.mp4"
    shots = [("red", 1.0), ("white", 2 / 30), ("blue", 1.0), ("black", 2 / 30), ("yellow", 1.5)]
    args = ["-y"]
    for c, d in shots:
        args += ["-f", "lavfi", "-i", f"color=c={c}:s=96x54:r=30:d={d}"]
    graph = "".join(f"[{i}:v]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0[v]"
    ffmpeg([*args, "-filter_complex", graph, "-map", "[v]", "-pix_fmt", "yuv420p", clip])
    rep = cutcheck.check(clip, tmp_path / "k")
    text = " ".join(t for _, t in rep.findings)
    assert "2 karelik plan" in text  # the green sliver
    assert text.count("2 siyah kare") == 1 and "2.07 sn: 2 karelik" not in text  # said once
    assert "donuk" in text  # 1.5 s of one colour
    assert rep.sheets and rep.sheets[0].exists()
    assert probe(rep.sheets[0]).width > 0


# --------------------------------------------------------------------------- SRT input
def test_corrected_srt_is_read_back():
    raw = (
        "﻿1\r\n00:00:01,500 --> 00:00:03.2\r\nMerhaba\r\nKaçkar\r\n\r\n\r\n"
        "00:00:04,000 --> 00:00:05,000\r\nİkinci satır\r\n"
    )
    cues = parse_srt(raw)
    assert cues == [Cue(1.5, 3.2, "Merhaba\nKaçkar"), Cue(4.0, 5.0, "İkinci satır")]
    assert parse_srt(to_srt(cues)) == cues
    assert parse_srt("") == []


# --------------------------------------------------------------------------- notes + critic
def test_new_project_gets_a_notes_file(tmp_path, monkeypatch):
    import shutil

    from vlogkit import cli

    projects = tmp_path / "projects"
    shutil.copytree(PROJECTS_DIR / "_template", projects / "_template")
    monkeypatch.setattr(cli, "PROJECTS_DIR", projects)
    r = CliRunner().invoke(cli.app, ["new", "deneme"])
    assert r.exit_code == 0, r.output
    notes = (projects / "deneme" / "NOTES.md").read_text()
    for heading in ("## Amaç", "## Kararlar", "## Açık işler"):
        assert heading in notes


def test_critic_agent_points_at_the_shared_checklist():
    agent = (REPO_ROOT / ".claude" / "agents" / "vlogkit-critic.md").read_text()
    assert agent.startswith("---\nname: vlogkit-critic\n")
    assert "docs/critic.md" in agent and "tools: Read, Glob, Grep, Bash" in agent
    checklist = Path(REPO_ROOT / "docs" / "critic.md").read_text()
    for part in ("## Kontrol listesi", "## Çıktı", "kritik", "önemli", "küçük"):
        assert part in checklist


@pytest.mark.ffmpeg
def test_frame_and_strip_refuse_times_past_the_end(tmp_path):
    clip = _numbered_clip(tmp_path / "n.mp4", seconds=2)
    with pytest.raises(ValueError, match="dışında"):
        frame_image(clip, 5.0, tmp_path / "f.png")
    with pytest.raises(ValueError, match="aşıyor"):
        strip.strip(clip, tmp_path / "s.png", 9.0, 12.0)
    assert frame_image(clip, 1.99, tmp_path / "last.png").exists()  # the last frame, clamped

"""Beat-synced Reels: music structure, cut rhythm, moment picking, OCR flags, full render."""

from itertools import pairwise
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from vlogkit.analysis import music, ocr
from vlogkit.analysis.music import Bar, Music
from vlogkit.config import FONTS_DIR
from vlogkit.ff import ffmpeg, probe
from vlogkit.video import beatcut


def _music(bpm=120.0, bars=16, drop_bar=8, quiet=range(0, 8)) -> Music:
    beat = 60 / bpm
    beats = [i * beat for i in range(bars * 4)]
    out = []
    for i in range(bars):
        loud = i not in quiet
        out.append(
            Bar(i * 4 * beat, (i + 1) * 4 * beat, -10 if loud else -22, -12 if loud else -40)
        )
    out = music.levels(out)
    return Music(Path("song.wav"), bars * 4 * beat, bpm, beats, beats[::4], out, music.drops(out))


# --------------------------------------------------------------------------- music (pure)
def test_regularize_fills_missed_beats_and_drops_double_hits():
    got = music.regularize([0.0, 0.5, 1.5, 1.52, 2.0], 0.5)
    assert got == pytest.approx([0.0, 0.5, 1.0, 1.5, 2.0])


def test_levels_and_drop():
    m = _music()
    assert [b.level for b in m.bars[:8]] == ["low"] * 8 and m.bars[8].level == "high"
    assert m.drops == [pytest.approx(16.0)]  # bar 8 at 120 BPM
    assert music.energy_map(m) == "." * 8 + "D" + "#" * 7


def test_downbeat_phase_follows_the_bass():
    beats = [i * 0.5 for i in range(16)]
    bass = [music.SILENT] * 90
    for b in beats[1::4]:  # the kick is on beat 2 of our grid -> phase 1
        bass[round((b + 0.05) / 0.1) - 1] = -10.0
    assert music.downbeat_phase(beats, bass) == 1


# --------------------------------------------------------------------------- rhythm / plan
def test_rhythm_follows_energy_and_tempo():
    m = _music(bpm=120)  # beat 0.5 s: high -> every 2 beats (1 s), low -> every 2 bars (4 s)
    cuts = beatcut.rhythm(m, 0.0, 32.0)
    low = [c for c in cuts if c < 14]
    assert low == [0.0, 4.0, 8.0, 12.0]
    assert [c for c in cuts if 14 <= c < 16] == [14.0, 14.5, 15.0, 15.5]  # build-up bar: every beat
    assert 16.0 in cuts  # the drop
    loud = [c for c in cuts if 16 <= c < 22]
    assert loud == [16.0, 17.0, 18.0, 19.0, 20.0, 21.0]
    fast = beatcut.rhythm(_music(bpm=150), 0.0, 10)  # 0.4 s beat: loud shots stay >= 0.55 s
    assert min(b - a for a, b in pairwise(fast)) > 0.18


def test_auto_start_puts_the_drop_near_the_top():
    m = _music()
    start, length = beatcut.auto_start(m, lead=2.5, length=10)
    assert 16.0 - start == pytest.approx(4.0)  # the downbeat before drop - 2.5 s
    assert length == pytest.approx(10.0)  # ends on the first bar line after 10 s


def _source(name, n=300, motion=2.0, text_at=()):
    text = [False] * (n // 5)
    for t in text_at:
        text[int(t * 2)] = True
    return beatcut.Source(name, n / 10, [motion] * n, [], [0.8] * (n // 5), text)


def test_plan_avoids_captions_repeats_and_same_clip_twice():
    m = _music()
    a = _source("a.mp4", motion=6.0, text_at=[t / 2 for t in range(0, 60)])  # captions everywhere
    b = _source("b.mp4", motion=6.0)
    c = _source("c.mp4", motion=1.5)
    d = _source("d.mp4", motion=3.0)  # with 3 clean clips there is always a non-neighbour
    p = beatcut.plan(m, [a, b, c, d], 12.0, 12.0)
    assert p.drops == [pytest.approx(4.0)]
    drop = next(s for s in p.shots if s.accent == "drop")
    assert drop.src != "a.mp4"  # never the captioned clip when another fits
    assert all(s1.src != s2.src for s1, s2 in pairwise(p.shots))
    spans = {}
    for s in p.shots:
        for u0, u1 in spans.get(s.src, []):
            assert s.src_in >= u1 or s.src_in + s.dur <= u0  # a moment is used once
        spans.setdefault(s.src, []).append((s.src_in, s.src_in + s.dur))
    assert "a.mp4" not in {s.src for s in p.shots}


def test_plan_round_trips_as_json(tmp_path):
    p = beatcut.Plan("song.mp3", 10.0, 5.0, [beatcut.Shot(0, 1, "a.mp4", 2.0, "drop")], [0.0])
    assert beatcut.Plan.load(p.save(tmp_path / "plan.json")) == p
    note = beatcut.upload_note(p, "Reel")
    assert "0:10.00" in note and "Reel_muziksiz.mp4" in note


def test_upload_note_covers_the_three_apps_and_long_shorts():
    p = beatcut.Plan("song.mp3", 10.0, 20.0, [], [2.5])
    note = beatcut.upload_note(p, "Reel")
    assert all(app in note for app in ("TikTok", "Instagram Reels", "YouTube Shorts"))
    assert (
        "2.50 sn'de" in note and "sn'den uzun" not in note and "Reel.mp4 dosyasını doğrudan" in note
    )
    long = beatcut.Plan("Song", 10.0, 75.0, [], [], {"bpm": 120.0, "energy": "D"})
    note = beatcut.upload_note(long, "Reel")
    assert "60 sn'den uzun" in note and "rehber ritim" in note
    assert beatcut.instagram_note is beatcut.upload_note  # older projects keep building


# --------------------------------------------------------------------------- OCR
def T(text, x, y, h=0.04):
    return ocr.Text(text, 1.0, (x, y, 0.3, h))


def test_overlay_flags_static_text_and_big_text():
    frames = [
        [T("KM 25", 0.3, 0.8, 0.02)],
        [T("KM 25", 0.3, 0.8, 0.02)],  # same spot: overlay
        [],
        [T("TURKCELL", 0.1, 0.3, 0.02)],
        [T("TURKCELL", 0.5, 0.4, 0.02)],  # banner moving with the camera: scenery
        [],
        [],
        [T("BAŞLIYORUZ!", 0.2, 0.7, 0.05)],  # big: overlay on its own
    ]
    flags = ocr.overlay_flags(frames)
    assert flags[:3] == [True, True, True]  # the hit is widened by one sample
    assert flags[3:6] == [False, False, False]  # scenery text is fine
    assert flags[6:8] == [True, True]


@pytest.mark.skipif(not ocr.available(), reason="Vision OCR needs macOS + swiftc")
def test_vision_reads_burned_in_text(tmp_path):
    from PIL import ImageFont

    im = Image.new("RGB", (540, 960), (40, 90, 60))
    font = ImageFont.truetype(str(FONTS_DIR / "Montserrat-ExtraBold.ttf"), 64)
    ImageDraw.Draw(im).text((90, 700), "KM 25 - 5:55", font=font, fill="white")
    im.save(tmp_path / "f.png")
    texts = ocr.read([tmp_path / "f.png"])[str(tmp_path / "f.png")]
    assert any("25" in t.text for t in texts) and ocr.is_caption(texts)


# --------------------------------------------------------------------------- render
@pytest.mark.ffmpeg
def test_render_makes_both_deliveries(tmp_path, monkeypatch):
    from vlogkit.export import timeline

    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    clips = []
    for i, src in enumerate(["testsrc2", "smptebars"]):
        p = tmp_path / f"c{i}.mp4"
        ffmpeg(
            [
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"{src}=s=540x960:r=30000/1001:d=8",
                "-pix_fmt",
                "yuv420p",
                p,
            ]
        )
        clips.append(p)
    song = tmp_path / "song.wav"
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=110:r=48000:d=40", song])
    m = _music()
    m = Music(song, m.duration, m.bpm, m.beats, m.downbeats, m.bars, m.drops)
    sources = [beatcut.Source(str(c), 8.0, [3.0] * 80, [], [0.8] * 16, [False] * 16) for c in clips]
    p = beatcut.plan(m, sources, 13.0, 6.0)
    p.hook = "Göle [5 saat] kaldı"
    made = beatcut.render(p, tmp_path / "work", tmp_path / "Reel.mp4")
    info = probe(made["video"], count_frames=True)
    assert (info.width, info.height) == (1080, 1920)
    assert info.frames == round(6.0 * 30000 / 1001)
    assert not probe(made["silent"]).has_audio and info.has_audio
    assert "0:13.00" in made["note"].read_text()
    assert (tmp_path / "work" / "overlay.mov").exists()  # the hook headline is drawn
    assert beatcut.Plan.load(made["plan"]).hook == "Göle [5 saat] kaldı"
    tl = timeline.load(made["video"])
    assert tl and not tl["stale"] and len(timeline.track(tl, "shots")["items"]) == len(p.shots)


# --------------------------------------------------------------------------- tempo map (no audio)
def test_grid_builds_the_structure_from_a_tempo_map():
    m = music.grid(120, "..|--|D#", first_downbeat=0.25)
    assert m.beat_len == pytest.approx(0.5) and len(m.bars) == 6
    assert [b.level for b in m.bars] == ["low", "low", "mid", "mid", "high", "high"]
    assert m.drops == [pytest.approx(0.25 + 4 * 2.0)]
    assert m.beats[:3] == pytest.approx([0.25, 0.75, 1.25])
    assert music.energy_map(m) == "..--D#"
    assert m.duration == pytest.approx(12.25)
    cuts = beatcut.rhythm(m, 0.25, 12.0)
    assert m.drops[0] in cuts and all(any(abs(c - b) < 1e-9 for b in m.beats) for c in cuts)
    with pytest.raises(ValueError):
        music.grid(120, "..x")


def test_anchored_puts_the_drop_on_a_bar_line():
    energy, first = music.anchored(120, 22.7)  # 2 s bars: 11 of them fit before the drop
    assert first == pytest.approx(0.7) and energy.startswith("-" * 11 + "D" + "#" * 7 + "-")
    m = music.grid(120, energy, first)
    assert m.drops == [pytest.approx(22.7)] and m.duration - 22.7 >= 30
    start, length = beatcut.auto_start(m, lead=2.5, length=20.0)
    assert start == pytest.approx(18.7) and length == pytest.approx(20.0)
    assert all(any(abs(c - b) < 1e-9 for b in m.beats) for c in beatcut.rhythm(m, start, length))
    # a given map: its first D lands on the drop
    energy, first = music.anchored(120, 22.7, "..--|D###")
    assert energy == "..--|D###" and first == pytest.approx(14.7)
    assert music.grid(120, energy, first).drops == [pytest.approx(22.7)]
    # a drop in the first bar starts the map
    energy, first = music.anchored(120, 1.5)
    assert first == pytest.approx(1.5) and energy.startswith("D")
    with pytest.raises(ValueError, match="12 ölçü"):  # 24 s of bars before a drop at 22.7 s
        music.anchored(120, 22.7, "-" * 12 + "D")
    with pytest.raises(ValueError, match="drop"):
        music.anchored(120, 22.7, "----")
    with pytest.raises(ValueError, match="drop 0"):
        music.anchored(120, -1.0)


def test_reel_cli_checks_the_tempo_options():
    from typer.testing import CliRunner

    from vlogkit.cli import app

    def run(*args):
        return CliRunner().invoke(app, ["reel", "Song - Artist", "a.mp4", *args])

    assert "--drop yalnız --bpm ile" in run("--drop", "5").output
    assert "birlikte olmaz" in run("--bpm", "120", "--drop", "5", "--first-beat", "0").output
    assert "--drop ya da --map" in run("--bpm", "120").output
    assert "ölçü" in run("--bpm", "120", "--drop", "5", "--map", "----D#").output


@pytest.mark.ffmpeg
def test_reel_cli_plans_a_trending_song_from_its_drop(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from vlogkit import cli

    clip = tmp_path / "a.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=20", "-pix_fmt", "yuv420p", clip])
    monkeypatch.setattr(cli, "BUILD_DIR", tmp_path / "build")
    args = ["reel", "Song - Artist", str(clip), "--bpm", "120", "--drop", "9.5", "--length", "8"]
    r = CliRunner().invoke(cli.app, [*args, "--name", "T", "--no-ocr", "--dry-run"])
    assert r.exit_code == 0, r.output
    plan = json.loads((tmp_path / "build" / "reels" / "T" / "plan.json").read_text())
    assert plan["grid"]["first_downbeat"] == pytest.approx(1.5) and plan[
        "song_start"
    ] == pytest.approx(5.5)
    assert plan["drops"] == [pytest.approx(4.0)]  # the drop 4 s into the reel, on a bar line


def test_guide_track_is_exactly_as_long_as_asked(tmp_path):
    import wave

    from vlogkit.audio.synth import guide_track

    m = music.grid(128, "--D#")
    guide_track(m, tmp_path / "g.wav", 1.0, 5.0)
    with wave.open(str(tmp_path / "g.wav")) as w:
        assert w.getnframes() == 5 * 48000 and w.getframerate() == 48000


def test_shot_framing_rotation_and_speed_in_the_chain():
    s = beatcut.Shot(0, 1, "a.mp4", 2.0, x=0.3, rotate=90)
    chain = beatcut.shot_chain(s, 30)
    assert chain.index("transpose=clock") < chain.index("scale=")
    assert "clip(0.3000*iw-540,0,iw-1080)" in chain and chain.endswith(
        "trim=end_frame=30,setpts=PTS-STARTPTS"
    )
    fast = beatcut.Shot(0, 1, "a.mp4", 2.0, speed=2.0)
    assert fast.src_dur == pytest.approx(2.0) and "setpts='floor(" in beatcut.shot_chain(fast, 30)
    assert "setpts='floor(" not in chain  # 1x: no retiming
    still = beatcut.shot_chain(beatcut.Shot(0, 1, "a.mp4", 2.0, speed=0, vf="eq=gamma=1.3"), 30)
    assert "loop=loop=30:size=1" in still and still.index("eq=gamma=1.3") < still.index("loop=")


def test_plan_with_tempo_map_round_trips_and_names_the_song(tmp_path):
    grid = {"bpm": 128.0, "energy": "--D#", "first_downbeat": 0.0, "path": "Song - Artist"}
    shots = [beatcut.Shot(0, 1, "a.mp4", 2.0, "drop", x=0.2, rotate=-90, speed=1.5)]
    p = beatcut.Plan("Song - Artist", 3.75, 5.0, shots, [0.0], grid)
    assert beatcut.Plan.load(p.save(tmp_path / "plan.json")) == p
    assert '"Song - Artist" şarkısını' in beatcut.upload_note(p, "Reel")
    old = beatcut.Plan.load(tmp_path / "plan.json")
    assert old.shots[0].rotate == -90


@pytest.mark.ffmpeg
def test_render_follows_a_tempo_map_with_framed_and_fast_shots(tmp_path):
    clip = tmp_path / "wide.mp4"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=960x540:r=30000/1001:d=6",
            "-pix_fmt",
            "yuv420p",
            clip,
        ]
    )
    m = music.grid(120, "--D#")
    grid = {"bpm": 120.0, "energy": "--D#", "first_downbeat": 0.0, "path": "Song"}
    shots = [
        beatcut.Shot(0.0, 2.0, str(clip), 0.3, x=0.1),
        beatcut.Shot(2.0, 3.0, str(clip), 0.3, speed=2.0),
        beatcut.Shot(3.0, 3.5, str(clip), 3.0, "drop", rotate=90),
        beatcut.Shot(3.5, 4.0, str(clip), 4.0, speed=0, vf="eq=gamma=1.2"),
    ]
    p = beatcut.Plan("Song", 2.0, 4.0, shots, [m.drops[0] - 2.0], grid)
    made = beatcut.render(p, tmp_path / "work", tmp_path / "Reel.mp4")
    info = probe(made["video"], count_frames=True)
    assert (info.width, info.height) == (1080, 1920) and info.frames == round(4.0 * 30000 / 1001)
    assert (tmp_path / "work" / "guide.wav").exists() and '"Song"' in made["note"].read_text()

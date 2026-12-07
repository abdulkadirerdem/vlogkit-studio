"""Retention tools: dead-air/filler cuts, jump cuts, pacing, hook, ending/loop, thumbnails, review."""

import pytest
from PIL import Image, ImageDraw, ImageFilter

from vlogkit.analysis import ending, hook, pacing, speech, thumbs
from vlogkit.analysis.review import _captions, review
from vlogkit.analysis.transcribe import Segment
from vlogkit.ff import ffmpeg, probe
from vlogkit.graphics.thumbnail import calmer_side, compose
from vlogkit.video import jumpcut


def W(a, b, text):
    return Segment(a, b, text)


# --------------------------------------------------------------------------- speech (pure)
def test_pauses_and_fillers_between_words():
    words = [
        W(0.0, 0.4, "Merhaba"),
        W(0.5, 0.8, "ııı"),
        W(1.9, 2.2, "bugün"),
        W(2.3, 2.6, "yani"),
        W(2.7, 3.0, "zirveye"),
    ]
    cuts = speech.word_cuts(words, "tr", min_pause=0.45, pad=0.12)
    kinds = [(c.kind, c.soft) for c in cuts]
    assert ("filler", False) in kinds and ("filler", True) in kinds  # ııı hard, yani soft
    pause = next(c for c in cuts if c.kind == "pause")
    assert pause.start == pytest.approx(0.92) and pause.end == pytest.approx(1.78)


def test_keep_segments_skips_soft_and_slivers():
    cuts = [
        speech.Cut(1.0, 2.0, "pause"),
        speech.Cut(2.05, 2.15, "filler", "yani", soft=True),
        speech.Cut(2.2, 3.0, "pause"),
        speech.Cut(6.0, 9.0, "quiet", soft=True),
    ]
    assert speech.keep_segments(10.0, cuts) == [(0.0, 1.0), (3.0, 10.0)]  # 2.0-2.2 is a sliver
    with_soft = speech.keep_segments(10.0, cuts, include_soft=True)
    assert with_soft == [(0.0, 1.0), (3.0, 6.0), (9.0, 10.0)]
    assert speech.saved(cuts) == pytest.approx(1.8)


def test_long_speechless_stretch_is_optional(tmp_path):
    words = [W(0.0, 0.5, "başla"), W(10.0, 10.5, "bitti")]
    cuts = speech.find_cuts(tmp_path / "x.mp4", words=words, silence=False)
    assert [(c.kind, c.soft) for c in cuts] == [("quiet", True)]  # running, not dead air


def test_remap_moves_times_to_the_cut_timeline():
    keep = [(0.0, 1.0), (2.0, 3.0)]
    assert jumpcut.remap(0.5, keep) == 0.5
    assert jumpcut.remap(2.5, keep) == pytest.approx(1.5)
    assert jumpcut.remap(1.5, keep) is None


# --------------------------------------------------------------------------- ffmpeg-backed
def _color_clip(path, colors, size="160x284", audio=False):
    """Concatenated solid-colour shots: [(colour, seconds), ...] at 30 fps (+ a sine)."""
    args = ["-y"]
    for c, d in colors:
        args += ["-f", "lavfi", "-i", f"color=c={c}:s={size}:r=30:d={d}"]
    n = len(colors)
    if audio:
        total = sum(d for _, d in colors)
        args += ["-f", "lavfi", "-i", f"sine=f=440:r=48000:d={total}"]
    graph = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]"
    args += ["-filter_complex", graph, "-map", "[v]"]
    if audio:
        args += ["-map", f"{n}:a", "-c:a", "aac"]
    ffmpeg([*args, "-pix_fmt", "yuv420p", path])
    return path


@pytest.mark.ffmpeg
def test_jumpcut_keeps_exact_frames_and_sync(tmp_path):
    src = tmp_path / "src.mp4"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=30:d=4",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:r=48000:d=4",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            src,
        ]
    )
    v, a = jumpcut.jumpcut(src, [(0.0, 1.0), (2.0, 3.0)], tmp_path / "v.mov", tmp_path / "a.wav")
    assert probe(v, count_frames=True).frames == 60
    assert probe(a).duration == pytest.approx(2.0, abs=0.03)


@pytest.mark.ffmpeg
def test_pacing_finds_long_static_shots(tmp_path):
    clip = _color_clip(tmp_path / "c.mp4", [("red", 4), ("blue", 1), ("green", 5)])
    p = pacing.analyze(clip, "short")
    assert [round(t) for t in p.cuts] == [4, 5]
    assert [(round(a), round(b)) for a, b in p.stretches] == [(0, 4), (5, 10)]
    # a caption popping in at 7 s splits the last stretch (graphics barely change the diff)
    p = pacing.analyze(clip, "short", extra=[7.0])
    assert [(round(a), round(b)) for a, b in p.stretches] == [(0, 4)]


@pytest.mark.ffmpeg
def test_hook_flags_a_black_silent_opening(tmp_path):
    clip = _color_clip(tmp_path / "c.mp4", [("black", 2), ("red", 2)], audio=True)
    checks = {
        c.name: c
        for c in hook.check(clip, "short", promise=["zirve"], captions=[(1.0, "Zirve 5 saatte")])
    }
    assert checks["Açılış karesi"].ok is False
    assert checks["İlk ses"].ok is True  # the sine starts at once
    assert checks["Vaat"].ok is True  # on screen at 1 s
    assert hook.promise_seen(["rekor"], 3.0, [W(5.0, 5.5, "rekor")])[0] is False  # said too late


@pytest.mark.ffmpeg
def test_loop_detects_an_end_that_matches_the_start(tmp_path):
    loops = _color_clip(tmp_path / "l.mp4", [("red", 1), ("blue", 1), ("red", 1)])
    assert ending.loop_candidates(loops)[-1][1] > 0.95
    other = _color_clip(tmp_path / "o.mp4", [("red", 1), ("blue", 2)])
    assert ending.loop_candidates(other)[-1][1] < 0.8
    assert ending.tail(10.0, [W(1, 2, "a"), W(3, 8.5, "b")]) == pytest.approx(1.5)


@pytest.mark.ffmpeg
def test_review_writes_a_report(tmp_path):
    clip = _color_clip(tmp_path / "c.mp4", [("red", 4), ("blue", 4)], audio=True)
    text, out = review(clip, "short", speech=False, out=tmp_path / "r.md")
    assert out.read_text() == text
    for section in ("## Süre", "## Kanca", "## Tempo", "## Bitiş", "## Ses"):
        assert section in text
    assert "düzeltilecek madde" in text.lower()


# --------------------------------------------------------------------------- thumbnails
def _checker(size=(320, 180)):
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    for x in range(0, size[0], 10):
        for y in range(0, size[1], 10):
            if (x // 10 + y // 10) % 2:
                d.rectangle((x, y, x + 9, y + 9), fill=(200, 40, 30))
    return im


def test_review_reads_karaoke_text_for_the_promise():
    # a karaoke hook has no t0 (its words carry the times): it used to be invisible to the check
    from vlogkit.graphics import Karaoke, caption

    k = Karaoke([[("Şu", 0.2), ("an", 0.3)], [("9", 0.5), ("saat", 0.7)]], t_end=1.4)
    caps = _captions([k, caption("[FİNİŞ]", 2.0, 3.0)])
    assert caps == [(0.2, "Şu an\n9 saat"), (2.0, "[FİNİŞ]")]
    assert hook.promise_seen(["9 saat"], 3.0, captions=caps)[0]


def test_frame_measures_prefer_sharp_colourful_frames():
    sharp = _checker()
    blurry = sharp.filter(ImageFilter.GaussianBlur(6))
    gray = sharp.convert("L").convert("RGB")
    s1, c1, e1 = thumbs.measure(sharp)
    s2, _, _ = thumbs.measure(blurry)
    _, c3, _ = thumbs.measure(gray)
    assert s1 > s2 and c1 > c3 and 0 <= e1 <= 1
    frames = [
        thumbs.Frame(t, 0, 0, 0, score=s) for t, s in [(1, 0.9), (1.5, 0.95), (6, 0.5), (9, 0.4)]
    ]
    assert [f.t for f in thumbs.pick(frames, 2, min_gap=2.0)] == [1.5, 6]


def test_thumbnail_text_goes_on_the_calm_side(tmp_path):
    im = Image.new("RGB", (1920, 1080), (40, 90, 160))
    im.paste(_checker((900, 1080)), (1020, 0))  # busy right half
    assert calmer_side(im) == "left"
    src = tmp_path / "f.png"
    im.save(src)
    out = compose(src, "ZİRVE\n[5 SAAT]", tmp_path / "t.jpg")
    assert Image.open(out).size == (1280, 720)
    vertical = tmp_path / "v.png"
    Image.new("RGB", (1080, 1920), "gray").save(vertical)
    assert Image.open(compose(vertical, "KAÇKAR", tmp_path / "v.jpg")).size == (1080, 1920)

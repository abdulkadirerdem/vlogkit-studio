"""Shorts tools: candidate windows, hook headline, caption styles, Turkish upper case, safe areas."""

import pytest
from PIL import Image

from vlogkit.analysis import moments
from vlogkit.analysis.transcribe import Segment
from vlogkit.graphics import captions
from vlogkit.graphics.render import compose_frame
from vlogkit.graphics.style import LANDSCAPE, VERTICAL, tr_upper, unsafe_zones


# --------------------------------------------------------------------------- candidates
def _segs():
    return [
        Segment(0.0, 4.0, "Bugün göle yürüyoruz."),
        Segment(4.3, 9.0, "Beş saat sürecek."),  # same paragraph (0.3 s pause)
        Segment(11.0, 20.0, "Yolda bir kurt gördük."),  # new paragraph (2 s pause)
        Segment(20.5, 33.0, "Kurt bizi görmedi bile."),
        Segment(36.0, 50.0, "Sonunda göl."),
        Segment(51.0, 52.0, "Altyazı M.K."),  # whisper on music: left out
    ]


def test_paragraphs_join_short_pauses_and_skip_hallucinations():
    units = moments.paragraphs(_segs())
    assert [(u.t0, u.t1) for u in units] == [(0.0, 9.0), (11.0, 33.0), (36.0, 50.0)]
    assert units[0].text == "Bugün göle yürüyoruz. Beş saat sürecek."
    assert units[0].sentences == [(0.0, "Bugün göle yürüyoruz."), (4.3, "Beş saat sürecek.")]


def test_windows_start_and_end_on_paragraph_edges():
    units = moments.paragraphs(_segs())
    assert moments.windows(units, 15, 60) == [(0, 2), (1, 2)]
    assert moments.windows(units, 15, 30) == [(1, 1)]  # 0-33 s is too long, 11-33 s fits
    assert moments.windows(units[:1], 15, 60) == []  # 9 s: too short


def test_candidates_carry_the_opening_and_the_signals():
    units = moments.paragraphs(_segs())
    loud = [(t / 10, -30.0 if t != 250 else -9.0) for t in range(0, 500)]
    motion = [(t / 10, 2.0) for t in range(0, 500)]
    m = moments.build(units, [(0, 2)], loud, motion)[0]
    assert (m.t0, m.t1, m.units) == (0.0, 50.0, 3)
    assert m.hook == "Bugün göle yürüyoruz."  # only what starts in the first 3 s
    assert m.loudest == pytest.approx(25.0) and m.loudest_lufs == -9.0
    assert m.motion == pytest.approx(2.0)
    assert m.words_per_s == pytest.approx(len(m.text.split()) / 50)
    assert m.frames[0] == 0.5 and m.frames[-1] == 49.5


def test_without_speech_the_shots_are_the_units():
    units = moments.shot_units([3.0, 5.0, 14.0, 15.0], 30.0, cap=8.0)
    assert [(u.t0, u.t1) for u in units] == [(0.0, 5.0), (5.0, 14.0), (14.0, 15.0), (15.0, 30.0)]


# --------------------------------------------------------------------------- styles + hook
def test_turkish_upper_case():
    assert tr_upper("kilitli ışık iğne [5 saat]") == "KİLİTLİ IŞIK İĞNE [5 SAAT]"


@pytest.mark.parametrize("style", list(captions.STYLES))
def test_every_style_draws_inside_its_window(style):
    el = captions.styled(style, "Göle [5 saat] kaldı", 1.0, 3.0)
    assert compose_frame([el], 2.9, VERTICAL.size).getbbox() is not None
    assert compose_frame([el], 0.5, VERTICAL.size).getbbox() is None
    assert compose_frame([el], 3.0, VERTICAL.size).getbbox() is None
    assert "5 saat" in el.text.replace("[", "").replace("]", "").lower()


def test_unknown_style_names_the_choices():
    with pytest.raises(ValueError, match="pop"):
        captions.styled("neon", "x", 0, 1)


def test_hook_title_sits_under_the_top_icons_and_fades():
    hook = captions.HookTitle("Göle [5 saat] kaldı", 0.0, 3.0)
    box = captions.drawn_box(hook, 1.5, VERTICAL.size)
    assert box and box[1] > 180 and box[3] < 600  # below the icons, in the top third
    assert compose_frame([hook], 3.1, VERTICAL.size).getbbox() is None
    assert captions.safe_notes([hook], VERTICAL.size) == []


def test_boxed_text_gets_a_dark_box_around_it():
    from vlogkit.graphics.text import render_line

    img = render_line("Kaçkar", 80, stroke=0, shadow=False)
    out = captions.boxed(img, 80)
    assert out.width > img.width and out.height > img.height
    assert out.getpixel((4, out.height // 2))[3] > 100  # the box reaches past the letters


# --------------------------------------------------------------------------- safe areas
def test_unsafe_zones_scale_with_the_canvas():
    v = dict(unsafe_zones((1080, 1920)))
    assert v["alttaki başlık ve kanal adı"] == (0, 1440, 1080, 1920)
    v4 = dict(unsafe_zones((2160, 3840)))
    assert v4["sağdaki butonlar"] == (1920, 2000, 2160, 3400)
    land = dict(unsafe_zones((3840, 2160)))
    assert land["alt kenar"] == (0, 2052, 3840, 2160)


class Block:
    """A solid white text-like block at a given box (for the safe-area check)."""

    def __init__(self, box, text="Yazı"):
        self.box, self.text, self.t0, self.t1 = box, text, 0.0, 2.0

    def draw(self, canvas, t):
        if self.t0 <= t < self.t1:
            canvas.paste(
                Image.new("RGBA", (self.box[2] - self.box[0], self.box[3] - self.box[1]), "white"),
                self.box[:2],
            )


def test_safe_notes_measure_how_much_text_is_covered():
    inside = Block((200, 1100, 800, 1250))
    low = Block((200, 1400, 800, 1600), "Alttaki yazı")  # 80 % below 1440
    edge = Block((200, 1300, 800, 1445), "Kenarda")  # a sliver
    notes = captions.safe_notes([inside, low, edge], VERTICAL.size)
    assert [fix for fix, _ in notes] == [False, None]
    assert "alttaki başlık" in notes[0][1] and "Alttaki yazı" in notes[0][1]
    assert captions.safe_notes([Block((300, 800, 1600, 900))], LANDSCAPE.size) == []


def test_gallery_has_every_style(tmp_path):
    out = captions.gallery(tmp_path / "g.jpg")
    im = Image.open(out)
    assert im.width == 360 * len(captions.STYLES)


def test_karaoke_wraps_long_sentences_inside_the_safe_width():
    long = "Bu çok uzun bir cümle ve karaoke stiliyle ekranın iki kenarından taşmamalı artık"
    k = captions.styled("karaoke", long, 0, 3)
    box = captions.drawn_box(k, 2.7, VERTICAL.size)
    assert box[2] - box[0] <= VERTICAL.max_w and box[0] >= 0

from PIL import Image

from vlogkit.graphics import (
    Caption,
    ChapterCard,
    Clock,
    Counter,
    EndCard,
    RewindFX,
    Subtitle,
    TitleCard,
    caption,
    compose_frame,
    emoji_notes,
)
from vlogkit.graphics.elements import count_emoji
from vlogkit.graphics.style import LANDSCAPE, LANDSCAPE_4K, MAX_W, is_emoji
from vlogkit.graphics.text import fit, parse_runs, render_line


def test_parse_runs_accent_and_emoji():
    runs = parse_runs("Hedef: [04:30]'da ⏱️")
    assert runs == [
        ("t", "Hedef: ", False),
        ("t", "04:30", True),
        ("t", "'da ", False),
        ("e", "⏱", False),
    ]


def test_render_line_rgba_with_content():
    im = render_line("Önce kahve ☕", 84)
    assert im.mode == "RGBA"
    assert im.getbbox() is not None
    assert im.width > 300


def test_keep_v_aligns_baselines():
    # regression: "az" (x-height only) floated above "En" when cropped per word
    a, b = render_line("En", 96, keep_v=True), render_line("az", 96, keep_v=True)
    assert a.height == b.height


def test_fit_limits_width():
    wide = Image.new("RGBA", (2000, 100))
    assert fit(wide).width == MAX_W
    small = Image.new("RGBA", (300, 100))
    assert fit(small) is small


def test_caption_only_draws_in_window():
    c = caption("Test", 1.0, 2.0)
    assert compose_frame([c], 0.5).getbbox() is None
    assert compose_frame([c], 1.5).getbbox() is not None
    assert compose_frame([c], 2.0).getbbox() is None


def test_caption_pops_in():
    c = Caption(render_line("Pop", 84), 0.0, 5.0)
    early = compose_frame([c], 0.02).getbbox()
    settled = compose_frame([c], 1.0).getbbox()
    assert (early[2] - early[0]) < (settled[2] - settled[0])


def test_clock_rolls_back_and_lands():
    clk = Clock(0.0, 1.0, 2.0, start="08:00", end="04:05")
    assert compose_frame([clk], 0.5).getbbox() is not None
    assert clk.m0 == 480 and clk.m1 == 245


def test_clock_can_roll_steadily():
    steady = Clock(0.0, 1.0, 2.0, start="08:00", end="18:00", ease=lambda u: u)
    compose_frame([steady], 0.5)
    assert ("13:00", False) in steady.cache  # halfway in time = halfway on the clock
    eased = Clock(0.0, 1.0, 2.0, start="08:00", end="18:00")
    compose_frame([eased], 0.5)
    assert ("13:00", False) not in eased.cache
    race = Clock(0.0, 1.0, 2.0, start="0:00", end="8:15", pad=False, ease=lambda u: u)
    compose_frame([race], 1.5)
    assert race.end == "8:15" and ("8:15", True) in race.cache


def test_counter_rolls_to_end_and_holds_it_in_accent():
    c = Counter(0.0, 1.0, 2.0, start=38.5, end=26.5, prefix="KM ")
    assert c.label(c.value_at(0.0)) == "KM 38.5"
    assert c.label(c.value_at(1.0)) == "KM 26.5"
    assert 26.5 < c.value_at(0.5) < 38.5
    assert compose_frame([c], 0.5).getbbox() is not None
    assert compose_frame([c], 1.5).getbbox() is not None
    assert compose_frame([c], 2.0).getbbox() is None
    assert ("KM 26.5", True) in c.cache  # landed value drawn in the accent colour


def test_parse_runs_splits_cjk_from_latin():
    assert parse_runs("走吧 go!") == [("c", "走吧", False), ("t", " go!", False)]
    assert parse_runs("拜拜，[武汉]！") == [
        ("c", "拜拜，", False),
        ("c", "武汉", True),
        ("c", "！", False),
    ]


def test_cjk_renders_with_cjk_font():
    im = render_line("拜拜，武汉！", 62)
    assert im.getbbox() is not None
    assert im.width > 5 * 62 * 0.8  # six full-width glyphs, not six tofu boxes of Montserrat


def test_symbols_render_as_emoji():
    for ch in "✨☀✈☕⛰✅⏱":
        assert is_emoji(ch), ch
    assert not is_emoji("→")  # Montserrat has arrows


def test_landscape_caption_uses_layout():
    c = caption("Hello", 0, 1, layout=LANDSCAPE)
    assert (c.cx, c.cy) == (LANDSCAPE.cap_x, LANDSCAPE.cap_y)
    assert compose_frame([c], 0.5, LANDSCAPE.size).size == (1920, 1080)


def test_subtitle_fades_and_sits_at_the_bottom():
    s = Subtitle("走吧！", 1.0, 2.0, LANDSCAPE)
    assert compose_frame([s], 0.9, LANDSCAPE.size).getbbox() is None
    box = compose_frame([s], 1.5, LANDSCAPE.size).getbbox()
    assert box is not None and box[1] > 850
    assert compose_frame([s], 2.0, LANDSCAPE.size).getbbox() is None


def test_chapter_card_wipes_in_top_left():
    card = ChapterCard(0.0, 3.0, "Hotel room tour", "CHAPTER 03", LANDSCAPE)
    early = compose_frame([card], 0.15, LANDSCAPE.size).getbbox()
    settled = compose_frame([card], 1.0, LANDSCAPE.size).getbbox()
    assert settled[0] >= LANDSCAPE.margin - 20 and settled[1] < 300
    assert early is None or (early[2] - early[0]) < (settled[2] - settled[0])
    assert compose_frame([card], 3.0, LANDSCAPE.size).getbbox() is None


def test_rewind_and_endcard_follow_the_layout():
    for el in (
        RewindFX(0, 1, layout=LANDSCAPE),
        EndCard(0, 1, "THANKS", "See you 👋", LANDSCAPE),
    ):
        assert compose_frame([el], 0.5, LANDSCAPE.size).getbbox() is not None


def test_count_emoji_counts_what_you_see():
    assert count_emoji("Zirve 🏔️") == 1
    assert count_emoji("👍🏻 tamam") == 1  # skin tone belongs to the thumb
    assert count_emoji("aile 👨‍👩‍👧") == 1  # one ZWJ sequence
    assert count_emoji("🇹🇷 bayrak") == 1
    assert count_emoji("[04:30] ⏱ 🔥") == 2
    assert count_emoji("Kaçkar → şimdi") == 0


def test_emoji_notes_enforce_the_house_rule():
    calm = [caption(f"satır {i}", i, i + 1) for i in range(6)] + [caption("zirve 🏔", 6, 7)]
    assert emoji_notes(calm) == []
    noisy = [caption(f"satır {i} 😂", i, i + 1) for i in range(4)] + [caption("iki 🔥🔥", 4, 5)]
    notes = emoji_notes(noisy)
    assert any("emoji yoğun: 5/5" in n for n in notes)
    assert any("birden çok emoji" in n for n in notes)
    subs = [Subtitle("merhaba 👋", 0, 1, layout=LANDSCAPE)]
    assert any("konuşma altyazısında" in n for n in emoji_notes(subs))


def test_4k_layout_is_the_1080p_design_twice_as_big():
    assert LANDSCAPE_4K.size == (3840, 2160) and LANDSCAPE_4K.scale == 2
    assert (LANDSCAPE_4K.sub_y, LANDSCAPE_4K.margin) == (2 * LANDSCAPE.sub_y, 2 * LANDSCAPE.margin)
    hd = Subtitle("Mola mola!", 0, 1, LANDSCAPE)
    uhd = Subtitle("Mola mola!", 0, 1, LANDSCAPE_4K)
    assert abs(uhd.img.width - 2 * hd.img.width) <= 8
    assert abs(uhd.img.height - 2 * hd.img.height) <= 8
    box = compose_frame([uhd], 0.5, LANDSCAPE_4K.size).getbbox()
    assert box[1] > 1700  # bottom of the 4K frame, like y≈955 in 1080p
    card = ChapterCard(0.0, 3.0, "Göl", layout=LANDSCAPE_4K)
    settled = compose_frame([card], 1.0, LANDSCAPE_4K.size).getbbox()
    assert settled[0] >= LANDSCAPE_4K.margin - 40 and settled[1] < 600
    assert (
        caption("Hi", 0, 1, layout=LANDSCAPE_4K).img.height
        > caption("Hi", 0, 1, layout=LANDSCAPE).img.height * 1.8
    )


def test_explicit_sizes_stay_pixels_on_a_scaled_layout():
    a = Subtitle("Mola", 0, 1, LANDSCAPE, size=76)
    b = Subtitle("Mola", 0, 1, LANDSCAPE_4K, size=76)
    assert a.img.size == b.img.size


def test_title_card_fades_in_centred_and_leaves():
    card = TitleCard(1.0, 4.0, "SOĞANLI", "[2800 m]'de buz gibi bir göl", layout=LANDSCAPE_4K)
    assert compose_frame([card], 0.9, LANDSCAPE_4K.size).getbbox() is None
    early = compose_frame([card], 1.05, LANDSCAPE_4K.size)
    full = compose_frame([card], 2.5, LANDSCAPE_4K.size)
    box = full.getbbox()
    cx = (box[0] + box[2]) / 2
    assert abs(cx - 1920) < 60  # centred
    assert early.getchannel("A").getextrema()[1] < full.getchannel("A").getextrema()[1]
    assert compose_frame([card], 4.0, LANDSCAPE_4K.size).getbbox() is None
    assert "SOĞANLI" in card.text


def test_designed_thumbnail_places_words_badges_and_light(tmp_path):
    from vlogkit.graphics.thumbnail import Badge, Words, check_sheet, crop_focus, design

    src = Image.new("RGB", (3840, 2160), (90, 120, 150))
    src.paste((200, 60, 60), (3000, 200, 3400, 600))  # a red square top right
    crop = crop_focus(src, (1280, 720), focus=(0.83, 0.19), zoom=2.0)
    assert crop.size == (1280, 720)
    # the crop stops at the frame edge, so the square (source 3200, 400) lands right of centre
    r, g, _ = crop.getpixel((853, 267))
    assert r > 150 and g < 100
    assert crop.getpixel((200, 600))[0] < 120  # 2x zoom: most of the frame is background
    out = design(
        src,
        tmp_path / "t.jpg",
        face=(0.7, 0.4),
        words=(Words("BUZ [GİBİ]", 0.05, 0.5, anchor="lm"),),
        badges=(Badge("2800 m", 0.05, 0.08),),
    )
    im = Image.open(out)
    assert im.size == (1280, 720)
    # the words start at their anchor (5 % in), not a shadow margin further right
    col = im.crop((64, 300, 80, 420)).convert("L").getextrema()
    assert col[0] < 60  # the black stroke of the first letter reaches the anchor column
    left = im.crop((40, 300, 500, 420)).convert("L").getextrema()
    assert left[1] - left[0] > 150  # white letters with a black stroke on the left
    face = im.getpixel((896, 288))[0] + im.getpixel((896, 288))[1]
    corner = im.getpixel((1270, 710))[0] + im.getpixel((1270, 710))[1]
    assert face > corner  # lit face, vignetted corner
    sheet = check_sheet([out, out], tmp_path / "s.jpg", widths=(320, 168))
    assert Image.open(sheet).size[0] == 320 + 168 + 16 * 3


def test_big_text_shadow_is_not_clipped_into_a_box():
    """Thumbnail-size text: the blurred shadow used to hit the fixed 60 px padding and end in a
    hard-edged rectangle around the words."""
    im = render_line("3 SAAT", 410)
    alpha = im.getchannel("A")
    w, h = im.size
    edges = [
        alpha.crop((0, 0, w, 2)),
        alpha.crop((0, h - 2, w, h)),
        alpha.crop((0, 0, 2, h)),
        alpha.crop((w - 2, 0, w, h)),
    ]
    assert max(e.getextrema()[1] for e in edges) <= 8

import pytest
from PIL import Image, ImageDraw

from vlogkit.analysis import segment
from vlogkit.graphics.thumbnail import Subject, bloat, bloat_source, cutout, design


def test_bloat_enlarges_the_middle_and_leaves_the_edge():
    im = Image.new("RGB", (400, 400), "white")
    ImageDraw.Draw(im).rectangle((180, 180, 219, 219), fill="black")  # 40 px square in the middle
    ImageDraw.Draw(im).rectangle((0, 0, 9, 9), fill="red")  # corner mark, far outside r_out
    out = bloat(im, (200, 200), r_in=60, r_out=150, scale=1.2)
    box = (
        out.convert("L").point(lambda v: 255 if v < 100 else 0).crop((100, 100, 300, 300)).getbbox()
    )
    assert 46 <= box[2] - box[0] <= 50  # 40 px -> 48 px
    assert out.getpixel((4, 4))[0] > 200 and out.getpixel((4, 4))[1] < 60  # corner untouched


def test_bloat_is_identity_outside_and_scaled_inside():
    c = (500.0, 500.0)
    assert bloat_source((500, 900), c, 100, 250, 1.2) == pytest.approx((500, 900))
    x, y = bloat_source((560, 500), c, 100, 250, 1.2)
    assert x == pytest.approx(550, abs=0.5) and y == pytest.approx(500)


def test_cutout_subject_sits_bottom_left_with_a_rim(tmp_path):
    frame = Image.new("RGB", (400, 400), (200, 40, 40))
    m = Image.new("L", (400, 400), 0)
    ImageDraw.Draw(m).ellipse((100, 50, 300, 400), fill=255)
    person = cutout(frame, m)
    assert person.getchannel("A").getpixel((200, 200)) == 255
    assert person.getchannel("A").getpixel((10, 10)) == 0
    person = person.crop(person.getchannel("A").getbbox())
    bg = Image.new("RGB", (1280, 720), (30, 60, 120))
    out = design(bg, tmp_path / "t.jpg", vivid=1.0, contrast=1.0, vignette=0,
                 subject=Subject(person, 0.02, 1.0, height=0.8, anchor="lb", brightness=1.0,
                                 contrast=1.0, vivid=1.0))  # fmt: skip
    im = Image.open(out)
    r, _, b = im.getpixel((150, 600))
    assert r > 150 and b < 90  # the red subject, bottom left
    r, _, b = im.getpixel((1100, 150))
    assert b > r  # background elsewhere
    # widest point of the ellipse (y ≈ 430); its soft edge lands ~6 px right of the anchor
    edge = im.getpixel((29, 432))  # white rim glow just outside the subject
    assert sum(edge) > sum((30, 60, 120)) + 60


@pytest.mark.skipif(not segment.available(), reason="macOS + swiftc only")
def test_vision_mask_has_the_image_size(tmp_path):
    img = Image.new("RGB", (640, 360), (235, 235, 230))
    d = ImageDraw.Draw(img)
    d.ellipse((260, 60, 380, 180), fill=(120, 80, 60))  # head
    d.rectangle((230, 170, 410, 360), fill=(20, 20, 25))  # body
    path = tmp_path / "p.png"
    img.save(path)
    try:
        m = segment.mask(path, tmp_path / "m.png")
    except RuntimeError as e:  # Vision may find no subject in a drawing
        pytest.skip(str(e))
    assert m.size == (640, 360) and m.mode == "L"


def test_arrow_and_ring_draw_where_asked():
    from vlogkit.graphics.thumbnail import Arrow, Ring

    arrow = Arrow((0.2, 0.2), (0.8, 0.8), bend=0.0).render((1280, 720))
    r, g, _, a = arrow.getpixel((round(0.5 * 1280), round(0.5 * 720)))
    assert a > 200 and r > 200 and g < 90  # red shaft in the middle
    assert arrow.getpixel((1200, 60))[3] == 0  # nothing far from it
    ring = Ring((0.5, 0.5), 0.2).render((1280, 720))
    assert ring.getpixel((640, 360))[3] == 0  # hollow
    top = ring.crop((600, 200, 680, 240)).getchannel("A").getextrema()[1]
    assert top > 200  # the stroke on the rim (radius 0.2 * 720 = 144 px above the centre)


def test_split_puts_each_picture_on_its_side_with_a_divider():
    from vlogkit.graphics.thumbnail import split

    a = Image.new("RGB", (1280, 720), (200, 0, 0))
    b = Image.new("RGB", (1280, 720), (0, 0, 200))
    out = split(a, b, (1280, 720), slant=0.06, line=0.01)
    assert out.getpixel((100, 360))[0] > 150  # left: a
    assert out.getpixel((1180, 360))[2] > 150  # right: b
    assert min(out.getpixel((640, 360))) > 200  # white divider through the middle


def test_design_takes_several_subjects(tmp_path):
    left = Image.new("RGBA", (200, 300), (255, 0, 0, 255))
    right = Image.new("RGBA", (200, 300), (0, 255, 0, 255))
    out = design(Image.new("RGB", (1280, 720), (20, 20, 20)), tmp_path / "s.jpg", vivid=1.0,
                 contrast=1.0, vignette=0,
                 subject=(Subject(left, 0.1, 1.0, 0.5, "lb", rim=0, brightness=1, contrast=1, vivid=1),
                          Subject(right, 0.9, 1.0, 0.5, "rb", rim=0, brightness=1, contrast=1, vivid=1)))  # fmt: skip
    im = Image.open(out)
    assert im.getpixel((200, 600))[0] > 200 and im.getpixel((1080, 600))[1] > 200


def test_lift_shadows_opens_darks_and_keeps_white():
    from vlogkit.graphics.thumbnail import lift_shadows

    im = Image.new("RGB", (2, 1))
    im.putpixel((0, 0), (40, 40, 40))
    im.putpixel((1, 0), (255, 255, 255))
    out = lift_shadows(im, 1.3)
    assert out.getpixel((0, 0))[0] > 55 and out.getpixel((1, 0)) == (255, 255, 255)
    rgba = Image.new("RGBA", (1, 1), (40, 40, 40, 128))
    assert lift_shadows(rgba, 1.3).getpixel((0, 0))[3] == 128


def test_clone_fill_paints_the_area_from_the_offset():
    from vlogkit.graphics.thumbnail import clone_fill

    im = Image.new("RGB", (400, 200), (40, 140, 40))  # grass
    ImageDraw.Draw(im).rectangle((0, 0, 399, 60), fill=(90, 150, 230))  # sky
    ImageDraw.Draw(im).rectangle((250, 70, 290, 180), fill=(10, 10, 10))  # a person to remove
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rectangle((250, 70, 290, 180), fill=255)
    out = clone_fill(im, m, offset=(-150, 0), grow=4, feather=2)
    r, g, _ = out.getpixel((270, 120))
    assert g > 120 and r < 80  # grass now
    assert out.getpixel((20, 20)) == (90, 150, 230)  # untouched elsewhere


def test_frost_whitens_the_chosen_corner_and_leaves_the_middle():
    from vlogkit.graphics.thumbnail import frost

    im = Image.new("RGB", (640, 360), (40, 60, 40))
    out = frost(im, reach=0.3, cold=0.0, haze=0.8, corners=(0, 0, 0, 1.0), seed=1)
    bl = sum(out.getpixel((6, 354)))
    tr = sum(out.getpixel((634, 6)))
    mid = out.getpixel((320, 180))
    assert bl > sum((40, 60, 40)) + 200  # frosted bottom-left
    assert tr < sum((40, 60, 40)) + 30  # top-right weight 0: clear
    assert mid == (40, 60, 40)
    cold = frost(im, reach=0.1, cold=0.5, haze=0, strength=0)
    r, _, b = cold.getpixel((320, 180))
    assert r < 40 and b > 40  # colder grade everywhere


def test_screen_sticker_drops_black_and_icy_recolours():
    from vlogkit.graphics.thumbnail import Sticker, icy, place_sticker

    ice = Image.new("RGB", (100, 100), (0, 0, 0))
    ImageDraw.Draw(ice).rectangle((30, 30, 70, 70), fill=(255, 140, 40))  # orange-lit "cube"
    blue = icy(ice)
    r, _, b = blue.getpixel((50, 50))
    assert b >= r and b > 200  # recoloured to icy blue
    assert blue.getpixel((5, 5)) == (0, 0, 0)  # black stays black
    canvas = Image.new("RGBA", (400, 400), (60, 90, 60, 255))
    out = place_sticker(canvas, Sticker(blue, 0.0, 1.0, height=0.5, anchor="lb"))
    assert out.getpixel((10, 210))[:3] == (60, 90, 60)  # the black border vanished (screen)
    assert out.getpixel((100, 300))[2] > 200  # the cube shows


def test_words_can_be_coloured():
    from vlogkit.graphics.thumbnail import ICE_BLUE, Words, text_block

    block, _, _ = text_block(Words("BUZ", 0.5, 0.5, anchor="mm", color=ICE_BLUE), 1280, 720)
    w, h = block.size
    px = [block.getpixel((x, y)) for y in range(0, h, 3) for x in range(0, w, 3)]
    px = [p for p in px if p[3] == 255 and p[2] > 200]
    assert px and all(p[0] < 230 for p in px[:50])  # ice blue letters, not white

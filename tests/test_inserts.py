from PIL import Image

from vlogkit.audio import synth
from vlogkit.graphics import FilmLeader, PhotoInset, Rain, RingMark, SoftText
from vlogkit.graphics.style import LANDSCAPE
from vlogkit.video.zoom import Zoom

SIZE = LANDSCAPE.size


def canvas() -> Image.Image:
    return Image.new("RGBA", SIZE, (0, 0, 0, 0))


def test_film_leader_covers_the_frame_and_counts_down():
    lead = FilmLeader(2.0, LANDSCAPE, numbers=3, per=1.0)
    assert lead.t1 == 5.0
    before = canvas()
    lead.draw(before, 1.9)
    assert before.getpixel((960, 540))[3] == 0  # not yet
    a, b = canvas(), canvas()
    lead.draw(a, 2.5)  # "3", half swept
    lead.draw(b, 3.5)  # "2"
    assert a.getpixel((40, 40))[3] == 255 and b.getpixel((960, 300))[3] == 255  # opaque
    centre = (900, 440, 1020, 640)
    assert a.crop(centre).tobytes() != b.crop(centre).tobytes()  # the digit changed


def test_photo_inset_is_rounded_and_timed():
    photo = Image.new("RGB", (800, 600), (200, 30, 30))
    ins = PhotoInset(photo, 1.0, 3.0, cx=1500, cy=300, width=400, radius=40, shadow=0,
                     ring=(0.5, 0.5, 0.1))  # fmt: skip
    c = canvas()
    ins.draw(c, 0.5)
    assert c.getpixel((1500, 300))[3] == 0
    c = canvas()
    ins.draw(c, 2.0)
    r, _, _, a = c.getpixel((1500 + 120, 300))
    assert r > 150 and a > 200  # the photo
    assert c.getpixel((1300 + 2, 150 + 2))[3] < 40  # rounded corner stays clear
    assert c.getpixel((1500 + 40, 300))[0] > 200 and c.getpixel((1500 + 40, 300))[1] > 150  # ring


def test_rain_draws_only_in_its_window():
    rain = Rain(1.0, 2.0, LANDSCAPE, drops=300)
    c = canvas()
    rain.draw(c, 0.5)
    assert c.getbbox() is None
    c = canvas()
    rain.draw(c, 1.5)
    _, hi = c.getchannel("A").getextrema()
    assert 0 < hi < 140  # translucent streaks


def test_soft_text_fades_in():
    st = SoftText("Beğenip abone olmayı unutmayın", 1.0, 5.0, LANDSCAPE)
    early, late = canvas(), canvas()
    st.draw(early, 1.1)
    st.draw(late, 3.0)
    assert early.getchannel("A").getextrema()[1] < late.getchannel("A").getextrema()[1]


def test_zoom_step_chains_without_a_dip():
    z = Zoom().step(1.0, 2.0, 0.0, 0.18).step(2.0, 3.0, 0.18, 0.38)
    assert "0.18+(0.2)*(1-exp(-(t-2)*18))" in z.expr()
    assert abs(z.peak() - 1.56) < 1e-9  # bound: sum of the steps' larger ends


def test_synth_texture_sounds():
    for s in (synth.projector(3.0, 3.0), synth.hiss(1.0, 2.5), synth.rain(1.0, 2.5)):
        assert s.startswith("anoisesrc=") and "adelay=" in s
    assert "tremolo=f=24" in synth.projector(0, 1)


def test_ring_mark_grows_around_its_target():
    ring = RingMark(1.0, 3.0, cx=500, cy=500, rx=200, ry=120, width=12, draw_s=0.4)
    start, done = canvas(), canvas()
    ring.draw(start, 1.05)
    ring.draw(done, 2.0)
    assert done.getpixel((500, 500))[3] == 0  # hollow
    assert done.getpixel((700, 500))[0] > 200 and done.getpixel((300, 500))[3] > 200
    assert start.getpixel((300, 500))[3] == 0  # the stroke has not come round yet


def test_soft_text_lines_do_not_overlap():
    one = SoftText("ama zaten bazı yolculukların", 0.0, 2.0, LANDSCAPE)
    two = SoftText("ama zaten bazı yolculukların\nbir sebebe ihtiyacı yok.", 0.0, 2.0, LANDSCAPE)
    assert two.img.height > 2 * one.img.height  # a line gap, not stacked on top of each other


def test_soft_text_can_fade_in_place():
    still = SoftText("Bazen sadece yola çıkmak yetiyor.", 1.0, 5.0, LANDSCAPE, rise=0)
    early, late = canvas(), canvas()
    still.draw(early, 1.3)
    still.draw(late, 4.0)
    assert early.getchannel("A").getbbox() == late.getchannel("A").getbbox()  # no slide

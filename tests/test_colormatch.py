"""video.colormatch: Oklab maths, robust statistics, the transfer and its safety limits, the .cube
file, and the LUT in ffmpeg on a synthetic 10-bit clip."""

import itertools
import random
from array import array
from dataclasses import replace

import pytest
from PIL import Image, ImageDraw

from vlogkit.ff import ffmpeg
from vlogkit.video import colormatch as cm
from vlogkit.video.colormatch import Stats

W, H = 320, 180


def scene(tint=(1.0, 1.0, 1.0), gain=1.0) -> Image.Image:
    """A small "landscape": a grey ramp (sky to ground) with skin, foliage, sky and red patches.
    `tint` multiplies R, G, B (a white-balance cast), `gain` the exposure."""
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(H):
        for x in range(W):
            v = 30 + 190 * x / (W - 1)
            px[x, y] = (round(v), round(v), round(v))
    d = ImageDraw.Draw(im)
    for box, color in (
        ((20, 20, 90, 80), (205, 150, 120)),
        ((110, 20, 180, 80), (60, 140, 60)),
        ((200, 20, 300, 80), (110, 160, 220)),
        ((20, 110, 90, 160), (200, 40, 40)),
    ):
        d.rectangle(box, fill=color)
    lut = [[min(255, round(i * t * gain)) for i in range(256)] for t in tint]
    return im.point(lut[0] + lut[1] + lut[2])


def cube_rows(text: str) -> list[tuple[float, float, float]]:
    rows = [ln for ln in text.splitlines() if ln and (ln[0].isdigit() or ln[0] == "-")]
    return [tuple(float(v) for v in ln.split()) for ln in rows]


# --------------------------------------------------------------------------- Lab
def test_lab_round_trip_and_known_values():
    rnd = random.Random(7)
    colors = [tuple(rnd.random() for _ in range(3)) for _ in range(2000)]
    colors += list(itertools.product((0.0, 0.25, 0.5, 1.0), repeat=3))
    for c in colors:
        assert cm.oklab_to_rgb(*cm.rgb_to_oklab(*c)) == pytest.approx(c, abs=1e-9)
    assert cm.rgb_to_oklab(1, 1, 1) == pytest.approx((100, 0, 0), abs=1e-3)
    assert cm.rgb_to_oklab(0, 0, 0) == pytest.approx((0, 0, 0), abs=1e-9)
    assert cm.rgb_to_oklab(1, 0, 0) == pytest.approx((62.80, 22.49, 12.58), abs=0.01)  # Ottosson
    grey = cm.rgb_to_oklab(0.5, 0.5, 0.5)
    assert grey[0] == pytest.approx(59.82, abs=0.01) and grey[1:] == pytest.approx((0, 0), abs=1e-3)
    assert all(0 <= v <= 1 for v in cm.oklab_to_rgb(50, 40, -40))  # out of gamut: clipped


# --------------------------------------------------------------------------- statistics
def test_stats_skip_clipped_and_crushed_pixels():
    grey = Image.new("RGB", (100, 50), (128, 128, 128))
    blown = grey.copy()
    blown.paste((255, 255, 255), (0, 0, 60, 50))  # 60 % blown sky
    blown.paste((2, 2, 2), (60, 0, 80, 50))  # 20 % crushed black
    s, b = cm.stats([grey]), cm.stats([blown])
    assert b.n == 20 * 50 and s.n == 100 * 50
    assert b.l50 == pytest.approx(s.l50)
    assert s.l50 == pytest.approx(cm.rgb_to_oklab(*(3 * [128 / 255]))[0], abs=1e-6)
    assert b.spread == pytest.approx(0) and abs(b.cast_a) < 1e-3 and abs(b.cast_b) < 1e-3
    with pytest.raises(ValueError):
        cm.stats([Image.new("RGB", (32, 32), (255, 255, 255))])


def test_stats_read_the_cast_from_neutrals_not_from_content():
    """A green forest is not a green cast: the neutral axis comes from the least colourful pixels."""
    forest = scene()
    forest.paste((50, 130, 50), (0, 90, 320, 180))  # half the frame foliage
    s = cm.stats([forest])
    assert abs(s.cast_a) < 0.3 and abs(s.cast_b) < 0.3
    cool = cm.stats([scene(tint=(0.85, 1.0, 1.15))])
    assert cool.cast_b < -1.2  # a real blue cast moves the neutral axis
    one = cm.stats([scene()])
    assert cm.stats([scene(), scene()]) == replace(one, n=2 * one.n)  # frames pool, not average


# --------------------------------------------------------------------------- the transfer
def test_identity_when_ref_equals_target():
    s = cm.stats([scene(tint=(1.1, 1.0, 0.9), gain=0.8)])
    t = cm.transfer(s, s, strength=1.0)
    assert t.l_shift == 0 and t.l_gain == 1 and t.sat_gain == 1 and t.cast_to == t.cast_from
    rows = cube_rows(cm.transfer_lut(s, s, size=17, strength=1.0))
    grid = [i / 16 for i in range(17)]
    expected = [(r, g, b) for b in grid for g in grid for r in grid]
    assert max(abs(a - e) for row, ex in zip(rows, expected, strict=True)
               for a, e in zip(row, ex, strict=True)) < 2e-6  # fmt: skip


def test_strength_zero_is_identity_whatever_the_pair():
    ref, target = cm.stats([scene()]), cm.stats([scene(tint=(0.7, 0.9, 1.3), gain=0.6)])
    rows = cube_rows(cm.transfer_lut(ref, target, size=9, strength=0.0))
    grid = [i / 8 for i in range(9)]
    expected = [(r, g, b) for b in grid for g in grid for r in grid]
    assert rows == pytest.approx(expected, abs=2e-6)


def test_blue_dark_target_moves_towards_a_neutral_reference():
    ref = cm.stats([scene()])
    target = cm.stats([scene(tint=(0.85, 1.0, 1.15), gain=0.75)])
    t = cm.transfer(ref, target, strength=1.0)
    grey = (0.4 * 0.85, 0.4, 0.4 * 1.15)  # a grey wall, as the blue camera saw it
    before, after = cm.rgb_to_oklab(*grey), cm.rgb_to_oklab(*t.rgb(*grey))
    assert before[2] < -1.5 and abs(after[2]) < abs(before[2]) / 2  # much less blue
    assert after[0] > before[0] + 3  # brighter, towards the reference
    assert t.l_shift == pytest.approx(ref.l50 - target.l50, abs=0.01)
    half = cm.transfer(ref, target, strength=0.5)
    assert half.l_shift == pytest.approx(t.l_shift / 2)
    mid = cm.rgb_to_oklab(*half.rgb(*grey))
    assert after[2] > mid[2] > before[2]  # strength is a dial, not a switch


def test_black_and_white_stay_neutral():
    ref = cm.stats([scene(tint=(1.2, 1.0, 0.8))])  # warm reference
    target = cm.stats([scene(tint=(0.8, 1.0, 1.2))])
    t = cm.transfer(ref, target, strength=1.0)
    assert t.rgb(0, 0, 0) == pytest.approx((0, 0, 0), abs=1e-6)
    assert t.rgb(1, 1, 1) == pytest.approx((1, 1, 1), abs=1e-4)
    curve = [t.rgb(v, v, v)[1] for v in (i / 20 for i in range(21))]
    assert curve == sorted(curve)  # the tone curve never folds back


def test_safety_limits_hold_for_an_extreme_pair():
    flat = Image.new("RGB", (64, 64))
    flat.putdata([(120 + (i % 7), 122, 125 + (i % 5)) for i in range(64 * 64)])  # dull, low key
    punchy = scene(gain=1.1)  # contrasty and colourful
    a, b = cm.stats([flat]), cm.stats([punchy])
    up = cm.transfer(b, a, strength=1.0)
    assert up.l_gain == pytest.approx(cm.GAIN[1]) and up.sat_gain == pytest.approx(cm.GAIN[1])
    down = cm.transfer(a, b, strength=1.0)
    assert down.l_gain == pytest.approx(cm.GAIN[0]) and down.sat_gain == pytest.approx(cm.GAIN[0])
    night = Stats(2, 8, 20, 0, -10, 8, 1000)
    day = Stats(40, 70, 92, 0, 25, 20, 1000)
    t = cm.transfer(day, night, strength=1.0)
    assert t.l_shift == pytest.approx(cm.MAX_SHIFT)  # a night shot stays a night shot
    shift = (t.cast_to[0] - t.cast_from[0], t.cast_to[1] - t.cast_from[1])
    assert shift == pytest.approx((0, cm.MAX_CAST))
    rows = cube_rows(cm.transfer_lut(day, night, size=9, strength=1.0))
    assert all(0 <= v <= 1 for row in rows for v in row)
    knots = [k[1] for k in t.knots]
    assert knots == sorted(knots) and knots[0] == 0 and knots[-1] == 100


def test_cube_file_format():
    s = cm.stats([scene()])
    text = cm.transfer_lut(s, cm.stats([scene(gain=0.8)]))
    lines = text.splitlines()
    assert lines[0] == 'TITLE "vlogkit colormatch"'
    assert "LUT_3D_SIZE 33" in lines and "DOMAIN_MAX 1.0 1.0 1.0" in lines
    assert lines.index("LUT_3D_SIZE 33") < lines.index("DOMAIN_MIN 0.0 0.0 0.0")
    assert all(ln.startswith("#") for ln in lines[1:4])  # the stats, for later
    rows = cube_rows(text)
    assert len(rows) == 33**3 and all(len(r) == 3 for r in rows)
    ident = cube_rows(cm.cube_text(lambda r, g, b: (r, g, b), size=3))
    assert ident[:4] == [(0, 0, 0), (0.5, 0, 0), (1, 0, 0), (0, 0.5, 0)]  # red runs fastest
    with pytest.raises(ValueError):
        cm.cube_text(lambda r, g, b: (r, g, b), size=1)


def test_lut_filter_string(tmp_path):
    f = cm.lut_filter(tmp_path / "a.cube")
    assert f.startswith("format=gbrp16le,lut3d=file=") and f.endswith(":interp=tetrahedral")
    assert "interp=trilinear" in cm.lut_filter("a.cube", "trilinear")
    assert cm._escape("/x/we ird:d,ir'[1]/a.cube") == "/x/we ird\\\\:d\\,ir\\\\\\'\\[1\\]/a.cube"
    with pytest.raises(ValueError):
        cm.lut_filter("a.cube", "cubic")


# --------------------------------------------------------------------------- ffmpeg
def _yuv10(src, vf: str, out) -> array:
    ffmpeg(["-y", "-i", src, "-vf", f"{vf},format=yuv422p10le", "-frames:v", "1",
            "-f", "rawvideo", out])  # fmt: skip
    a = array("H")
    a.frombytes(out.read_bytes())
    return a


@pytest.mark.ffmpeg
def test_lut_keeps_10bit_and_odd_paths_work(tmp_path):
    """An identity .cube through `lut_filter` on a 10-bit ramp is bit-exact (no 8-bit step), from
    a folder whose name needs escaping."""
    ramp = tmp_path / "ramp.mkv"
    ffmpeg(["-y", "-f", "lavfi", "-i",
            "color=black:s=1024x16:d=0.1:r=10,format=gbrp16le,"
            "geq=r='65535*X/1023':g='65535*(0.2+0.6*X/1023)':b='65535*0.5'",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le",
            "-c:v", "ffv1", ramp])  # fmt: skip
    odd = tmp_path / "we ird:dir,x'y[1]"
    odd.mkdir()
    cube = odd / "id.cube"
    cube.write_text(cm.cube_text(lambda r, g, b: (r, g, b), size=33))
    src = _yuv10(ramp, "null", tmp_path / "a.raw")
    out = _yuv10(ramp, cm.lut_filter(cube), tmp_path / "b.raw")
    assert out == src
    luma = out[1024 * 8 : 1024 * 9]
    assert len(set(luma)) > 400  # 10-bit steps survive (8-bit would leave < 256)
    eight = _yuv10(ramp, f"format=rgb24,lut3d=file={cm._escape(cube)}", tmp_path / "c.raw")
    assert len(set(eight[1024 * 8 : 1024 * 9])) < 256  # what the explicit gbrp16le avoids


@pytest.mark.ffmpeg
def test_match_moves_a_tinted_clip_towards_the_reference(tmp_path):
    ref = tmp_path / "ref.png"
    scene().save(ref)
    target_png = tmp_path / "target.png"
    scene(tint=(0.85, 1.0, 1.15), gain=0.75).save(target_png)
    clip = tmp_path / "target.mov"
    ffmpeg(["-y", "-loop", "1", "-framerate", "30000/1001", "-i", target_png, "-t", "1",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le",
            "-c:v", "prores_ks", "-profile:v", "3", clip])  # fmt: skip
    r = cm.match(clip, ref, tmp_path / "color" / "m.cube", strength=1.0)
    assert r["cube"].exists() and r["preview"].exists()
    assert len(r["times"]) == cm.SAMPLES
    before, after = r["delta"]["before"], r["delta"]["after"]
    assert before["cast"] > 1.2 and after["cast"] < before["cast"] / 3
    assert abs(after["lightness"]) < abs(before["lightness"]) / 2
    assert "ışık" in r["summary"] and "->" in r["summary"]
    with Image.open(r["preview"]) as im:
        assert im.width == 3 * 640 + 2 * 6
    # the LUT in a real 10-bit chain: the graded clip's grey ramp is less blue than the source
    graded = tmp_path / "graded.mov"
    ffmpeg(["-y", "-i", clip, "-vf", f"{cm.lut_filter(r['cube'])},format=yuv422p10le",
            "-c:v", "prores_ks", "-profile:v", "3", graded])  # fmt: skip
    frames = []
    for name, src in (("a", clip), ("b", graded)):
        png = tmp_path / f"{name}.png"
        ffmpeg(["-y", "-i", src, "-frames:v", "1", png])
        frames.append(cm.stats([png]))
    assert abs(frames[1].cast_b - r["ref"].cast_b) < abs(frames[0].cast_b - r["ref"].cast_b) / 3
    assert frames[1].l50 == pytest.approx(r["after"].l50, abs=1.5)  # the preview tells the truth


@pytest.mark.ffmpeg
def test_match_with_a_video_reference_and_explicit_times(tmp_path):
    src = tmp_path / "ref.png"
    scene(tint=(1.15, 1.0, 0.85)).save(src)
    ref = tmp_path / "ref.mp4"
    ffmpeg(["-y", "-loop", "1", "-i", src, "-t", "2", "-pix_fmt", "yuv420p", ref])
    target = tmp_path / "t.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=2", "-pix_fmt", "yuv420p", target])
    r = cm.match(target, ref, tmp_path / "x.cube", at=[0.5, 1.5], ref_at=1.0, preview=False)
    assert r["times"] == [0.5, 1.5] and r["preview"] is None
    with pytest.raises(ValueError):
        cm.match(target, ref, tmp_path / "y.cube", at=[9.0])

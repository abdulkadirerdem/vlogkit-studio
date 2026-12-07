"""video.background: spec parsing, matte refinement, a synthetic end-to-end composite (injected
matte, no Vision), and real Vision runs when this Mac has them."""

import os
import struct
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

from vlogkit.ff import ffmpeg, probe
from vlogkit.video import background as bgm
from vlogkit.video.background import Match, Plan, Refine, Spec, parse_spec

FPS = Fraction(30000, 1001)
W, H = 320, 180


# --------------------------------------------------------------------------- specs
def test_generated_and_keep_specs():
    assert parse_spec("studio") == Spec("studio")
    assert parse_spec("Studio:#123") == Spec("studio", colors=("#112233",))
    assert parse_spec("keep") == Spec("keep")
    assert parse_spec("keep:#FFDDAA:0.6") == Spec("keep", colors=("#ffddaa",), strength=0.6)
    assert parse_spec("keep:0.25").strength == 0.25
    assert parse_spec("#abc") == Spec("color", colors=("#aabbcc",))
    assert parse_spec("color:#010203") == Spec("color", colors=("#010203",))
    assert parse_spec("gradient:#000,#fff").colors == ("#000000", "#ffffff")


def test_media_specs():
    s = parse_spec("~/land.jpg")
    assert s.kind == "image" and s.path == Path.home() / "land.jpg"
    s = parse_spec("a/b/clip.MP4@1:02.5")
    assert s.kind == "video" and s.path == Path("a/b/clip.MP4") and s.at == 62.5
    assert parse_spec("clip.mov") == Spec("video", Path("clip.mov"), 0.0)
    s = parse_spec("frame:ham/DJI_0038.MP4@60")
    assert s.kind == "frame" and s.at == 60 and s.path == Path("ham/DJI_0038.MP4")
    assert parse_spec("me@home.png") == Spec("image", Path("me@home.png"))  # '@' but no time


@pytest.mark.parametrize(
    "bad", ["", "keep:1.5", "keep:warm", "gradient:#000", "color:blue", "notes.txt", "#12"]
)
def test_bad_specs(bad):
    with pytest.raises(ValueError):
        parse_spec(bad)


# --------------------------------------------------------------------------- pure helpers
def test_sizes_weights_and_grain():
    assert bgm.matte_size(3840, 2160) == (1920, 1080)
    assert bgm.matte_size(2160, 3840) == (1080, 1920)
    assert bgm.matte_size(1280, 720) == (1280, 720)  # never upscaled
    assert bgm._weights(3) == "1 2 1" and bgm._weights(5) == "1 4 6 4 1"
    assert bgm.auto_grain(Spec("studio"), 0) == 1.0
    assert bgm.auto_grain(Spec("image", Path("x.jpg")), 0) == 0.0
    assert bgm.auto_grain(Spec("image", Path("x.jpg")), 12) == 1.0
    assert bgm.auto_grain(Spec("keep"), 12) == 0.0


def _plan(spec: str, **kw) -> Plan:
    lift = kw.pop("lift", None)
    return Plan(3840, 2160, FPS, parse_spec(spec), Refine(**kw), blur=0, lift=lift)


def test_graph_shape():
    g = bgm.build_graph(_plan("studio"))
    # a looped still must get the source frame duration first (else framesync freezes the
    # subject for a second: the 1-s still frame "lasts" 30 source frames)
    assert "fps=30000/1001,loop=loop=-1:size=1:start=0" in g
    assert "grainextract" in g and "[m_wrap][mwb]lut2" in g  # grain transfer + light wrap
    assert g.endswith("maskedmerge,settb=expr=1001/30000,setpts=N,format=yuv422p10le[v]")
    assert "eq=" not in g and "curves=" not in g and "noise=" not in g  # 8-bit filters
    keep = bgm.build_graph(_plan("keep:0.5"))
    assert "[m_wrap]" not in keep and "grainextract" not in keep  # no wrap, no grain on the curtain
    assert "lut2=c0='clip(x*2,0,1023)'" in keep  # outward feather: no glow rim on the subject
    smooth = bgm.build_graph(_plan("studio", smooth=3))
    assert "tmix=frames=3:weights='1 2 1',trim=start_frame=1,tpad=stop_mode=clone:stop=1" in smooth
    assert "tmix" not in g  # off by default (ghosts fast gestures)
    dim = bgm.build_graph(_plan("studio", lift=Match(1.1, 0, 0, 0.8)))
    assert "[bg]lutyuv=y='64+(val-64)*0.8000'" in dim and "[s_fg]lutyuv" in dim


def test_match_lift_meets_in_the_middle():
    dark = [Image.new("RGB", (16, 9), (40, 40, 40))]
    bright = [Image.new("RGB", (16, 9), (200, 200, 200))]
    full = [Image.new("L", (16, 9), 255)]
    m = bgm.match_lift(dark, full, bright)
    assert m.gain == pytest.approx(1.12) and m.bg == pytest.approx(0.7)
    same = bgm.match_lift(bright, full, bright)
    assert same.gain == pytest.approx(1.0) and same.bg == pytest.approx(1.0)
    assert bgm.match_lift(dark, [Image.new("L", (16, 9), 0)], bright) == Match()  # no subject


# --------------------------------------------------------------------------- ffmpeg
def _gray_video(path: Path, vf: str, frames: int, size=(W, H)) -> Path:
    w, h = size
    ffmpeg(["-y", "-f", "lavfi", "-i", f"color=black:s={w}x{h}:r=30000/1001", "-vf",
            f"format=gray,{vf}", "-frames:v", str(frames), "-c:v", "ffv1", path])  # fmt: skip
    return path


def _refined(matte: Path, r: Refine, size=(W, H)) -> list[list[int]]:
    """Run matte_chain -> per-frame lists of 10-bit values."""
    w, h = size
    out = matte.with_suffix(".raw")
    tb = f"{FPS.denominator}/{FPS.numerator}"
    ffmpeg(["-y", "-i", matte, "-filter_complex", bgm.matte_chain(r, w, h, tb, "0:v", "m"),
            "-map", "[m]", "-f", "rawvideo", "-pix_fmt", "gray10le", out])  # fmt: skip
    data = out.read_bytes()
    n = w * h
    vals = struct.unpack(f"<{len(data) // 2}H", data)
    return [list(vals[i * n : (i + 1) * n]) for i in range(len(vals) // n)]


@pytest.mark.ffmpeg
def test_choke_keeps_the_soft_edge_inside_the_matte(tmp_path):
    m = _gray_video(tmp_path / "sq.mkv", "drawbox=x=100:y=50:w=120:h=80:color=white:t=fill", 2)
    f = _refined(m, Refine(feather=18, choke=0.5))[0]  # 18 px at 1080p = 3 px here
    px = lambda x, y: f[y * W + x]  # noqa: E731
    assert px(160, 90) == 1023  # deep inside: solid
    assert px(99, 90) == 0 and px(96, 90) == 0  # outside the matte line: nothing spills out
    assert 0 < px(102, 90) < 1023  # the ramp lies inside
    plain = _refined(m, Refine(feather=18, choke=0))[0]
    assert plain[90 * W + 98] > 0  # without the choke the blur leaks outside


@pytest.mark.ffmpeg
def test_erosion_shrinks_the_matte(tmp_path):
    m = _gray_video(tmp_path / "sq.mkv", "drawbox=x=100:y=50:w=120:h=80:color=white:t=fill", 1)
    f0 = _refined(m, Refine(feather=0, choke=0, erode=0))[0]
    f2 = _refined(m, Refine(feather=0, choke=0, erode=2))[0]
    assert f0[90 * W + 101] == 1023 and f2[90 * W + 101] == 0
    assert f2[90 * W + 102] == 1023


@pytest.mark.ffmpeg
def test_temporal_smoothing_is_centred(tmp_path):
    # only frame 5 is white: a centred 1-2-1 window gives 0.25 / 0.5 / 0.25 on frames 4 / 5 / 6
    # (/0.99: the top 1 % of the curve is solid)
    m = _gray_video(tmp_path / "pulse.mkv", "geq=lum='if(eq(N\\,5)\\,255\\,0)'", 10, (8, 8))
    frames = _refined(m, Refine(smooth=3, feather=0, choke=0), (8, 8))
    centre = [f[4 * 8 + 4] for f in frames]
    assert len(centre) == 10
    assert centre[5] == pytest.approx(512 / 0.99, abs=3)
    assert centre[4] == pytest.approx(256 / 0.99, abs=3)
    assert centre[6] == pytest.approx(256 / 0.99, abs=3)
    assert centre[3] == 0 and centre[7] == 0
    off = [f[4 * 8 + 4] for f in _refined(m, Refine(smooth=1, feather=0, choke=0), (8, 8))]
    assert off == [1023 if i == 5 else 0 for i in range(10)]


def _moving_subject(tmp: Path, frames: int = 12) -> tuple[Path, Path]:
    """A dark 'curtain' with an orange square moving 8 px per frame + its exact matte."""

    def render(out: Path, base: str, box: str, fmt: str) -> Path:
        ffmpeg(["-y", "-f", "lavfi", "-i", f"color={base}:s={W}x{H}:r=30000/1001", "-f", "lavfi",
                "-i", f"color={box}:s=80x80:r=30000/1001", "-filter_complex",
                f"[0][1]overlay=x='40+8*n':y=50,format={fmt}", "-frames:v", str(frames),
                "-c:v", "ffv1", out])  # fmt: skip
        return out

    src = render(tmp / "src.mkv", "0x141414", "0xd08030", "yuv420p10le")
    return src, render(tmp / "m.mkv", "black", "white", "gray")


def _frames_rgb(path: Path) -> list[Image.Image]:
    raw = path.with_suffix(".rgb")
    ffmpeg(["-y", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", raw])
    data = raw.read_bytes()
    n = W * H * 3
    return [
        Image.frombytes("RGB", (W, H), data[i * n : (i + 1) * n]) for i in range(len(data) // n)
    ]


def _close(a, b, tol=14):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def _left_edge(matte: Image.Image, y: int = 90) -> int:
    return next(x for x in range(W) if matte.getpixel((x, y))[0] > 128)


@pytest.mark.ffmpeg
def test_end_to_end_colour_background_is_frame_aligned(tmp_path):
    src, matte = _moving_subject(tmp_path)
    out = bgm.replace(src, tmp_path / "out.mov", "#2050a0", matte_file=matte, grain=0, wrap=0,
                      feather=1)  # fmt: skip
    info = probe(out, count_frames=True)
    assert (info.width, info.height, info.frames) == (W, H, 12)
    mattes, frames = _frames_rgb(matte), _frames_rgb(out)
    edges = [_left_edge(m) for m in mattes]
    assert len(set(edges)) == 12  # the square really moves (8 px per frame)
    for i, (im, x0) in enumerate(zip(frames, edges, strict=True)):
        # both edges of the square are subject: a one-frame lag of source vs matte (either way)
        # would put curtain or background there
        assert _close(im.getpixel((x0 + 4, 90)), (208, 128, 48)), i
        assert _close(im.getpixel((x0 + 76, 90)), (208, 128, 48)), i
        assert _close(im.getpixel((x0 - 6, 90)), (32, 80, 160)), i  # new background right behind
        assert _close(im.getpixel((x0 + 86, 90)), (32, 80, 160)), i
        assert _close(im.getpixel((300, 170)), (32, 80, 160)), i


@pytest.mark.ffmpeg
def test_end_to_end_keep_glows_behind_and_leaves_the_subject(tmp_path):
    src, matte = _moving_subject(tmp_path, 4)
    out = bgm.replace(src, tmp_path / "keep.mov", "keep:#ffffff:1", matte_file=matte)
    im = _frames_rgb(out)[2]
    x0 = _left_edge(_frames_rgb(matte)[2])
    assert _close(im.getpixel((x0 + 40, 90)), (208, 128, 48))  # subject untouched
    near, far = im.getpixel((x0 + 86, 90)), im.getpixel((310, 5))
    assert sum(near) > sum(far) + 60  # glow next to the subject
    assert _close(far, (20, 20, 20), 8)  # the curtain stays as it was far away


@pytest.mark.ffmpeg
def test_end_to_end_studio_and_clip_backgrounds(tmp_path):
    src, matte = _moving_subject(tmp_path, 6)
    studio = _frames_rgb(bgm.replace(src, tmp_path / "s.mov", "studio", matte_file=matte))[3]
    corner, centre = sum(studio.getpixel((2, 2))), sum(studio.getpixel((200, 40)))
    assert centre > corner + 30  # a light pool, darker corners
    clip = tmp_path / "clip.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25", "-frames:v", "10",
            "-pix_fmt", "yuv420p", clip])  # fmt: skip
    out = bgm.replace(src, tmp_path / "c.mov", f"{clip}@0.1", matte_file=matte, blur=4)
    assert probe(out, count_frames=True).frames == 6


# --------------------------------------------------------------------------- real Vision
@pytest.mark.ffmpeg
@pytest.mark.skipif(not bgm.available(), reason="macOS + swiftc only")
def test_vision_matte_is_one_frame_per_source_frame(tmp_path):
    img = Image.new("RGB", (640, 360), (20, 20, 22))
    from PIL import ImageDraw

    d = ImageDraw.Draw(img)
    d.ellipse((270, 60, 370, 180), fill=(170, 120, 95))  # head
    d.rectangle((220, 170, 420, 360), fill=(70, 70, 72))  # body
    still = tmp_path / "p.png"
    img.save(still)
    src = tmp_path / "p.mkv"
    ffmpeg(["-y", "-loop", "1", "-framerate", "30000/1001", "-i", still, "-frames:v", "8",
            "-c:v", "ffv1", src])  # fmt: skip
    m = bgm.matte(src, tmp_path / "m.mkv", size=320)
    info = probe(m, count_frames=True)
    assert (info.width, info.height, info.frames) == (320, 180, 8)


# A real talking-head take (person on camera from 15 s), given by path: VLOGKIT_TEST_TALK=/path/clip.mp4
REAL = Path(os.environ.get("VLOGKIT_TEST_TALK") or "/nonexistent")


@pytest.mark.ffmpeg
@pytest.mark.skipif(
    not (bgm.available() and REAL.exists()), reason="needs VLOGKIT_TEST_TALK + Vision"
)
def test_vision_finds_the_talking_head(tmp_path):
    m = bgm.matte(REAL, tmp_path / "m.mkv", start=15, duration=0.5)
    raw = tmp_path / "m.raw"
    ffmpeg(["-y", "-i", m, "-vf", "scale=192:108", "-f", "rawvideo", "-pix_fmt", "gray", raw])
    data = raw.read_bytes()
    n = 192 * 108
    assert len(data) // n == 15
    cover = sum(v > 128 for v in data[:n]) / n
    assert 0.08 < cover < 0.6  # a person, not the whole curtain

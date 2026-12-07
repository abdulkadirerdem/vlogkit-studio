"""Real ffmpeg runs on tiny synthetic clips (testsrc): catches filter-graph regressions fast."""

import re
from fractions import Fraction

import pytest

from vlogkit.analysis.letterbox import Box, active_area
from vlogkit.analysis.luma import luma_curve
from vlogkit.audio.loudness import normalize
from vlogkit.audio.mix import AudioGraph
from vlogkit.export.encode import YOUTUBE_SHORTS, compose
from vlogkit.ff import ffmpeg, probe
from vlogkit.video import reframe
from vlogkit.video.expr import piecewise
from vlogkit.video.grade import INDOOR_WARM, mono_look
from vlogkit.video.graph import SEGMENT_TAIL, concat, render_intermediate
from vlogkit.video.zoom import Focus, Zoom, zoom_crop

pytestmark = pytest.mark.ffmpeg


@pytest.fixture
def clip(tmp_path):
    p = tmp_path / "src.mp4"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=1080x1920:r=30000/1001:d=2",
            "-pix_fmt",
            "yuv420p",
            p,
        ]
    )
    return p


def test_zoom_snap_does_not_nan(clip, tmp_path):
    # regression for the 0*exp(inf) NaN crash: window far from t=0 with a steep exponent
    z = Zoom().punch(0.5, 1.5, 0.12).snap(1.6, 1.9, 0.4)
    f = Focus().offset(1.6, 1.9, dfy=-0.17).shake(1.6, 1.8)
    grade = INDOOR_WARM.but(extra=mono_look(0.2, 0.8))
    out = render_intermediate(
        [["-i", clip]],
        f"[0:v]{grade.filter()},{zoom_crop(z, f)},{SEGMENT_TAIL}[v]",
        tmp_path / "z.mov",
    )
    info = probe(out, count_frames=True)
    assert (info.width, info.height) == (1080, 1920)
    assert info.frames == 60


def test_concat_keeps_every_frame(clip, tmp_path):
    # regression: an `fps` filter after concat dropped a frame at a segment boundary
    fc = ";".join(
        [
            f"[0:v]trim=start_frame=0:end_frame=17,setpts=PTS-STARTPTS,{SEGMENT_TAIL}[a]",
            f"[1:v]trim=start_frame=5:end_frame=48,setpts=PTS-STARTPTS,{SEGMENT_TAIL}[b]",
            concat(["a", "b"], tail_black=7),
        ]
    )
    out = render_intermediate([["-i", clip], ["-i", clip]], fc, tmp_path / "c.mov")
    assert probe(out, count_frames=True).frames == 17 + 43 + 7


@pytest.fixture
def boxed(tmp_path):
    """A 16:9 picture letterboxed on a 9:16 canvas (like a re-exported phone edit)."""
    p = tmp_path / "boxed.mp4"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=464x262:r=30:d=2",
            "-vf",
            "pad=464:832:0:286:black",
            "-pix_fmt",
            "yuv420p",
            p,
        ]
    )
    return p


def test_letterbox_active_area_and_luma(boxed):
    box = active_area(boxed)
    assert (box.w, box.x) == (464, 0)
    assert 282 <= box.y <= 288 and 258 <= box.h <= 266
    whole = luma_curve(boxed, fps=2)
    inside = luma_curve(boxed, fps=2, crop=box.inset(2).crop())
    assert inside[0][1] > whole[0][1] * 2  # the bars made the shot look dim


def test_unletterbox_to_landscape_with_big_piecewise_grade(boxed, tmp_path):
    keys = [(i * 0.01, (i % 5) * 0.05) for i in range(300)]  # >100 terms: flat sums fail
    grade = INDOOR_WARM.but(gamma=f"(1+{piecewise(keys)})")
    fc = (
        f"[0:v]{reframe.cfr(Fraction(30))},{reframe.crop(Box(464, 262, 0, 286))},"
        f"{reframe.upscale(1920, 1080)},{grade.filter()},{SEGMENT_TAIL}[v]"
    )
    out = render_intermediate([["-i", boxed]], fc, tmp_path / "u.mov")
    info = probe(out, count_frames=True)
    assert (info.width, info.height, info.frames) == (1920, 1080, 60)


def test_compose_keeps_the_last_frame(tmp_path):
    # 9 frames @ 29.97 = 0.3003 s = 14414.4 samples: audio cut to 14414 made -shortest drop the
    # last frame (same as 1719 frames = 57.3573 s in a real project)
    n = 9
    base = tmp_path / "base.mov"
    render_intermediate(
        [["-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=1"]],
        f"[0:v]trim=end_frame={n},{SEGMENT_TAIL}[v]",
        base,
    )
    g = AudioGraph(float(Fraction(n) / Fraction(30000, 1001)))
    g.chain("sine=f=440:d=1:r=48000,aformat=channel_layouts=stereo", "s")
    audio = tmp_path / "audio.wav"
    normalize(g, audio, verbose=False)
    out = compose(base, None, audio, tmp_path / "out.mp4")
    assert probe(out, count_frames=True).frames == n


def test_youtube_shorts_preset_follows_the_upload_recommendations(tmp_path):
    # closed GOP of half the frame rate (15), 2 consecutive B-frames, AAC 384 kbps
    n = 45
    base = tmp_path / "base.mov"
    render_intermediate(
        [["-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=2"]],
        f"[0:v]trim=end_frame={n},{SEGMENT_TAIL}[v]",
        base,
    )
    g = AudioGraph(float(Fraction(n) / Fraction(30000, 1001)))
    g.chain("sine=f=440:d=2:r=48000,aformat=channel_layouts=stereo", "s")
    audio = tmp_path / "audio.wav"
    normalize(g, audio, verbose=False)
    out = compose(base, None, audio, tmp_path / "yt.mp4", YOUTUBE_SHORTS)
    r = ffmpeg(
        ["-i", out, "-vf", "showinfo", "-an", "-f", "null", "-"], loglevel="info", capture=True
    )
    keys = [int(n) for n, k in re.findall(r"\bn:\s*(\d+).*?iskey:(\d)", r.stderr) if k == "1"]
    assert keys == [0, 15, 30]
    x264 = out.read_bytes()  # x264 writes its settings into the stream (SEI)
    assert b" bframes=2 " in x264 and b" keyint=15 " in x264 and b" open_gop=0 " in x264
    assert probe(out, count_frames=True).frames == n


def test_normalize_leaves_true_peak_headroom_for_the_encode(tmp_path):
    # short 12 kHz bursts sampled at 45 degrees: a 48 kHz limiter holds the samples, the true
    # peak between them reached +0.6 dBTP; the AAC encode adds ~0.5 dB on top (rize-1_EDIT_4
    # came out at -0.6 dBTP)
    g = AudioGraph(3.0)
    g.chain(
        "aevalsrc='0.15*sin(2*PI*220*t)+1.0*sin(2*PI*12000*t+PI/4)*lt(mod(t\\,0.5)\\,0.01)'"
        ":s=48000:d=3,aformat=channel_layouts=stereo",
        "bursts",
    )
    got = normalize(g, tmp_path / "audio.wav", verbose=False)
    assert got.true_peak <= -1.5
    assert abs(got.integrated - -14.0) < 0.3


def _bar_x(png, w):
    from PIL import Image

    im = Image.open(png).convert("L")
    dark = [x for x in range(w) if im.getpixel((x, im.height // 2)) < 100]
    return (min(dark) + max(dark)) / 2 / w


@pytest.mark.parametrize(("fx", "z"), [(0.5, 1.3), (0.5, 1.12), (0.62, 1.3)])
def test_zoom_crop_stays_on_its_focus_when_the_zoom_changes(tmp_path, fx, z):
    # regression: crop clamps x with the frame size it saw at configure time (zoom 1), so a zoom
    # that grew later stayed glued to the left edge (a centred bar ended up at 0.65 of the frame)
    w, h = 640, 360
    src = (f"color=c=white:s={w}x{h}:r=30:d=2,"
           f"drawbox=x={round(fx * w) - 5}:y=0:w=10:h={h}:color=black:t=fill")  # fmt: skip
    zoom = Zoom().push(0.0, 0.9, 0.04).snap(0.95, 2.0, z - 1, speed=400.0)
    vf = f"{src},{zoom_crop(zoom, Focus(fx=[str(fx)], fy=['0.5']), w, h)}"
    ffmpeg(["-y", "-f", "lavfi", "-i", vf, "-frames:v", "60", tmp_path / "z_%02d.png"])
    if fx == 0.5:  # a centred focus stays centred through the push and the punch-in
        assert abs(_bar_x(tmp_path / "z_10.png", w) - 0.5) < 0.01
        assert abs(_bar_x(tmp_path / "z_45.png", w) - 0.5) < 0.01
    else:  # off-centre focus: centred as far as the frame allows (crop x clipped at the edge)
        sw = 2 * int(w / 2 * z)
        expect = (fx * sw - min(fx * sw - w / 2, sw - w)) / w
        assert abs(_bar_x(tmp_path / "z_45.png", w) - expect) < 0.01

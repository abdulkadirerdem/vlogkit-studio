from fractions import Fraction

import pytest
from PIL import Image

from vlogkit.ff import ffmpeg
from vlogkit.video.pip import Pip, pip_assets, pip_graph, pip_inputs

FPS = Fraction(30)


def test_assets_are_rounded(tmp_path):
    p = Pip(0, 1, 10, 10, 200, 120, (400, 240, 0, 0), radius=30, shadow=10)
    mask, shadow = pip_assets(tmp_path, p)
    m = Image.open(mask)
    assert m.size == (200, 120)
    assert m.getpixel((0, 0)) == 0 and m.getpixel((100, 60)) == 255  # corner cut, centre solid
    assert Image.open(shadow).size == (240, 160)


@pytest.mark.ffmpeg
def test_window_shows_only_in_its_time(tmp_path):
    base = tmp_path / "base.mov"
    ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=red:s=640x360:r=30:d=2", "-c:v", "prores_ks",
            "-pix_fmt", "yuv422p10le", base])  # fmt: skip
    talk = tmp_path / "talk.mov"
    ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=blue:s=640x360:r=30:d=2", "-c:v", "prores_ks",
            "-pix_fmt", "yuv422p10le", talk])  # fmt: skip
    p = Pip(0.5, 1.0, 40, 40, 320, 180, (640, 360, 0, 0), fade=0.1, radius=40, shadow=0)
    mask, shadow = pip_assets(tmp_path, p)
    inputs = [["-i", base], ["-i", talk], *pip_inputs(mask, shadow, p, FPS)]
    graph = pip_graph(p, "0:v", "v", video=1, mask=2, shadow=3, fps=FPS)
    out = tmp_path / "out.mov"
    args = ["-y"]
    for g in inputs:
        args += g
    ffmpeg([*args, "-filter_complex", graph, "-map", "[v]", "-c:v", "prores_ks",
            "-pix_fmt", "yuv422p10le", out])  # fmt: skip

    def px(t: float, xy: tuple[int, int]) -> tuple[int, int, int]:
        f = tmp_path / f"f_{t}.png"
        ffmpeg(["-y", "-ss", str(t), "-i", out, "-frames:v", "1", f])
        return Image.open(f).convert("RGB").getpixel(xy)

    centre = (40 + 160, 40 + 90)
    assert px(0.2, centre)[0] > 200  # before: red base
    r, _, b = px(1.0, centre)
    assert b > 200 and r < 60  # during: the blue window
    assert px(1.0, (41, 41))[0] > 200  # its rounded corner lets the base show
    assert px(1.8, centre)[0] > 200  # after: red again


def test_graph_takes_source_filters_and_one_sided_fades():
    p = Pip(2.0, 3.0, 0, 0, 320, 180, (640, 360, 0, 0), fade=0.4, fade_out=0, vf="eq=gamma=1.4")
    g = pip_graph(p, "b", "o", video=1, mask=2, shadow=3)
    assert "setpts=PTS-STARTPTS,eq=gamma=1.4,crop=640:360:0:0" in g
    assert "fade=t=in:st=0:d=0.4:alpha=1" in g and "fade=t=out" not in g

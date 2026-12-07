"""Stitching a scrolled screen recording back into one page, and the camera move over it."""

import pytest
from PIL import Image

from vlogkit.ff import ffmpeg
from vlogkit.video.pagescroll import Column, Key, frame, move, stitch, window

pytestmark = pytest.mark.ffmpeg

SHIFTS = [0, 9, 23, 41, 41, 17, 4, 0, 0]  # per-frame scroll of the fake recording


def _page(w: int = 160, h: int = 520) -> Image.Image:
    """Rows with distinctive, non-repeating brightness, like text lines: one best match per shift.

    Deliberately not periodic: a repeating pattern (every 7th row black) makes several shifts score
    the same, which is the ambiguity `stitch` resolves with the page -- not something a fixture
    should hand it for free.
    """
    im = Image.new("RGB", (w, h), "white")
    px = im.load()
    seed = 12345
    for y in range(h):
        seed = (seed * 1103515245 + 12345) % (1 << 31)
        v = seed % 240
        for x in range(w):
            px[x, y] = (v, (v + x) % 256, 255 - v)
    return im


def _recording(tmp_path, page: Image.Image, column: Column):
    """A lossless clip that scrolls `page` by SHIFTS, with chrome drawn around the column."""
    frames = tmp_path / "src"
    frames.mkdir()
    off = 0
    for i, s in enumerate(SHIFTS):
        off += s
        shot = Image.new("RGB", (column.x + column.w + 11, column.y + column.h + 13), "red")
        shot.paste(page.crop((0, off, column.w, off + column.h)), (column.x, column.y))
        shot.save(frames / f"{i:03d}.png")
    clip = tmp_path / "scroll.mkv"
    ffmpeg(["-y", "-framerate", "10", "-i", str(frames / "%03d.png"), "-c:v", "ffv1", clip])
    return clip


def test_stitch_rebuilds_the_page_from_the_scroll(tmp_path):
    page, column = _page(), Column(x=12, y=8, w=160, h=200)
    clip = _recording(tmp_path, page, column)

    got = stitch(clip, tmp_path / "page.png", column, max_shift=60)

    assert got.offsets == [sum(SHIFTS[: i + 1]) for i in range(len(SHIFTS))]
    assert (got.width, got.height) == (column.w, sum(SHIFTS) + column.h)
    assert got.worst_match < 1.0  # kayıpsız kaynakta satırlar birebir oturur
    rebuilt = Image.open(got.path).convert("RGB")
    assert rebuilt.tobytes() == page.crop((0, 0, column.w, rebuilt.height)).tobytes()


def test_window_eases_and_zooms_geometrically():
    keys = [Key(0, 100, 100, 400), Key(2, 200, 300, 100, "linear")]
    assert window(keys, -1) == (100, 100, 400)
    assert window(keys, 5) == (200, 300, 100)
    cx, cy, w = window(keys, 1.0)
    assert (cx, cy) == (150, 200)
    assert w == pytest.approx(200)  # 400 -> 100'ün ortası geometrik: 200, 250 değil
    smooth = [Key(0, 0, 0, 10), Key(1, 100, 0, 10)]
    assert window(smooth, 0.1)[0] < 10  # yumuşak giriş: ilk %10'da yolun %10'undan azı
    assert window(smooth, 0.5)[0] == pytest.approx(50)


def test_frame_stays_inside_the_page():
    page = _page(160, 520)
    im = frame(page, cx=0, cy=0, w=80, size=(40, 80))
    assert im.size == (40, 80)
    assert im.tobytes() == page.resize((40, 80), Image.LANCZOS, box=(0, 0, 80, 160)).tobytes()
    low = frame(page, cx=1000, cy=1000, w=80, size=(40, 80))
    assert low.tobytes() == page.resize((40, 80), Image.LANCZOS, box=(80, 360, 160, 520)).tobytes()


def test_move_writes_every_frame(tmp_path):
    from vlogkit.ff import probe

    _page().save(tmp_path / "page.png")
    out = move(
        tmp_path / "page.png",
        [Key(0, 80, 100, 160), Key(1, 80, 400, 80)],
        tmp_path / "move.mov",
        size=(64, 114),
        fps=10,
        filters="eq=saturation=0.7",
    )
    info = probe(out, count_frames=True)
    assert (info.width, info.height) == (64, 114)
    assert info.frames == 10

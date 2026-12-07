"""Bit-depth-independent brightness measurements on lossless synthetic footage."""

import pytest

from vlogkit.analysis.luma import dark_spans, luma_curve
from vlogkit.ff import ffmpeg

pytestmark = pytest.mark.ffmpeg


@pytest.mark.parametrize("bits", [8, 10, 12, 16])
@pytest.mark.parametrize("level", [32, 96, 200])
def test_luma_has_8bit_reference_scale(tmp_path, bits, level):
    fmt = "yuv444p" if bits == 8 else f"yuv444p{bits}le"
    scale = 2 ** (bits - 8)
    clip = tmp_path / "levels.mkv"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=64x48:r=4:d=1,format={fmt},"
            f"geq=lum={level * scale}:cb={128 * scale}:cr={128 * scale}",
            "-c:v",
            "ffv1",
            clip,
        ]
    )
    curve = luma_curve(clip)
    assert [t for t, _ in curve] == [0, 0.25, 0.5, 0.75]
    assert [y for _, y in curve] == pytest.approx([level] * 4, abs=0.5)
    assert dark_spans(curve) == ([(0, 1)] if level < 45 else [])


@pytest.mark.parametrize("bits", [8, 10])
def test_crop_is_measured_before_dark_detection(tmp_path, bits):
    fmt = "yuv444p" if bits == 8 else "yuv444p10le"
    scale = 2 ** (bits - 8)
    clip = tmp_path / "boxed.mkv"
    ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=64x64:r=4:d=1,format={fmt},"
            f"geq=lum='if(between(Y,24,39),{96 * scale},{16 * scale})':"
            f"cb={128 * scale}:cr={128 * scale}",
            "-c:v",
            "ffv1",
            clip,
        ]
    )
    assert dark_spans(luma_curve(clip)) == [(0, 1)]
    curve = luma_curve(clip, fps=2, crop="crop=64:16:0:24")
    assert [y for _, y in curve] == pytest.approx([96, 96], abs=0.5)
    assert dark_spans(curve) == []

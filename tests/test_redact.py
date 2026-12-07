"""video.redact: linking detections into tracks, the mask windows and the filter graph, a
synthetic blur / spotlight render (tracks given, no Vision), and real Vision runs when this Mac
has them."""

import math
import os
import re
import statistics
from fractions import Fraction
from pathlib import Path

import pytest

from vlogkit.ff import ffmpeg, probe
from vlogkit.video import redact
from vlogkit.video.expr import piecewise_at
from vlogkit.video.redact import Plan, Track

FPS = 30
W, H = 320, 180


# --------------------------------------------------------------------------- tracks
def _face(cx: float, cy: float, s: float = 0.1) -> tuple[float, float, float, float]:
    return (cx - s / 2, cy - s / 2, s, s)


def test_link_follows_two_faces_bridges_a_gap_and_drops_a_flicker():
    samples = []
    for i in range(10):
        t = i / 8
        boxes = [_face(0.2 + 0.03 * i, 0.3), _face(0.8 - 0.03 * i, 0.7)]
        if i == 4:
            boxes = boxes[1:]  # A missed once
        if i == 6:
            boxes.append(_face(0.5, 0.05, 0.04))  # a one-sample false detection
        samples.append((t, boxes))
    tracks = redact.link(samples, max_gap=0.5)
    assert len(tracks) == 2
    a, b = sorted(tracks, key=lambda tr: tr.keys[0][1][1])
    assert len(a.keys) == 9 and len(b.keys) == 10
    assert a.kind == "face"
    # the gap is bridged: linear between the neighbours
    mid = a.at(4 / 8)
    assert mid is not None and redact._centre(mid)[0] == pytest.approx(0.2 + 0.03 * 4)
    assert redact._centre(b.keys[-1][1])[0] == pytest.approx(0.8 - 0.27)


def test_link_closes_a_track_after_max_gap_and_rejects_a_size_jump():
    samples = [(i / 8, [_face(0.5, 0.5)]) for i in range(4)]
    samples += [(1.5 + i / 8, [_face(0.5, 0.5)]) for i in range(3)]  # back after ~1.1 s
    assert len(redact.link(samples, max_gap=0.5)) == 2
    jump = [(0, [_face(0.5, 0.5, 0.1)]), (0.125, [_face(0.5, 0.5, 0.1)]),
            (0.25, [_face(0.5, 0.5, 0.25)]), (0.375, [_face(0.5, 0.5, 0.25)])]  # fmt: skip
    assert len(redact.link(jump)) == 2  # 2.5x bigger in one step: someone else


def test_merge_boxes_keeps_one_box_per_face():
    face = (0.40, 0.40, 0.10, 0.10)
    twin = (0.405, 0.398, 0.098, 0.101)  # the same face from an overlapping tile
    half = (0.40, 0.40, 0.05, 0.10)  # cut at a tile edge
    other = (0.60, 0.40, 0.10, 0.10)
    near = (0.49, 0.40, 0.10, 0.10)  # a neighbour overlapping a little
    assert redact.merge_boxes([twin, half, face, other, near]) == [face, other, near]  # larger wins


def test_track_at_interpolates_and_holds():
    tr = Track([(1.0, (0.1, 0.1, 0.2, 0.2)), (2.0, (0.3, 0.5, 0.2, 0.2))], hold=0.25)
    assert tr.at(1.5) == pytest.approx((0.2, 0.3, 0.2, 0.2))
    assert tr.at(0.8) == (0.1, 0.1, 0.2, 0.2) and tr.at(2.2) == (0.3, 0.5, 0.2, 0.2)
    assert tr.at(0.7) is None and tr.at(2.3) is None
    back = Track.from_json(tr.to_json())
    assert back.keys == tr.keys and back.hold == 0.25 and back.kind == "object"


def test_pad_box_grows_more_on_top():
    x, y, w, h = redact.pad_box((0.4, 0.4, 0.1, 0.1), 0.3)
    assert (x, w) == pytest.approx((0.37, 0.16))
    assert y == pytest.approx(0.4 - 0.045) and y + h == pytest.approx(0.53)


def test_split_main_keeps_the_vlogger_and_its_fragments():
    me1 = Track([(i / 8, _face(0.5, 0.45, 0.3)) for i in range(8)], "face")
    me2 = Track([(1.6 + i / 8, _face(0.52, 0.45, 0.3)) for i in range(8)], "face")  # found again
    friend = Track([(i / 8, _face(0.85, 0.5, 0.2)) for i in range(20)], "face")
    stranger = Track([(i / 8, _face(0.2, 0.3, 0.05)) for i in range(16)], "face")
    main, rest = redact.split_main([friend, me1, stranger, me2])
    assert main == [me1, me2] and rest == [friend, stranger]
    assert redact.split_main([stranger]) == ([], [stranger])  # nobody big enough to be you
    # with the scanned span: you are on screen most of it, a stranger passing close is not
    assert redact.split_main([friend, me1, stranger, me2], span=2.5)[0] == [me1, me2]
    passer = Track([(i / 8, _face(0.5, 0.5, 0.25)) for i in range(8)], "face")  # 1 s, close
    assert redact.split_main([passer, stranger], span=5.0) == ([], [passer, stranger])
    assert redact.split_main([passer, stranger])[0] == [passer]  # size alone would spare it


# --------------------------------------------------------------------------- windows + graph
def test_windows_follow_the_path_and_split_when_the_size_changes():
    keys = [(10 + i / 8, (0.1 + 0.05 * i, 0.2, 0.1, 0.1)) for i in range(8)]
    keys += [(11 + i / 8, (0.5, 0.2, 0.2, 0.2)) for i in range(4)]  # twice as big
    tr = Track(keys, "face", hold=0.125)
    wins = redact.windows(tr, (960, 540), start=10, smooth=0)
    assert len(wins) == 2
    a, b = wins
    assert a.t0 == pytest.approx(-0.125) and a.t1 == pytest.approx(1.0) == b.t0
    assert b.t1 == pytest.approx(1.375 + 0.125)
    assert (a.w, a.h) == pytest.approx((96, 54)) and (b.w, b.h) == pytest.approx((192, 108))
    xs = [(t, x) for t, x, _ in a.path]
    for t, box in keys[:8]:  # the centre is where the box was, at every sample time
        assert piecewise_at(xs, t - 10) == pytest.approx((box[0] + 0.05) * 960, abs=0.5)
    assert len(a.path) == 3  # a straight run + the glide into the next piece: corners only


def test_windows_skip_tracks_outside_the_range():
    tr = Track([(1.0, (0.1, 0.1, 0.1, 0.1)), (2.0, (0.1, 0.1, 0.1, 0.1))])
    assert redact.windows(tr, (960, 540), start=5, end=8) == []
    assert len(redact.windows(tr, (960, 540), start=1.5, end=8)) == 1


def test_smooth_and_simplify():
    jitter = [(i / 8, (0.5 + (0.01 if i % 2 else -0.01), 0.5, 0.1, 0.1)) for i in range(9)]
    calm = redact._smooth(jitter, 0.25)
    assert max(abs(b[0] - 0.5) for _, b in calm[1:-1]) < 0.005
    path = [(float(t), float(t), 0.0) for t in range(5)] + [(5.0, 4.0, 3.0), (6.0, 4.0, 6.0)]
    assert redact._simplify(path, 0.1) == [path[0], path[4], path[6]]


def _split_unquoted(text: str, sep: str) -> list[str]:
    parts, cur, quoted = [], "", False
    for ch in text:
        if ch == "'":
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    assert not quoted, "unbalanced quote"
    return [*parts, cur]


ALLOWED = {"format", "split", "scale", "gblur", "lutyuv", "color", "trim", "geq", "loop",
           "overlay", "extractplanes", "mergeplanes", "maskedmerge"}  # fmt: skip


def _plan(mode: str, env=()) -> Plan:
    keys = [(i / 8, (0.1 + 0.02 * i, 0.3, 0.1, 0.15)) for i in range(40)]
    wins = tuple(redact.windows(Track(keys, "face", hold=0.125), (960, 540)))
    return Plan(3840, 2160, (960, 540), "30000/1001", mode, wins, 30 if mode == "blur" else 0.5,
                0.2, env)  # fmt: skip


@pytest.mark.parametrize("mode", ["blur", "spotlight"])
def test_graph_quotes_every_expression(mode):
    g = redact.build_graph(_plan(mode, ((0, 0.0), (0.4, 1.0)) if mode == "spotlight" else ()))
    for chain in _split_unquoted(g, ";"):
        body = re.sub(r"^(\[[^\]]+\])*", "", chain)
        for f in _split_unquoted(body, ","):
            name = re.match(r"[a-z0-9_]+", f).group(0)
            assert name in ALLOWED, f  # an unquoted comma would leave a bogus "filter" here
    assert g.endswith("maskedmerge,format=yuv422p10le[v]")
    assert "eq=" not in g.replace("geq=", "") and "drawbox" not in g  # 8-bit filters (pitfall 21)
    assert g.count("shortest=1") == g.count("overlay=")  # looping sprites never outlive the source
    if mode == "spotlight":
        geq = re.search(r"geq=lum='1023[^']*'", g).group(0)
        assert "T" in geq and not re.search(r"(?<![A-Za-z_])t(?![A-Za-z_(])", geq)  # geq's time
        assert "[fx][src][alpha]maskedmerge" in g
    else:
        assert "[src][fx][alpha]maskedmerge" in g and "gblur=sigma=7.50" in g


def test_envelope_fades_inside_the_range_only():
    assert redact.envelope([(0, 10)], 10) == []  # on the whole time
    keys = redact.envelope([(2, 5)], 10, ramp=0.4)
    assert keys == [(2, 0.0), (2.4, 1.0), (5, 1.0), (5.4, 0.0)]
    assert redact.envelope([(0, 5)], 10)[0] == (0, 1.0)  # starts lit at the range start
    assert len(redact.envelope([(1, 3), (3.5, 6)], 10, ramp=0.4)) == 4  # close spans merge


def test_parse_box():
    assert redact.parse_box("0.1,0.2,0.3,0.4@12.5") == ((0.1, 0.2, 0.3, 0.4), 12.5)
    assert redact.parse_box(" .5,.5,.1,.1 @ 1:02.5 ")[1] == 62.5
    for bad in ["0.1,0.2,0.3@1", "0.1,0.2,0.3,0.4", "a,b,c,d@1", "0.9,0.2,0.3,0.4@1", "0,0,0,1@2"]:
        with pytest.raises(ValueError):
            redact.parse_box(bad)


# --------------------------------------------------------------------------- ffmpeg
SIDE, X0, Y0, STEP = 48, 40, 60, 5  # the square: size, start, px per frame (right)


def _square_source(path: Path, frames: int = 24) -> Path:
    """A fine grey checker (texture everywhere, so 'unchanged' means something) with a
    high-contrast checker square moving right STEP px per frame."""
    ffmpeg(["-y", "-f", "lavfi", "-i", f"color=gray:s={W}x{H}:r={FPS}", "-f", "lavfi", "-i",
            f"color=gray:s={SIDE}x{SIDE}:r={FPS}", "-filter_complex",
            "[0]format=yuv444p,geq=lum='96+64*mod(floor(X/3)+floor(Y/3),2)':cb=128:cr=128[bg];"
            "[1]format=yuv444p,geq=lum='16+220*mod(floor(X/6)+floor(Y/6),2)':cb=128:cr=128[sq];"
            f"[bg][sq]overlay=x='{X0}+{STEP}*n':y={Y0}", "-frames:v", str(frames),
            "-c:v", "ffv1", path])  # fmt: skip
    return path


def _square_track(frames: int) -> Track:
    keys = [(n / FPS, ((X0 + STEP * n) / W, Y0 / H, SIDE / W, SIDE / H)) for n in range(frames)]
    return Track(keys, "object", hold=0.5 / FPS)


def _luma(path: Path) -> list[bytes]:
    raw = path.with_suffix(".gray")
    ffmpeg(["-y", "-i", path, "-f", "rawvideo", "-pix_fmt", "gray", raw])
    data = raw.read_bytes()
    return [data[i : i + W * H] for i in range(0, len(data), W * H)]


def _region(frame: bytes, x: int, y: int, w: int, h: int) -> list[int]:
    return [frame[(y + j) * W + x + i] for j in range(h) for i in range(w)]


@pytest.mark.ffmpeg
def test_blur_follows_a_moving_square(tmp_path):
    src = _square_source(tmp_path / "src.mkv")
    out = redact.render(src, tmp_path / "out.mov", [_square_track(24)])
    info = probe(out, count_frames=True)
    assert (info.width, info.height, info.frames) == (W, H, 24)
    before, after = _luma(src), _luma(out)
    for n in (0, 7, 15, 23):
        x = X0 + STEP * n
        inside = (x + 8, Y0 + 8, SIDE - 16, SIDE - 16)
        sd_src = statistics.pstdev(_region(before[n], *inside))
        sd_out = statistics.pstdev(_region(after[n], *inside))
        assert sd_src > 80 and sd_out < sd_src / 4, n  # the square's checker is gone
        far = (x + SIDE + 40, Y0, 30, 30) if x + SIDE + 70 < W else (x - 70, Y0, 30, 30)
        diff = [abs(a - b) for a, b in zip(_region(before[n], *far), _region(after[n], *far),
                                           strict=True)]  # fmt: skip
        assert statistics.mean(diff) < 2 and max(diff) < 8, n  # untouched away from it
        top = _region(before[n], x, Y0 - 50, SIDE, 20), _region(after[n], x, Y0 - 50, SIDE, 20)
        assert statistics.mean(abs(a - b) for a, b in zip(*top, strict=True)) < 2, n


@pytest.mark.ffmpeg
def test_spotlight_darkens_outside_and_fades_with_the_track(tmp_path):
    src = tmp_path / "flat.mkv"
    ffmpeg(["-y", "-f", "lavfi", "-i", f"color=0xb4b4b4:s={W}x{H}:r={FPS}", "-frames:v", "45",
            "-c:v", "ffv1", "-pix_fmt", "yuv444p", src])  # fmt: skip
    box = (0.4, 0.3, 0.2, 0.3)
    tr = Track([(0.5, box), (1.0, box)], "object")  # lit 0.5-1.0 s of a 1.5 s clip
    out = redact.render(src, tmp_path / "spot.mov", [tr], "spotlight", strength=0.5)
    frames = _luma(out)
    centre = lambda f: f[int(0.45 * H) * W + W // 2]  # noqa: E731
    corner = lambda f: f[5 * W + 5]  # noqa: E731
    base = centre(_luma(src)[0])
    assert abs(corner(frames[3]) - base) <= 2  # before the track: untouched
    lit = frames[27]  # 0.9 s: fully on
    assert abs(centre(lit) - base) <= 2
    assert corner(lit) < base * 0.62  # outside: about half as bright (above video black)
    assert base * 0.62 < corner(frames[36]) < base - 3  # 1.2 s: fading out
    assert abs(corner(frames[44]) - base) <= 2  # gone


@pytest.mark.ffmpeg
@pytest.mark.parametrize("rate", ["8/1", "30000/1001"])
def test_samples_are_the_frames_on_screen(tmp_path, rate):
    """Sample k of a scan = the frame on screen at start + k/rate (not ~0.05 s later, which is
    what ffmpeg's default fps rounding gives at 8/s: boxes then trail a panning crowd)."""
    num = tmp_path / "num.mkv"  # frame N has luma 2N, lossless
    ffmpeg(["-y", "-f", "lavfi", "-i", "color=black:s=16x16:r=30000/1001", "-vf",
            "format=gray,geq=lum='2*N'", "-frames:v", "120", "-c:v", "ffv1", num])  # fmt: skip
    raw = tmp_path / "s.gray"
    ffmpeg(["-y", "-ss", "1.000", "-t", "2.000", "-i", num, "-vf",
            f"{redact.sample_filter(rate)},format=gray", "-f", "rawvideo", raw])  # fmt: skip
    data = raw.read_bytes()
    got = [data[i * 256 + 136] // 2 for i in range(len(data) // 256)]
    step = 1 / Fraction(rate)
    fps = Fraction(30000, 1001)
    want = [max(30, math.floor((1 + k * step) * fps)) for k in range(len(got))]  # 29 < the seek
    assert len(got) >= 16 and got == want


# --------------------------------------------------------------------------- real Vision
def _moving_pattern(path: Path, frames: int, gone_at: int | None = None) -> Path:
    """A testsrc2 square (distinct texture) moving across a plain background, 640x360."""
    enable = f":enable='lt(n,{gone_at})'" if gone_at else ""
    ffmpeg(["-y", "-f", "lavfi", "-i", "color=0x406080:s=640x360:r=30", "-f", "lavfi", "-i",
            "testsrc2=s=80x80:r=30", "-filter_complex",
            f"[0][1]overlay=x='60+6*n':y='100+2*n'{enable}", "-frames:v", str(frames),
            "-c:v", "ffv1", path])  # fmt: skip
    return path


@pytest.mark.ffmpeg
@pytest.mark.skipif(not redact.available(), reason="macOS + swiftc only")
def test_vision_follows_a_moving_square_and_says_when_it_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(redact, "CACHE_DIR", tmp_path / "cache")
    src = _moving_pattern(tmp_path / "sq.mkv", 45)
    tr = redact.track(src, (60 / 640, 100 / 360, 80 / 640, 80 / 360), 0.0)
    assert tr.lost is None and len(tr.keys) == 45
    for t, (x, y, _, _) in tr.keys[::10]:
        n = round(t * 30)
        assert x * 640 == pytest.approx(60 + 6 * n, abs=8)  # frame i of the pipe = time i/30
        assert y * 360 == pytest.approx(100 + 2 * n, abs=8)
    gone = _moving_pattern(tmp_path / "gone.mkv", 60, gone_at=30)
    tr = redact.track(gone, (60 / 640, 100 / 360, 80 / 640, 80 / 360), 0.0)
    assert tr.lost == pytest.approx(1.0, abs=0.07) and tr.t1 < tr.lost


# A real clip with two faces at 2-6 s (the main person + one more): VLOGKIT_TEST_FACES=/path/clip.mp4
REAL = Path(os.environ.get("VLOGKIT_TEST_FACES") or "/nonexistent")


@pytest.mark.ffmpeg
@pytest.mark.skipif(
    not (redact.available() and REAL.exists()), reason="needs VLOGKIT_TEST_FACES + Vision"
)
def test_vision_finds_two_faces_and_spares_the_vlogger(tmp_path, monkeypatch):
    monkeypatch.setattr(redact, "CACHE_DIR", tmp_path / "cache")
    everyone = redact.faces(REAL, 2, 4)
    assert len(everyone) >= 2
    longest = max(everyone, key=lambda tr: tr.t1 - tr.t0)
    assert longest.t1 - longest.t0 > 3  # followed through the take, not in pieces
    others = redact.faces(REAL, 2, 4, keep_main=True)
    assert len(others) < len(everyone)
    assert all(
        redact._centre(tr.keys[0][1])[0] < 0.5 for tr in others
    )  # the other person, on the left


def test_blur_is_as_strong_on_vertical_as_on_landscape():
    from types import SimpleNamespace

    def ratio(w, h):
        mask = (96, round(96 * h / w)) if w >= h else (round(96 * w / h), 96)
        win = SimpleNamespace(h=0.4 * mask[1])  # a box 40 % of the frame height
        sigma = redact.blur_strength(1.0, [win], mask, w, h) * min(w, h) / 1080  # px in the frame
        return sigma / (0.4 * h)

    assert ratio(1080, 1920) == pytest.approx(redact.BIG_BLUR, rel=0.02)
    assert ratio(1920, 1080) == pytest.approx(redact.BIG_BLUR, rel=0.02)

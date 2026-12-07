from fractions import Fraction

from vlogkit.timecode import FPS_NTSC, before_frame, fmt, frame_at, time_of


def test_frame_time_roundtrip():
    for n in (0, 113, 1322, 1353):
        assert frame_at(time_of(n)) == n


def test_known_frames_of_short01():
    # the 04:05 scene of Kackar_Short_01 starts at frame 113 = 3.7704 s
    assert frame_at(3.770433) == 113
    assert abs(time_of(113) - 3.770433) < 1e-5


def test_before_frame_is_strictly_between_frames():
    t = before_frame(549)
    assert time_of(548) < t < time_of(549)


def test_fmt_is_compact():
    assert fmt(39.138) == "39.138"
    assert fmt(32.45 + 0.28) == "32.73"
    assert fmt(2.0) == "2"


def test_fps_is_ntsc():
    assert Fraction(30000, 1001) == FPS_NTSC

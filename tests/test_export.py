import pytest

from vlogkit.export.chapters import Chapter, stamp, youtube_chapters
from vlogkit.export.subtitles import Cue, srt_time, to_srt


def test_srt_time():
    assert srt_time(0) == "00:00:00,000"
    assert srt_time(83.55) == "00:01:23,550"
    assert srt_time(3725.0004) == "01:02:05,000"


def test_to_srt_numbers_sorts_and_strips_markup():
    srt = to_srt([Cue(87.05, 88.7, "走吧！"), Cue(12.45, 15.35, "Bye-bye [Wuhan]")])
    assert srt == (
        "1\n00:00:12,450 --> 00:00:15,350\nBye-bye Wuhan\n\n"
        "2\n00:01:27,050 --> 00:01:28,700\n走吧！\n"
    )


def test_to_srt_rejects_overlap_and_empty():
    with pytest.raises(ValueError, match="çakışıyor"):
        to_srt([Cue(1, 3, "a"), Cue(2, 4, "b")])
    with pytest.raises(ValueError, match="süresi yok"):
        to_srt([Cue(2, 2, "a")])


def test_cue_shift():
    assert Cue(1, 2, "x").shifted(3.5) == Cue(4.5, 5.5, "x")


def test_stamp():
    assert stamp(0) == "0:00"
    assert stamp(75) == "1:15"
    assert stamp(3725) == "1:02:05"


def test_youtube_chapters_round_up_and_validate():
    ch = [Chapter(0, "Intro"), Chapter(17.39, "Flight"), Chapter(36.06, "Hotel")]
    assert youtube_chapters(ch, 60) == "0:00 Intro\n0:18 Flight\n0:37 Hotel"
    with pytest.raises(ValueError, match="en az 3"):
        youtube_chapters(ch[:2], 60)
    with pytest.raises(ValueError, match="0:00"):
        youtube_chapters([Chapter(2, "a"), *ch[1:]], 60)
    with pytest.raises(ValueError, match="'Hotel' 9 sn"):
        youtube_chapters(ch, 46)

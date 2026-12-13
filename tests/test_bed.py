"""`vlogkit ses-ekle`: the user's own song or voice in a finished video (a new file, picture copied)."""

import json
import re

import pytest
from typer.testing import CliRunner

from vlogkit.audio import bed
from vlogkit.export import licenses, timeline
from vlogkit.ff import ffmpeg, probe


def test_seconds_reads_plain_and_clock_times():
    assert bed.seconds("42") == 42.0
    assert bed.seconds("0:42") == 42.0
    assert bed.seconds("1:02,5") == 62.5
    assert bed.seconds(None) is None
    with pytest.raises(ValueError, match="anlaşılmadı"):
        bed.seconds("yarım dakika")


def test_plays_counts_the_loops_with_their_crossfades():
    assert bed.plays(30, 23) == 1
    assert bed.plays(10, 10) == 1
    assert bed.plays(10, 18) == 2  # 10 + (10 - 2)
    assert bed.plays(10, 19) == 3


def test_pick_drop_prefers_one_that_needs_no_silent_lead_in():
    assert bed.pick_drop([14.4, 40.0], 5) == 14.4
    assert bed.pick_drop([14.4, 40.0], 16.5) == 40.0
    assert bed.pick_drop([14.4], 16.5) == 14.4  # the music then enters at 2.1 s
    with pytest.raises(ValueError, match="--drop"):
        bed.pick_drop([], 3)


def test_loud_stretches_and_their_overlap_with_speech():
    mom = [(round((i + 1) * 0.1, 1), -12.0 if 20 <= i < 40 or 60 <= i < 62 else -40.0) for i in range(80)]  # fmt: skip
    loud = bed.loud_spans(mom, -22)
    assert [(round(a, 1), round(b, 1)) for a, b in loud] == [(1.7, 4.0), (5.7, 6.2)]
    both = bed.overlap(loud, [(0.0, 3.0), (5.0, 9.0)])
    assert [(round(a, 1), round(b, 1)) for a, b in both] == [(1.7, 3.0), (5.7, 6.2)]


def test_output_never_replaces_the_video_or_an_earlier_version(tmp_path):
    video = tmp_path / "kombin_EDIT.mp4"
    video.write_bytes(b"")
    first = bed.output_for(video)
    assert first.name == "kombin_EDIT_muzikli.mp4"
    first.write_bytes(b"")
    assert bed.output_for(video).name == "kombin_EDIT_muzikli2.mp4"


def test_license_note_names_the_song_as_the_users_own(tmp_path):
    items = [licenses.own_music(tmp_path / "benim.mp3"), *licenses.entries(["ice_cube_blue"])]
    md = licenses.render_md("v_muzikli.mp4", items)
    assert "| benim.mp3 | müzik | kullanıcı | kendi müziği |" in md
    assert "Content ID'ye kayıtlıysa" in md
    dispute = licenses.dispute_text("v_muzikli.mp4", items)
    assert '"benim.mp3": my own music' in dispute
    assert "The music is my own" in dispute and "ice_cube_blue" not in dispute


def _video(path, audio_filter=None, d=8):
    """A small vertical clip; `audio_filter` = a lavfi source for its sound, or none."""
    args = ["-y", "-f", "lavfi", "-i", f"testsrc2=s=360x640:r=30:d={d}"]
    if audio_filter:
        args += ["-f", "lavfi", "-i", audio_filter, "-c:a", "aac", "-shortest"]
    ffmpeg([*args, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", path])
    return path


def _song(path, d=12, f=220):
    ffmpeg(["-y", "-f", "lavfi", "-i", f"sine=f={f}:r=44100:d={d}", "-ac", "2", path])
    return path


def _video_md5(path):
    r = ffmpeg(["-i", path, "-map", "0:v", "-c", "copy", "-f", "md5", "-"], capture=True)
    return r.stdout


def _mean(path, t0, t1, f):
    """Mean level (dB) of the `f` Hz band between t0 and t1."""
    r = ffmpeg(
        ["-ss", t0, "-t", t1 - t0, "-i", path, "-af", f"bandpass=f={f}:w=60:width_type=h,volumedetect", "-f", "null", "-"],
        loglevel="info",
        capture=True,
    )  # fmt: skip
    return float(re.search(r"mean_volume: (-?[0-9.]+) dB", r.stderr).group(1))


@pytest.mark.ffmpeg
def test_silent_video_gets_the_song_as_its_soundtrack_at_delivery_loudness(tmp_path, monkeypatch):
    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    video = _video(tmp_path / "v_EDIT.mp4", "anullsrc=r=48000:cl=stereo")
    song = _song(tmp_path / "benim.mp3", d=5)  # shorter than the video: it loops
    b = bed.lay(video, song, work=tmp_path / "w")
    assert b.video == tmp_path / "v_EDIT_muzikli.mp4" and b.alone and b.plays == 2
    out = probe(b.video, count_frames=True)
    assert out.frames == 240 and abs(out.duration - 8.0) < 0.03
    assert _video_md5(b.video) == _video_md5(video)  # the picture is copied, not encoded
    assert abs(b.loudness.integrated - bed.TARGET) < 0.5 and b.loudness.true_peak <= -1.0
    assert _mean(b.video, 0.0, 0.3, 220) < _mean(b.video, 3.0, 4.0, 220) - 6  # fade in
    assert b.license.name == "v_EDIT_muzikli.lisans.md" and "benim.mp3" in b.license.read_text()
    card = timeline.load(b.video)["licenses"]
    assert [e["id"] for e in card["items"]] == ["benim.mp3"]
    assert video.stat().st_size and not (tmp_path / "v_EDIT.lisans.md").exists()


@pytest.mark.ffmpeg
def test_the_song_ducks_under_the_videos_own_sound(tmp_path, monkeypatch):
    from vlogkit.analysis import transcribe

    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")

    def no_whisper(*a, **k):
        raise RuntimeError("whisper-cli bulunamadı")

    monkeypatch.setattr(transcribe, "transcribe", no_whisper)
    talk = "sine=f=1000:r=48000:d=8,volume='if(between(t,2,4)+between(t,6,7.5),1,0.001)':eval=frame"
    video = _video(tmp_path / "v.mp4", talk)
    timeline.write(
        {"version": 1, "tracks": [{"id": "shots", "label": "Planlar", "items": []}],
         "licenses": {"items": licenses.entries(["ice_cube_blue", "swiss_view_tvari"])}},
        video,
    )  # fmt: skip
    b = bed.lay(video, _song(tmp_path / "s.wav"), work=tmp_path / "w")
    assert not b.alone and b.speech_from == "ses" and b.ducked == 2
    gap, under = _mean(b.video, 0.8, 1.6, 220), _mean(b.video, 2.8, 3.6, 220)
    assert 7 < gap - under < 13  # -10 dB under the "speech"
    assert abs(b.loudness.integrated - bed.TARGET) < 0.5
    ids = [e["id"] for e in timeline.load(b.video)["licenses"]["items"]]
    assert ids == ["s.wav", "swiss_view_tvari", "ice_cube_blue"]  # the video's own sound stays

    quiet = bed.lay(video, tmp_path / "s.wav", sound=False, work=tmp_path / "w")
    assert quiet.alone and quiet.video.name == "v_muzikli2.mp4"
    talking = _mean(b.video, 2.8, 3.6, 1000)
    assert _mean(quiet.video, 2.8, 3.6, 1000) < talking - 30  # the video's own sound is gone
    ids = [e["id"] for e in timeline.load(quiet.video)["licenses"]["items"]]
    assert ids == ["s.wav", "ice_cube_blue"]  # its library music went with it, stock stays


@pytest.mark.ffmpeg
def test_drop_lands_on_the_asked_second_and_cli_reports_it(tmp_path, monkeypatch):
    from vlogkit.cli import app

    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    video = _video(tmp_path / "v.mp4")
    song = tmp_path / "drop.wav"  # quiet until 9 s, then loud
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=220:r=48000:d=20,volume='if(lt(t,9),0.03,1)':eval=frame", song])  # fmt: skip
    r = CliRunner().invoke(app, ["ses-ekle", str(video), str(song), "--drop-at", "3", "--drop", "9"])  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "0:06.0'dan" in r.output and "videonun 3. saniyesinde" in r.output
    out = tmp_path / "v_muzikli.mp4"
    assert _mean(out, 3.2, 3.8, 220) - _mean(out, 2.0, 2.6, 220) > 20
    notes = timeline.track(timeline.load(out), "notes")
    assert notes["items"] == [{"t0": 3.0, "t1": 3.0, "label": "drop"}]
    bad = CliRunner().invoke(app, ["ses-ekle", str(video), str(song), "-s", "5", "--drop-at", "3"])  # fmt: skip
    assert bad.exit_code != 0 and "birlikte olmaz" in bad.output
    late = CliRunner().invoke(app, ["ses-ekle", str(video), str(song), "-s", "0:18"])
    assert late.exit_code != 0 and "kalıyor" in late.output
    assert json.loads(json.dumps(timeline.load(out)))  # the studio reads it as JSON


@pytest.mark.ffmpeg
def test_a_voice_recording_becomes_the_videos_speech(tmp_path, monkeypatch):
    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    video = _video(tmp_path / "v.mp4", "anoisesrc=r=48000:a=0.05:c=pink:d=8")
    timeline.write({"version": 1, "tracks": [], "licenses": {"items": licenses.entries(["ice_cube_blue"])}}, video)  # fmt: skip
    voice = tmp_path / "kayit.wav"  # "talks" 1-3 s and 4.5-5.5 s of a 6 s recording
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=1000:r=48000:d=6,volume='if(between(t,1,3)+between(t,4.5,5.5),1,0)':eval=frame", voice])  # fmt: skip
    v = bed.narrate(video, voice, start=1.0, at=2.0, work=tmp_path / "w")
    assert v.video.name == "v_sesli.mp4" and not v.alone and v.ducked == 2 and v.cut == 0
    assert probe(v.video, count_frames=True).frames == 240
    assert _video_md5(v.video) == _video_md5(video)
    assert abs(v.loudness.integrated - bed.TARGET) < 0.5
    assert _mean(v.video, 2.3, 3.7, 1000) - _mean(v.video, 0.3, 1.7, 1000) > 20  # the voice at 2 s
    noise = lambda a, b: _mean(v.video, a, b, 6000)  # noqa: E731
    assert 6 < noise(6.6, 7.8) - noise(2.4, 3.6) < 13  # the video's sound ducks under the voice
    data = timeline.load(v.video)
    assert timeline.track(data, "notes")["items"] == [
        {"t0": 2.0, "t1": 2.0, "label": "seslendirme"}
    ]
    assert [e["id"] for e in data["licenses"]["items"]] == ["ice_cube_blue"]  # not the voice

    alone = bed.narrate(video, voice, sound=False, work=tmp_path / "w")
    assert alone.alone and alone.video.name == "v_sesli2.mp4"
    assert abs(alone.loudness.integrated - bed.TARGET) < 0.5


@pytest.mark.ffmpeg
def test_cli_voice_longer_than_the_video_is_cut_with_a_warning(tmp_path, monkeypatch):
    from vlogkit.cli import app

    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    video = _video(tmp_path / "v.mp4", d=4)
    voice = _song(tmp_path / "kayit.wav", d=6, f=440)
    r = CliRunner().invoke(app, ["ses-ekle", str(video), str(voice), "--konusma", "--at", "1"])
    assert r.exit_code == 0, r.output
    assert "videonun 1. saniyesinde" in r.output and "3.0 sn'si videoya sığmadı" in r.output
    assert "konuşma tek ses" in r.output and not (tmp_path / "v_sesli.lisans.md").exists()
    out = probe(tmp_path / "v_sesli.mp4", count_frames=True)
    assert out.frames == 120 and abs(out.duration - 4.0) < 0.03
    for args in (["--konusma", "--drop-at", "2"], ["--at", "1"], ["--konusma", "--at", "9"]):
        bad = CliRunner().invoke(app, ["ses-ekle", str(video), str(voice), *args])
        assert bad.exit_code != 0, args

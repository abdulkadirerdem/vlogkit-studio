"""`vlogkit music`: candidate tracks under the scene, and the "Seçim:" block the studio shows."""

from pathlib import Path

import pytest

from vlogkit.audio import audition
from vlogkit.ff import ffmpeg, ffprobe_json, probe


def test_entry_skips_a_quiet_intro_and_keeps_the_scene_inside_the_track():
    quiet, loud = [-40.0] * 200, [-12.0] * 600  # 20 s intro, then 60 s full
    assert 17.5 <= audition.entry(quiet + loud, 20, 80) <= 19.5
    assert audition.entry([-12.0] * 300, 20, 30) == 0.0  # loud from the start
    assert audition.entry(quiet + loud[:150], 30, 35) == 5.0  # pulled back so 30 s fit
    assert audition.entry([], 30, 0) == 0.0


def test_parse_takes_an_offset_and_rejects_unknown_tracks(tmp_path):
    song = tmp_path / "şarkı.mp3"
    song.write_bytes(b"")
    t = audition.parse(f"{song}@12,5")
    assert (t.path, t.label, t.offset) == (song.resolve(), "şarkı", 12.5)
    assert audition.parse(str(song)).offset is None
    with pytest.raises(ValueError, match="assets list"):
        audition.parse("yok_boyle_bir_parca@3")


def test_block_lists_every_preview_with_its_path():
    t = audition.Track(Path("/m/a.mp3"), "a (Yazar)")
    a = audition.Audition(
        Path("/v/sahne.mp4"),
        5.0,
        20.0,
        [
            audition.Preview(t, 3.5, Path("/b/1-a.mp4")),
            audition.Preview(t, 0.0, Path("/b/2-a.mp4")),
        ],
    )
    assert a.block().splitlines() == [
        "Seçim: sahne.mp4 5-25 sn için hangi müzik?",
        "1. a (Yazar), 3.5 sn'den — /b/1-a.mp4",
        "2. a (Yazar), 0 sn'den — /b/2-a.mp4",
    ]


@pytest.mark.ffmpeg
def test_previews_mix_each_track_under_one_scene_render(tmp_path):
    video = tmp_path / "v.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=6",
            "-f", "lavfi", "-i", "sine=f=300:r=48000:d=6", "-shortest", "-pix_fmt", "yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", video])  # fmt: skip
    song = tmp_path / "s.wav"
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=880:r=44100:d=12", song])  # fmt: skip
    tracks = [audition.Track(song, "s"), audition.Track(song, "s", 2.0)]
    a = audition.audition(video, tracks, start=1, length=10, out_dir=tmp_path / "out")
    assert a.length == 5.0  # the scene ends with the video
    assert [p.path.name for p in a.previews] == ["1-s.mp4", "2-s.mp4"]
    assert a.previews[1].offset == 2.0
    for p in a.previews:
        info = probe(p.path)
        assert info.has_audio and info.display_size == (960, 540)
        assert abs(info.duration - 5.0) < 0.15
    with pytest.raises(ValueError):
        audition.audition(video, [], out_dir=tmp_path / "out")
    with pytest.raises(ValueError, match="sonunda"):  # 11.5 s into a 12 s track: no music left
        audition.audition(video, [audition.Track(song, "s", 11.5)], out_dir=tmp_path / "out")


@pytest.mark.ffmpeg
def test_same_named_videos_get_their_own_folder_and_short_sound_is_padded(tmp_path, monkeypatch):
    from vlogkit import config

    monkeypatch.setattr(config, "BUILD_DIR", tmp_path / "build")
    song = tmp_path / "s.wav"
    ffmpeg(["-y", "-f", "lavfi", "-i", "sine=f=880:r=44100:d=12", song])  # fmt: skip
    folders = []
    for trip in ("a", "b"):
        video = tmp_path / trip / "IMG_0001.mp4"
        video.parent.mkdir()
        ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=4",
                "-f", "lavfi", "-i", "sine=f=300:r=48000:d=1", "-pix_fmt", "yuv420p",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", video])  # fmt: skip
        a = audition.audition(video, [audition.Track(song, "s")], length=4)
        folders.append(a.previews[0].path.parent)
        aud = next(
            x for x in ffprobe_json(a.previews[0].path)["streams"] if x["codec_type"] == "audio"
        )
        assert float(aud["duration"]) > 3.8 and aud["channels"] == 2  # 1 s mono scene sound
    assert folders[0] != folders[1] and all(f.exists() for f in folders)

"""The local video model: answer parsing, cache/resume, footage-log merge, CLI wiring."""

import json

import pytest
from typer.testing import CliRunner

from vlogkit.analysis import footage, localvlm
from vlogkit.analysis.footage import Chunk, Clip, Log
from vlogkit.ff import ffmpeg, probe


# --------------------------------------------------------------------------- parsing
@pytest.mark.parametrize(
    "text",
    [
        '```json\n{"action": "Puts on shoes.", "camera_handling": false, "usefulness": 2}\n```',
        "Sure! Here it is: {'action': 'Puts on shoes.', 'camera_handling': False, 'usefulness': 2}",
        '{"action": "Puts on shoes.", "camera_handling": "false", "usefulness": 2.4,}',
    ],
)
def test_parse_answers_in_every_shape_the_model_writes(text):
    d = localvlm.normalize(localvlm.parse_json(text), text)
    assert d["action"] == "Puts on shoes." and d["camera_handling"] is False
    assert d["usefulness"] == 2


def test_normalize_keeps_prose_and_clamps():
    d = localvlm.normalize(None, "The man leans into the lens. Then he walks away.")
    assert d["action"] == "The man leans into the lens." and d["usefulness"] == 1
    d = localvlm.normalize(
        {"action": "x", "usefulness": 9, "camera_handling": "yes", "people": "?"}
    )
    assert d["usefulness"] == 3 and d["camera_handling"] is True and d["people"] == 0
    assert localvlm.parse_json("no json here") is None


# --------------------------------------------------------------------------- cache
def test_cache_reads_raw_answers_and_survives_a_cut_line(tmp_path):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    f = localvlm._cache_file(clip, tmp_path)
    lines = [
        {"key": localvlm._span_key(0.0, 4.0), "raw": "{'action': 'A', 'camera_handling': True}"},
        {"key": localvlm._span_key(4.0, 8.0), "raw": '{"action": "B"}'},
    ]
    f.write_text("\n".join(json.dumps(x) for x in lines) + '\n{"key": "8.00-12')  # interrupted
    got = localvlm.cached(clip, [(0.0, 4.0), (4.0, 8.0), (8.0, 12.0)], tmp_path)
    assert got[(0.0, 4.0)]["camera_handling"] is True and got[(4.0, 8.0)]["action"] == "B"
    assert (8.0, 12.0) not in got  # still to do: the run resumes here
    clip.write_bytes(b"xy")  # a different file (size) is a different cache
    assert localvlm.cached(clip, [(0.0, 4.0)], tmp_path) == {}


# --------------------------------------------------------------------------- footage merge
def _log(tmp_path) -> Log:
    chunks = [
        Chunk("c.mp4", 0.0, 4.0, flags=["kurulum"]),
        Chunk("c.mp4", 4.0, 8.0),
        Chunk("c.mp4", 8.0, 12.0),
    ]
    return Log(
        str(tmp_path), [Clip(str(tmp_path / "c.mp4"), "c.mp4", None, 12.0, 1920, 1080, [], chunks)]
    )


def test_model_answers_become_notes_and_a_soft_flag(tmp_path):
    lg = _log(tmp_path)
    res = {
        (0.0, 4.0): {"action": "Adjusts the camera", "camera_handling": True, "usefulness": 0},
        (4.0, 8.0): {"action": "Walks out of the door", "camera_handling": False, "usefulness": 2},
        (8.0, 12.0): {"action": "Picks up the camera", "camera_handling": True, "usefulness": 0},
    }
    footage.apply_local(lg.clips[0], res)
    footage.apply_local(lg.clips[0], res)  # twice: no duplicate flags
    a, b, c = lg.clips[0].chunks
    assert a.flags == ["kurulum"]  # the heuristics already said so
    assert b.flags == [] and b.local["action"] == "Walks out of the door"
    assert c.flags == [footage.SOFT_HANDLING] and c.usable  # soft: Claude looks and decides
    md = footage.markdown(lg)
    assert (
        "| model |" in md and "Walks out of the door" in md and "Picks up the camera [kamera]" in md
    )
    assert Log.load(lg.save(tmp_path / "log.json")).clips[0].chunks[1].local == b.local


def test_local_pass_runs_only_what_is_missing_and_saves_each_clip(tmp_path, monkeypatch):
    lg = _log(tmp_path)
    (tmp_path / "c.mp4").write_bytes(b"x")
    calls = []

    def fake_describe(path, spans, cache, progress=None):
        calls.append(list(spans))
        return {
            s: {"action": f"at {s[0]}", "camera_handling": False, "usefulness": 1} for s in spans
        }

    monkeypatch.setattr(localvlm, "available", lambda: True)
    monkeypatch.setattr(localvlm, "describe", fake_describe)
    footage._local_pass(lg, tmp_path, vlm=True, progress=None)
    assert calls == [[(0.0, 4.0), (4.0, 8.0), (8.0, 12.0)]]
    assert (
        json.loads((tmp_path / "log.json").read_text())["clips"][0]["chunks"][2]["local"]["action"]
        == "at 8.0"
    )
    footage._local_pass(lg, tmp_path, vlm=False, progress=None)  # without --vlm nothing runs
    assert len(calls) == 1


def test_log_without_the_model_says_how_to_install(tmp_path, monkeypatch):
    lg = _log(tmp_path)
    (tmp_path / "c.mp4").write_bytes(b"x")
    monkeypatch.setattr(localvlm, "available", lambda: False)
    with pytest.raises(RuntimeError, match="extras install vlm"):
        footage._local_pass(lg, tmp_path, vlm=True, progress=None)
    footage._local_pass(lg, tmp_path, vlm=False, progress=None)  # plain log: fine


# --------------------------------------------------------------------------- cutting + CLI
@pytest.mark.ffmpeg
def test_pieces_are_cut_in_one_pass_at_4_fps(tmp_path):
    src = tmp_path / "s.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=12", "-pix_fmt", "yuv420p", src])
    pieces = localvlm.cut_pieces(src, [(0.0, 4.0), (4.0, 8.0), (8.0, 12.0)], tmp_path / "p")
    assert [p.name for p in pieces] == ["seg_00000.mp4", "seg_00001.mp4", "seg_00002.mp4"]
    info = probe(pieces[1], count_frames=True)
    assert max(info.width, info.height) == localvlm.LONG_SIDE and abs(info.frames - 16) <= 1


def test_cli_ask_and_log_vlm_are_wired(monkeypatch, tmp_path):
    from vlogkit.cli import app

    monkeypatch.setattr(localvlm, "available", lambda: False)
    r = CliRunner().invoke(app, ["ask", str(tmp_path / "v.mp4"), "Ne oluyor?"])
    flat = " ".join(r.output.replace("│", " ").split())  # rich wraps the error box
    assert r.exit_code != 0 and "extras install vlm" in flat
    assert "--vlm" in CliRunner().invoke(app, ["log", "--help"]).output


@pytest.mark.skipif(not localvlm.available(), reason="local video model not installed")
def test_real_model_describes_a_tiny_clip(tmp_path, monkeypatch):
    src = tmp_path / "s.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-pix_fmt", "yuv420p", src])
    got = localvlm.describe(src, [(0.0, 4.0)], tmp_path / "cache")
    r = got[(0.0, 4.0)]
    assert set(r) >= {"action", "camera_handling", "usefulness"} and r["action"]
    assert localvlm.cached(src, [(0.0, 4.0)], tmp_path / "cache")  # resumable from the cache


# --------------------------------------------------------------------------- faces / mimics
def test_crop_follows_the_face_and_is_square():
    track = [(0.25, (0.40, 0.20, 0.10, 0.18)), (0.75, None), (1.25, (0.60, 0.25, 0.10, 0.18))]
    crop = localvlm.crop_filter(track, zoom=2.5)
    assert crop.startswith("crop=w='trunc(min(ih*0.4500,iw)/2)*2':h='trunc(min(ih*0.4500,iw)/2)*2'")
    assert "if(lt(t," in crop and "0.45" in crop and "0.65" in crop  # centre moves 0.45 -> 0.65
    assert localvlm.crop_filter([(0.25, None)]) is None  # no face, no close-up


def test_face_crop_fits_a_portrait_frame(tmp_path):
    # 4K portrait talking head: 2.6 x a 0.22-high face is wider than the frame (was ffmpeg error)
    src = tmp_path / "p.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=216x384:r=30:d=1", "-pix_fmt", "yuv420p", src])
    crop = localvlm.crop_filter([(0.25, (0.30, 0.30, 0.40, 0.22))])
    out = localvlm.cut_face(src, 0.0, 1.0, crop, tmp_path / "f.mp4", side=64)
    assert out.exists() and out.stat().st_size > 0


def test_moments_are_readable_and_inside_the_clip():
    raw = [{"second": 3, "visible_change": "raises eyebrows"}, "6 sn: serious look", "15: laughs"]
    moments = [localvlm._moment(m) for m in raw]
    assert moments[0] == "3 sn: raises eyebrows"
    assert localvlm._in_clip(moments, 8.0) == ["3 sn: raises eyebrows", "6 sn: serious look"]
    assert localvlm._shift("3 sn: raises eyebrows", 76.0) == "79 sn: raises eyebrows"
    assert localvlm._shift("looks away", 76.0) == "looks away"


@pytest.mark.skipif(not localvlm.available(), reason="local VLM not installed")
def test_expression_needs_a_face(tmp_path):
    clip = tmp_path / "noface.mp4"
    ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=2", "-pix_fmt", "yuv420p", clip])
    with pytest.raises(ValueError, match="yüz"):
        localvlm.expression(clip, 0, 2)

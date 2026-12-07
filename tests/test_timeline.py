"""The edit as data for the Studio timeline: tracks, staleness, detected shots, comment anchors,
the server endpoints and the Resolve note markers."""

import json
import threading
import time
import urllib.parse
from fractions import Fraction
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from vlogkit.analysis.transcribe import Segment
from vlogkit.export import resolve, timeline
from vlogkit.export.chapters import Chapter
from vlogkit.ff import ffmpeg
from vlogkit.ui.server import App, make_handler


@pytest.fixture(autouse=True)
def _tmp_timelines(tmp_path, monkeypatch):
    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")


class Cap:
    def __init__(self, text, t0, t1):
        self.text, self.t0, self.t1 = text, t0, t1


class FakeEdit:
    variant = "v1"
    fps = Fraction(30000, 1001)
    duration = 10.0
    nframes = 300

    def __init__(self, out, cuts=(2.0, 5.5), notes=((7.0, "müzik geçişini dinle"),)):
        self.ctx = SimpleNamespace(name="deneme")
        self.output_path = out
        self._cuts, self._notes = cuts, list(notes)

    def cuts(self):
        return None if self._cuts is None else list(self._cuts)

    def elements(self):
        return [Cap("[Zirve] 5 saat", 0.5, 3.0), Cap("Başlık", 1.0, 2.5), SimpleNamespace(text="")]

    def chapters(self):
        return [Chapter(0.0, "Giriş"), Chapter(6.0, "Zirve")]

    def notes(self):
        return self._notes


def test_tracks_from_an_edit(tmp_path):
    out = tmp_path / "v_EDIT.mp4"
    data = timeline.from_edit(FakeEdit(out))
    ids = [t["id"] for t in data["tracks"]]
    assert ids == ["shots", "text", "chapters", "notes"]
    shots = timeline.track(data, "shots")["items"]
    assert [(x["t0"], x["t1"]) for x in shots] == [(0.0, 2.0), (2.0, 5.5), (5.5, 10.0)]
    texts = timeline.track(data, "text")["items"]
    assert texts[0]["label"] == "Cap: Zirve 5 saat" and texts[0]["kind"] == "Cap"
    assert timeline.track(data, "chapters")["items"][1] == {"t0": 6.0, "t1": 10.0, "label": "Zirve"}
    assert timeline.track(data, "notes")["items"] == [
        {"t0": 7.0, "t1": 7.0, "label": "müzik geçişini dinle"}
    ]
    # no cut list: the shots are left for detection
    assert "shots" not in [t["id"] for t in timeline.from_edit(FakeEdit(out, cuts=None))["tracks"]]


def test_comment_anchor_names_the_shot_and_the_text(tmp_path):
    data = timeline.from_edit(FakeEdit(tmp_path / "v.mp4"))
    assert (
        timeline.describe(data, 1.2)
        == "00:01.2 · plan 1/3 (00:00.0-00:02.0) · Cap: Zirve 5 saat · Cap: Başlık · bölüm: Giriş"
    )
    assert timeline.at(data, 7.4)["notes"][0]["label"] == "müzik geçişini dinle"
    assert "notes" not in timeline.at(data, 9.5)
    assert timeline.stamp(83.42) == "01:23.4"


def test_saved_timeline_goes_stale_when_the_video_changes(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"one")
    timeline.write(timeline.from_edit(FakeEdit(video)), video)
    assert timeline.load(video)["stale"] is False
    video.write_bytes(b"other content")
    assert timeline.load(video)["stale"] is True
    assert timeline.load(tmp_path / "none.mp4") is None


def test_reel_plan_becomes_a_timeline(tmp_path):
    from vlogkit.video.beatcut import Plan, Shot

    plan = Plan(
        "song",
        10.0,
        4.0,
        [Shot(0, 1.5, "/x/a.mp4", 3.0, "drop"), Shot(1.5, 4.0, "/x/b.mp4", 0.0)],
        [1.5],
    )
    data = timeline.from_plan(plan, tmp_path / "r.mp4", 29.97)
    items = timeline.track(data, "shots")["items"]
    assert items[0]["label"] == "1 · a.mp4 @ 3.0 · drop" and items[1]["t0"] == 1.5
    assert timeline.track(data, "notes")["items"][0]["label"] == "drop"


def test_words_drop_hallucinations(monkeypatch, tmp_path):
    from vlogkit.analysis import transcribe

    fake = [
        Segment(0, 0.5, "Merhaba"),
        Segment(30, 31, "Altyazı"),
        Segment(31, 32, "M.K."),
        Segment(1, 1.2, " "),
    ]
    monkeypatch.setattr(transcribe, "transcribe", lambda *a, **k: fake)
    monkeypatch.setattr("vlogkit.ff.probe", lambda v: SimpleNamespace(has_audio=True))
    assert timeline.words(tmp_path / "v.mp4") == [{"t0": 0.0, "t1": 0.5, "w": "Merhaba"}]


def test_resolve_markers_carry_the_notes():
    edit = FakeEdit("x")
    marks = resolve._markers(edit, [])
    assert [(m.frame, m.name) for m in marks] == [
        (0, "Giriş"),
        (180, "Zirve"),
        (210, "Not: müzik geçişini dinle"),
    ]


def _two_shots(path):
    ffmpeg(
        [
            "-y", "-f", "lavfi", "-i", "color=c=white:s=64x36:r=30:d=1",
            "-f", "lavfi", "-i", "color=c=black:s=64x36:r=30:d=1",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
            "-pix_fmt", "yuv420p", path,
        ]
    )  # fmt: skip
    return path


@pytest.mark.ffmpeg
def test_shots_are_detected_once_and_project_tracks_kept(tmp_path):
    video = _two_shots(tmp_path / "v.mp4")
    timeline.write(timeline.from_edit(FakeEdit(video, cuts=None)), video)
    data = timeline.ensure_shots(video)
    shots = timeline.track(data, "shots")
    assert shots["detected"] and len(shots["items"]) == 2
    assert shots["items"][1]["t0"] == pytest.approx(1.0, abs=0.04)
    assert timeline.track(data, "text")  # the project's tracks survive
    assert timeline.load(video)["stale"] is False


# --------------------------------------------------------------------------- server
@pytest.fixture
def server(tmp_path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    app = App(port, jobs_root=tmp_path / "jobs")
    httpd.RequestHandlerClass = make_handler(app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, port
    httpd.shutdown()


def _get(port, path, token):
    import urllib.request

    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    req.add_header("X-Vlogkit-Token", token)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_timeline_endpoint_serves_a_saved_timeline(server, tmp_path):
    app, port = server
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    app.picked.add(video.resolve())
    timeline.write(timeline.from_edit(FakeEdit(video)), video)
    d = _get(port, f"/api/timeline?path={urllib.parse.quote(str(video))}", app.token)
    assert d["status"] == "ready" and d["tracks"][0]["id"] == "shots"


def test_words_endpoint_works_in_the_background(server, tmp_path, monkeypatch):
    app, port = server
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    app.picked.add(video.resolve())

    def slow(path, lang="tr"):
        time.sleep(0.3)
        return [{"t0": 0.0, "t1": 0.4, "w": "selam"}]

    monkeypatch.setattr(timeline, "words", slow)
    url = f"/api/words?path={urllib.parse.quote(str(video))}"
    assert _get(port, url, app.token)["status"] == "working"
    for _ in range(40):
        d = _get(port, url, app.token)
        if d["status"] == "ready":
            break
        time.sleep(0.1)
    assert d["words"] == [{"t0": 0.0, "t1": 0.4, "w": "selam"}]


def test_endpoints_refuse_files_outside_the_allowed_roots(server, tmp_path):
    import urllib.error

    app, port = server
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"x")
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(port, f"/api/words?path={urllib.parse.quote(str(secret))}", app.token)
    assert e.value.code == 404


# --------------------------------------------------------------------------- review fixes
def test_stamp_rounds_before_splitting_minutes():
    assert timeline.stamp(59.96) == "01:00.0"
    assert timeline.stamp(119.996, 2) == "02:00.00"
    assert timeline.stamp(5.5, 2) == "00:05.50"


NOTES = [(4.0, "müzik geçişini dinle")]


def test_notes_default_to_the_module_list():
    from vlogkit.project import Edit

    class E(Edit):  # defined here: its module (this test file) has NOTES
        nframes = 1

        def build_base(self, out): ...
        def elements(self):
            return []

        def audio(self): ...

    e = E.__new__(E)
    assert e.notes() == [(4.0, "müzik geçişini dinle")]


def test_a_rebuild_during_detection_keeps_the_new_timeline(tmp_path, monkeypatch):
    from vlogkit.analysis import cutcheck

    video = tmp_path / "v.mp4"
    video.write_bytes(b"build N")
    timeline.write(timeline.from_edit(FakeEdit(video, cuts=None)), video)

    def slow_scan(path):  # the agent rebuilds while the Studio scans
        video.write_bytes(b"build N+1, longer")
        timeline.write({**timeline.from_edit(FakeEdit(video, cuts=None)), "project": "N+1"}, video)
        return []

    monkeypatch.setattr(cutcheck, "frame_stats", slow_scan)
    monkeypatch.setattr(timeline, "_stamp", lambda v: {"size": video.stat().st_size, "mtime": 0})
    monkeypatch.setattr("vlogkit.ff.probe", lambda v: SimpleNamespace(duration=10.0, fps=None))
    got = timeline.ensure_shots(video)
    assert got["stale"] is True  # not written over the newer build
    assert timeline.load(video)["project"] == "N+1"


def test_a_silent_video_has_no_words(monkeypatch, tmp_path):
    monkeypatch.setattr("vlogkit.ff.probe", lambda v: SimpleNamespace(has_audio=False))
    assert timeline.words(tmp_path / "v_muziksiz.mp4") == []


def test_background_runs_few_at_once_and_forgets_old_results():
    from vlogkit.ui.server import Background

    bg = Background(workers=1, keep=2)
    running, peak = [0], [0]

    def job():
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        running[0] -= 1
        return 1

    for k in range(4):
        bg.get(f"k{k}", job)
    for _ in range(100):
        if all(
            bg.get(f"k{k}", job)["status"] != "working" for k in range(4) if f"k{k}" in bg.state
        ):
            break
        time.sleep(0.05)
    assert peak[0] == 1
    assert len(bg.state) <= 3  # the oldest finished results were dropped

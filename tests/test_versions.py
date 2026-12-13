import json
import os
import time
from pathlib import Path

import pytest

from vlogkit.export import timeline
from vlogkit.scene3d import detach
from vlogkit.ui import runner, versions


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(versions, "ROOT", tmp_path / "versions")
    monkeypatch.setattr(versions, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(versions, "VLOGS_ROOT", tmp_path / "vlogs")
    monkeypatch.setattr(timeline, "DIR", tmp_path / "timelines")
    monkeypatch.setattr(detach, "any_running", lambda: False)
    (tmp_path / "vlogs").mkdir()
    return tmp_path


def _video(env: Path, data: bytes = b"first edit") -> Path:
    v = env / "vlogs" / "glam_EDIT.mp4"
    v.write_bytes(data)
    return v


def _project(env: Path, video: Path) -> None:
    p = env / "projects" / "kombin-01"
    p.mkdir(parents=True)
    (p / "edit.py").write_text('OUTPUT = "kombin/glam_EDIT"  # not\nx = 1\n')
    timeline.write({"project": "kombin-01", "variant": "v1", "tracks": []}, video)


def test_snapshot_keeps_each_version(env):
    v = _video(env)
    a = versions.snapshot(v)
    assert a["v"] == 1 and Path(a["snap"]).read_bytes() == b"first edit"
    assert versions.snapshot(v)["v"] == 1
    time.sleep(0.01)
    v.write_bytes(b"second edit, longer")
    os.utime(v)
    b = versions.snapshot(v)
    assert b["v"] == 2
    assert Path(a["snap"]).read_bytes() == b"first edit"
    assert not versions.current({"path": str(v), **a})
    assert versions.current({"path": str(v), **b})


def test_fork_project_gets_its_own_output(env):
    v = _video(env)
    _project(env, v)
    info = versions.snapshot(v)
    assert info["project"] == "kombin-01"
    assert (Path(info["snap"]).parent / "proje" / "edit.py").exists()
    f = {"path": str(v), **info}
    one, two = versions.fork_project(f), versions.fork_project(f)
    assert one["project"] == "kombin-01-deneme1" and two["project"] == "kombin-01-deneme2"
    text = (env / "projects" / "kombin-01-deneme1" / "edit.py").read_text()
    assert 'OUTPUT = "kombin/glam_EDIT-deneme1"' in text
    assert one["output"].endswith("kombin/glam_EDIT-deneme1")
    assert 'OUTPUT = "kombin/glam_EDIT"' in (env / "projects" / "kombin-01" / "edit.py").read_text()


def test_fork_project_scene_json(env):
    v = _video(env)
    p = env / "projects" / "peki-ya"
    p.mkdir(parents=True)
    (p / "scene.json").write_text(json.dumps({"output": "3d/peki-ya"}))
    timeline.write({"project": "peki-ya", "variant": "v1", "tracks": []}, v)
    fork = versions.fork_project({"path": str(v), **versions.snapshot(v)})
    spec = json.loads((env / "projects" / "peki-ya-deneme1" / "scene.json").read_text())
    assert spec["output"] == "3d/peki-ya-deneme1" == fork["output"].split("vlogs/")[-1]


def _store(env, monkeypatch, started):
    store = runner.JobStore(env / "ui" / "jobs")
    monkeypatch.setattr(
        store, "_start", lambda job, text, files=(), agent_prompt=None: started.append(job.id)
    )
    return store


def _parent(store, video):
    job = store.create("Glam", str(video), "acceptEdits", None)
    job.turns.append(runner.Turn(prompt="kurgula", started=time.time(), result="bitti"))
    files = [{"path": str(video), "kind": "video"}]
    store._snapshot(job, files)
    store.emit(job, {"kind": "outputs", "files": files})
    job.status = "done"
    return job, files[0]


def test_branches_are_opt_in_and_run_one_at_a_time(env, monkeypatch):
    v = _video(env)
    _project(env, v)
    started: list[str] = []
    store = _store(env, monkeypatch, started)
    parent, f = _parent(store, v)
    with pytest.raises(RuntimeError):
        store.branch(parent, 0, f["snap"], ["hızlı kesim"])
    store.set_versions(True)
    busy = store.create("Başka iş", None, "acceptEdits", None)
    busy.status = "running"
    jobs = store.branch(parent, 0, f["snap"], ["hızlı kesim", "müziksiz", " "])
    assert [j.status for j in jobs] == ["waiting", "waiting"]
    assert started == []
    assert "kombin-01-deneme1" in jobs[0].pending["agent"]
    assert jobs[0].parent["job"] == parent.id
    busy.status = "done"
    store._schedule()
    assert started == [jobs[0].id]
    with pytest.raises(RuntimeError):
        store.send(jobs[1], "araya mesaj")
    store.stop(jobs[1])
    assert jobs[1].status == "stopped" and jobs[1].pending is None


def test_delete_removes_unshared_versions(env, monkeypatch):
    v = _video(env)
    store = _store(env, monkeypatch, [])
    store.set_versions(True)
    parent, f = _parent(store, v)
    snap = Path(f["snap"])
    assert snap.exists()
    store.delete(parent)
    assert not snap.exists()


def test_branch_titles_continue_numbering(env, monkeypatch):
    v = _video(env)
    _project(env, v)
    store = _store(env, monkeypatch, [])
    store.set_versions(True)
    parent, f = _parent(store, v)
    first = store.branch(parent, 0, f["snap"], ["a", "b"])
    later = store.branch(parent, 0, f["snap"], ["c"])
    assert [j.title.split(" · ")[0] for j in first + later] == ["Deneme 1", "Deneme 2", "Deneme 3"]


class _Stdin:
    closed = False

    def close(self):
        self.closed = True


def test_input_stays_open_while_background_tasks_run(env, monkeypatch):
    store = _store(env, monkeypatch, [])
    job = store.create("Qwen", None, "acceptEdits", None)
    stdin = _Stdin()
    store.live[job.id] = stdin
    store.background[job.id] = 1
    store._close_input(job)
    assert not stdin.closed and store.live[job.id] is stdin
    store.background[job.id] = 0
    store._close_input(job)
    assert stdin.closed and job.id not in store.live


def test_keep_version_from_a_card_made_before_versions(env, monkeypatch):
    v = _video(env)
    store = _store(env, monkeypatch, [])
    job = store.create("Glam", str(v), "acceptEdits", None)
    job.turns.append(runner.Turn(prompt="kurgula", started=time.time(), result="bitti"))
    store.emit(job, {"kind": "outputs", "files": [{"path": str(v), "kind": "video"}]})
    with pytest.raises(RuntimeError):
        store.keep_version(job, 0, str(v))
    store.set_versions(True)
    job.turns.append(runner.Turn(prompt="yeniden", started=time.time(), result="bitti"))
    store.emit(job, {"kind": "outputs", "files": [{"path": str(v), "kind": "video"}]})
    with pytest.raises(ValueError):
        store.keep_version(job, 0, str(v))
    f = store.keep_version(job, 1, str(v))
    assert f["v"] == 1 and Path(f["snap"]).read_bytes() == b"first edit"
    assert store.branch(job, 1, f["snap"], ["müziksiz"])

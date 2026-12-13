"""vlogkit ui: stream-json translation, server security and an end-to-end job with a fake claude."""

import json
import stat
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from vlogkit.config import tools
from vlogkit.ui import runner
from vlogkit.ui.server import App, make_handler


# --------------------------------------------------------------------------- translate
def test_translate_init_reports_subscription():
    ev = runner.translate(
        {
            "type": "system",
            "subtype": "init",
            "session_id": "s1",
            "model": "opus",
            "apiKeySource": "none",
        }
    )
    assert ev[0]["session_id"] == "s1" and ev[0]["auth"] == "abonelik"


def test_translate_assistant_text_and_tool():
    evs = runner.translate(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "Analiz ediyorum"},
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "Bash",
                        "input": {"command": "uv run vlogkit check a.mp4"},
                    },
                ]
            },
        }
    )
    assert [e["kind"] for e in evs] == ["text", "tool"]
    assert evs[1]["summary"] == "uv run vlogkit check a.mp4"


def test_translate_tool_result_and_result():
    tr = runner.translate(
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "is_error": True,
                        "content": [{"type": "text", "text": "izin reddedildi"}],
                    }
                ]
            },
        }
    )
    assert tr == [{"kind": "tool_result", "id": "t1", "ok": False, "preview": "izin reddedildi"}]
    res = runner.translate(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "bitti",
            "session_id": "s1",
            "total_cost_usd": 0.1,
            "duration_ms": 5,
            "num_turns": 2,
        }
    )[0]
    assert res["ok"] and res["text"] == "bitti"
    assert runner.translate({"type": "system", "subtype": "hook_started"}) == []


def _block_start(block: dict) -> dict:
    return {
        "type": "stream_event",
        "event": {"type": "content_block_start", "content_block": block},
    }


def test_translate_partial_messages_to_activity():
    # headless mode hides the thinking text: only "a thinking block started" reaches the UI
    think = _block_start({"type": "thinking", "thinking": "", "signature": ""})
    assert runner.translate(think) == [{"kind": "activity", "state": "thinking"}]
    assert runner.translate(_block_start({"type": "text", "text": ""})) == [
        {"kind": "activity", "state": "writing"}
    ]
    assert runner.translate(_block_start({"type": "tool_use", "id": "t", "name": "Bash"})) == [
        {"kind": "activity", "state": "tool", "name": "Bash"}
    ]
    delta = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {}}}
    assert runner.translate(delta) == []


def test_find_outputs_only_existing_allowed_files(tmp_path):
    good = tmp_path / "out.mp4"
    good.write_bytes(b"x")
    text = f"Çıktılar:\n- {good}\n- /etc/passwd.txt\n- {tmp_path}/missing.png\n- `{good}`"
    files = runner.find_outputs(text, [tmp_path])
    assert files == [{"path": str(good), "kind": "video"}]


def test_claude_command_resume_and_env(monkeypatch):
    monkeypatch.setenv("VLOGKIT_CLAUDE", "/bin/echo")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    tools.cache_clear()
    job = runner.Job(
        id="j",
        title="t",
        created=0,
        model="opus[1m]",
        effort="xhigh",
        session_id="abc",
        extra_dirs=["/tmp/x"],
    )
    cmd = runner.claude_command(job)
    assert cmd[:3] == ["/bin/echo", "-p", "--output-format"]  # the message goes to stdin
    assert cmd[cmd.index("--resume") + 1] == "abc"
    assert cmd[cmd.index("--model") + 1] == "opus[1m]"
    assert cmd[cmd.index("--effort") + 1] == "xhigh"
    assert "--include-partial-messages" in cmd
    assert "/tmp/x" in cmd and "--append-system-prompt" in cmd
    # permissions are passed explicitly (project settings are ignored until the folder is trusted)
    assert cmd[cmd.index("--settings") + 1].endswith(".claude/settings.json")
    assert "ANTHROPIC_API_KEY" not in runner.subscription_env()
    tools.cache_clear()


# --------------------------------------------------------------------------- server + fake claude
FAKE = r"""#!{python}
import json, sys
args = sys.argv
line = sys.stdin.readline()  # --input-format stream-json: one JSON line per message
prompt = json.loads(line)["message"]["content"]
resumed = "--resume" in args
out = {out!r}
def emit(o): print(json.dumps(o, ensure_ascii=False), flush=True)
emit({{"type": "system", "subtype": "init", "session_id": "fake-1", "model": "fake", "apiKeySource": "none"}})
def start(kind): emit({{"type": "stream_event", "event": {{"type": "content_block_start", "content_block": {{"type": kind}}}}}})
start("thinking"); start("thinking"); start("text")
emit({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "Başlıyorum"}},
     {{"type": "tool_use", "id": "t1", "name": "Bash", "input": {{"command": "uv run vlogkit check v.mp4"}}}}]}}}})
emit({{"type": "user", "message": {{"content": [{{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}}]}}}})
emit({{"type": "result", "subtype": "success", "is_error": False, "session_id": "fake-1",
      "result": ("Devam turu" if resumed else "Özetle devam" if "Yeni mesaj:" in prompt else "İlk tur")
                + "\n\nÇıktılar:\n- " + out,
      "total_cost_usd": 0.01, "duration_ms": 900, "num_turns": 2}})
sys.stdin.read()  # the studio closes our input after the answer
"""


@pytest.fixture
def server(tmp_path, monkeypatch):
    video = tmp_path / "vlog" / "v.mp4"
    video.parent.mkdir()
    video.write_bytes(b"fake")
    out = tmp_path / "vlog" / "v_EDIT.mp4"
    out.write_bytes(b"fake")
    fake = tmp_path / "claude"
    fake.write_text(FAKE.format(python=sys.executable, out=str(out)))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VLOGKIT_CLAUDE", str(fake))
    monkeypatch.setattr(runner, "claude_session_exists", lambda sid: True)
    tools.cache_clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    app = App(port, jobs_root=tmp_path / "jobs")
    httpd.RequestHandlerClass = make_handler(app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, port, video
    httpd.shutdown()
    tools.cache_clear()


def call(port, path, token=None, method="GET", body=None, host=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
    )
    if token:
        req.add_header("X-Vlogkit-Token", token)
    if host:
        req.add_header("Host", host)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
        return json.loads(raw) if r.headers.get_content_type() == "application/json" else raw


def test_index_embeds_token_and_api_requires_it(server):
    app, port, _ = server
    page = call(port, "/")
    assert app.token.encode() in page
    with pytest.raises(urllib.error.HTTPError) as e:
        call(port, "/api/guide")
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        call(port, "/api/guide", app.token, host="evil.example:80")
    assert e.value.code == 403
    guide = call(port, "/api/guide", app.token)
    assert guide["stages"][0]["prompts"][0]["code"] == "K1"


def test_media_is_restricted(server):
    app, port, _video = server
    with pytest.raises(urllib.error.HTTPError) as e:
        call(port, f"/media?path=/etc/hosts&token={app.token}")  # outside every allowed root
    assert e.value.code == 404


def _wait_done(port, token, jid, timeout=15):
    t = time.time()
    while time.time() - t < timeout:
        job = call(port, f"/api/jobs/{jid}", token)
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_job_end_to_end_with_resume(server):
    app, port, video = server
    jid = call(
        port,
        "/api/jobs",
        app.token,
        "POST",
        {"prompt": "K2 hızlı bakış", "title": "test", "video": str(video)},
    )["id"]
    job = _wait_done(port, app.token, jid)
    assert job["status"] == "done" and job["session_id"] == "fake-1"
    kinds = [e["kind"] for e in job["events"]]
    for k in ("user", "system", "activity", "text", "tool", "tool_result", "result", "outputs"):
        assert k in kinds, k
    # a repeated block start adds nothing new: thinking is shown once, then writing
    states = [e["state"] for e in job["events"] if e["kind"] == "activity"]
    assert states[:2] == ["thinking", "writing"]
    outputs = next(e for e in job["events"] if e["kind"] == "outputs")
    assert outputs["files"][0]["path"].endswith("v_EDIT.mp4")
    # the picked video's folder is outside VLOGS_ROOT -> it is added as an extra dir and servable
    assert call(port, f"/media?path={outputs['files'][0]['path']}&token={app.token}") == b"fake"

    call(port, f"/api/jobs/{jid}/send", app.token, "POST", {"prompt": "Onaylıyorum, derle."})
    job = _wait_done(port, app.token, jid)
    assert job["turns"][1]["result"].startswith("Devam turu")
    sse = call(port, f"/api/jobs/{jid}/events?after=0&token={app.token}")
    assert b"event: end" in sse and b'"kind": "result"' in sse


def test_expired_session_continues_with_a_summary(server, monkeypatch):
    app, port, _ = server
    jid = call(port, "/api/jobs", app.token, "POST", {"prompt": "K2 bak", "title": "t"})["id"]
    _wait_done(port, app.token, jid)
    # Claude Code deleted the transcript (cleanupPeriodDays): no --resume, earlier turns as context
    monkeypatch.setattr(runner, "claude_session_exists", lambda sid: False)
    call(port, f"/api/jobs/{jid}/send", app.token, "POST", {"prompt": "Devam et"})
    job = _wait_done(port, app.token, jid)
    assert job["turns"][1]["result"].startswith("Özetle devam")
    assert any("Eski oturum bulunamadı" in e.get("text", "") for e in job["events"])


def test_pin_delete_and_retention(server, tmp_path):
    app, port, video = server
    ids = [
        call(port, "/api/jobs", app.token, "POST", {"prompt": f"iş {i}", "video": str(video)})["id"]
        for i in range(3)
    ]
    for jid in ids:
        _wait_done(port, app.token, jid)
    call(port, f"/api/jobs/{ids[0]}/pin", app.token, "POST", {"pinned": True})
    assert call(port, "/api/status", app.token)["retention_days"] == 0  # default: keep forever
    # age every job by 10 days, then choose "3 days": only the pinned one survives
    for j in app.store.jobs.values():
        for t in j.turns:
            t.started -= 10 * 86400
            t.ended -= 10 * 86400
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/settings", app.token, "POST", {"retention_days": 5})
    call(port, "/api/settings", app.token, "POST", {"retention_days": 3})
    left = [j["id"] for j in call(port, "/api/jobs", app.token)]
    assert left == [ids[0]]
    # each removed job left its summary next to the footage
    notes = (video.parent / "VLOGKIT-NOTLAR.md").read_text()
    assert notes.count("**1. İstek:**") == 2 and "v_EDIT.mp4" in notes
    res = call(port, f"/api/jobs/{ids[0]}/delete", app.token, "POST")
    assert res["note"].endswith("VLOGKIT-NOTLAR.md")


def test_disk_settings_and_cleanup_endpoints(server, tmp_path, monkeypatch):
    import os

    from vlogkit import disk

    app, port, _ = server
    build, projects = tmp_path / "b", tmp_path / "p"
    (projects / "film").mkdir(parents=True)
    (projects / "film" / "edit.py").write_text("")
    old = build / "film" / "v1" / "base.mov"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x" * (2 << 20))
    t = time.time() - 20 * disk.DAY
    os.utime(old, (t, t))
    monkeypatch.setattr(disk, "units", lambda: disk.scan_all(build, projects))
    st = call(port, "/api/status", app.token)
    assert st["clean_days"] == 0 and st["clean_choices"] == [0, 7, 14, 30]  # by hand by default
    d = call(port, "/api/disk", app.token)
    assert d["days"] == 7 and d["cleanable"] == 2 << 20 and d["files"] == 1
    app._sweep()  # the hourly sweep does nothing while cleaning is by hand
    assert old.exists()
    call(port, "/api/settings", app.token, "POST", {"clean_days": 14})
    assert call(port, "/api/status", app.token)["retention_days"] == 0  # the other setting stays
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/settings", app.token, "POST", {"clean_days": 3})
    job = app.store.create("koşan", None, "acceptEdits", None)
    job.status = "running"
    with pytest.raises(urllib.error.HTTPError):  # a running job may be building from them
        call(port, "/api/disk/clean", app.token, "POST", {"days": 14})
    app._sweep()
    assert old.exists()
    job.status = "done"
    r = call(port, "/api/disk/clean", app.token, "POST", {"days": 14})
    assert r["freed"] == 2 << 20 and not old.exists()


def test_installed_copy_hides_developing_vlogkit_and_reports_setup(server, monkeypatch):
    from vlogkit.ui import server as srv

    app, port, _ = server
    monkeypatch.setattr(srv, "RELEASE", False)  # a developer copy, whatever this checkout is
    stages = [st["id"] for st in call(port, "/api/guide", app.token)["stages"]]
    assert "sistem" in stages and call(port, "/api/status", app.token)["release"] is False
    monkeypatch.setattr(srv, "RELEASE", True)
    stages = [st["id"] for st in call(port, "/api/guide", app.token)["stages"]]
    assert "sistem" not in stages and call(port, "/api/status", app.token)["release"] is True
    assert not [a for a in call(port, "/api/guide", app.token)["addons"] if "Commit" in a]
    d = call(port, "/api/setup", app.token)
    assert set(d) >= {"agents", "steps", "models", "tasks", "release"}
    core = [x["id"] for x in d["steps"] if not x.get("optional")]
    assert core == ["homebrew", "tools", "speech", "library"]
    assert [x["id"] for x in d["steps"] if x.get("optional")] == ["blender", "lib3d", "voice"]
    assert {"claude", "codex"} == set(d["agents"])
    from vlogkit import uninstall, update

    # a developer copy, whatever this checkout is (a clone of the release repo has `.release`)
    monkeypatch.setattr(update, "RELEASE_FILE", update.RELEASE_FILE.parent / ".no-release")
    monkeypatch.setattr(uninstall, "installed", lambda root=None: False)
    u = call(port, "/api/update", app.token)
    assert u["channel"] is False and u["available"] is False  # a developer checkout
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/update", app.token, "POST", {"version": "9.9.9"})
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/setup/model", app.token, "POST", {"id": "x", "action": "dance"})
    u = call(port, "/api/uninstall?mode=app", app.token)
    assert u["allowed"] is False and u["remove"]  # a developer checkout: shown, never run
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/uninstall", app.token, "POST", {"mode": "app"})
    app.upgrading = {"status": "running"}  # an update is being applied: no new work
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/jobs", app.token, "POST", {"prompt": "yeni iş"})
    app.upgrading = {}


SLOW = r"""#!{python}
import json, sys, time
print(json.dumps({{"type": "system", "subtype": "init", "session_id": "slow-1", "model": "fake", "apiKeySource": "none"}}), flush=True)
time.sleep(30)
"""


def test_stop_marks_job_stopped(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text(SLOW.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VLOGKIT_CLAUDE", str(fake))
    tools.cache_clear()
    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("yavaş", None, "acceptEdits", None)
    store.send(job, "bekle")
    t = time.time()
    while not job.session_id and time.time() - t < 10:
        time.sleep(0.05)
    store.stop(job)
    while job.status == "running" and time.time() - t < 10:
        time.sleep(0.05)
    assert job.status == "stopped"
    assert any(e["kind"] == "error" and "Durduruldu" in e["text"] for e in job.events)
    tools.cache_clear()


def test_launcher_detects_no_studio_on_free_port():
    import socket

    from vlogkit.ui.launcher import is_running

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert not is_running(port)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS app bundle")
def test_shortcut_app_bundle(tmp_path):
    from vlogkit.ui.launcher import create_shortcut

    app = create_shortcut(tmp_path, "Test Stüdyo")
    assert (app / "Contents" / "Info.plist").exists()
    icns = app / "Contents" / "Resources" / "applet.icns"
    assert icns.exists() and icns.stat().st_size > 10_000
    script = app / "Contents" / "Resources" / "Scripts" / "main.scpt"
    assert script.exists()


def test_model_labels_follow_the_cli():
    assert runner.model_label("claude-opus-5-5[1m]") == "Opus 5.5 · 1M"
    assert runner.model_label("claude-fable-5-1") == "Fable 5.1"
    assert runner.model_label("claude-sonnet-5") == "Sonnet 5"
    assert runner.model_label("claude-haiku-4-5-20251001") == "Haiku 4.5"
    assert runner.model_label("claude-opus-6") == "Opus 6"  # a future release gets a sane name
    ids = [m["id"] for m in runner.model_options()]
    assert ids[0] == runner.DEFAULT_MODEL and runner.DEFAULT_EFFORT == "high"
    assert "sonnet" in ids  # fallback list until the CLI has answered


def test_invalid_effort_rejected(tmp_path):
    store = runner.JobStore(tmp_path / "jobs")
    with pytest.raises(ValueError):
        store.create("x", None, "acceptEdits", None, effort="turbo")


def test_remember_model_ignores_non_claude_ids(tmp_path):
    runner.remember_model("opus[1m]", "fake")
    assert not runner.MODEL_SEEN.exists()
    runner.remember_model("opus[1m]", "claude-opus-6[1m]")
    assert runner.model_options()[0]["label"] == "Opus 6 · 1M"


INIT = r"""#!{python}
import json, sys
req = json.loads(sys.stdin.readline())
models = [
    {{"value": "default", "displayName": "Default", "resolvedModel": "claude-opus-9"}},
    {{"value": "opus", "displayName": "Opus 9", "description": "d", "resolvedModel": "claude-opus-9",
      "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]}},
    {{"value": "haiku", "displayName": "Haiku 9", "resolvedModel": "claude-haiku-9"}},
]
print(json.dumps({{"type": "system", "subtype": "hook_started"}}), flush=True)
print(json.dumps({{"type": "control_response", "response": {{"subtype": "success",
      "request_id": req["request_id"], "response": {{"models": models}}}}}}), flush=True)
"""


def test_models_come_from_the_cli_menu(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text(INIT.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VLOGKIT_CLAUDE", str(fake))
    tools.cache_clear()
    runner.refresh_claude_models()
    opts = runner.model_options()
    # our 1M default on top, then the CLI's own list without its "default" duplicate
    assert [m["id"] for m in opts] == ["opus[1m]", "opus", "haiku"]
    assert opts[0]["label"] == "Opus 5.5 · 1M" and opts[1]["label"] == "Opus 9"
    job = runner.Job(id="j", title="t", created=0, model="haiku", effort="xhigh")
    assert "--effort" not in runner.claude_command(job)  # Haiku has no effort levels
    job.model, job.effort = "opus", "ultra"
    cmd = runner.claude_command(job)
    assert cmd[cmd.index("--effort") + 1] == "max"  # clamped to the model's highest level
    tools.cache_clear()


def test_locate_dropped_file_by_name_size_and_time(tmp_path):
    from vlogkit.ui.server import locate

    deep = tmp_path / "a" / "b"
    deep.mkdir(parents=True)
    (deep / "klip.mp4").write_bytes(b"x" * 10)
    other = tmp_path / "klip.mp4"  # same name, different size
    other.write_bytes(b"x" * 3)
    roots = ((tmp_path, 3),)
    mtime = (deep / "klip.mp4").stat().st_mtime
    assert locate("klip.mp4", 10, mtime, roots=roots) == str(deep / "klip.mp4")
    assert locate("klip.mp4", 3, None, roots=roots) == str(other)
    assert locate("yok.mp4", 10, None, roots=roots) is None
    assert locate("b", is_dir=True, roots=roots) == str(deep)


def test_upload_and_finish_notification(server, tmp_path, monkeypatch):
    from vlogkit.ui import notify
    from vlogkit.ui import server as srv

    app, port, _ = server
    monkeypatch.setattr(srv, "UPLOAD_DIR", tmp_path / "up")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/upload?name=yeni.mp4", method="PUT", data=b"video"
    )
    req.add_header("X-Vlogkit-Token", app.token)
    with urllib.request.urlopen(req, timeout=10) as r:
        path = json.loads(r.read())["path"]
    assert path.endswith("yeni.mp4") and Path(path).read_bytes() == b"video"
    with pytest.raises(urllib.error.HTTPError):  # only videos
        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/upload?name=x.sh", method="PUT", data=b"rm"
        )
        bad.add_header("X-Vlogkit-Token", app.token)
        urllib.request.urlopen(bad, timeout=10)

    sent = []
    monkeypatch.setattr(notify, "notify", lambda *a: sent.append(a))
    jid = call(port, "/api/jobs", app.token, "POST", {"prompt": "bak", "title": "Kısa bakış"})["id"]
    _wait_done(port, app.token, jid)
    t = time.time()
    while not sent and time.time() - t < 5:
        time.sleep(0.05)
    title, message, url = sent[0]
    assert title == "Bitti: Kısa bakış" and message == "İlk tur" and url.endswith(f"#{jid}")


QUEUE_FAKE = r"""#!{python}
# Like Claude with --input-format stream-json: a message written while it works is taken at
# the next "tool boundary" (here: every 0.1 s of work, unless the work is one long "yavaş" call)
# and replayed; after the answer it waits for more lines until its input is closed.
import json, select, sys, time
def emit(o): print(json.dumps(o, ensure_ascii=False), flush=True)
def take(line):
    msg = json.loads(line)
    if msg.get("type") == "control_request":  # an effort change: "max" is refused here
        level = msg["request"]["settings"]["effortLevel"]
        r = {{"subtype": "error", "error": "kapalı"}} if level == "max" else {{"subtype": "success"}}
        emit({{"type": "control_response", "response": {{"request_id": msg["request_id"], **r}}}})
        return None
    text = msg["message"]["content"]
    emit({{"type": "user", "isReplay": True, "uuid": msg.get("uuid"), "message": {{"role": "user", "content": text}}}})
    if "habersiz" in text:  # something else the CLI replays (a notice): not one of ours
        emit({{"type": "user", "isReplay": True, "uuid": "x-1", "message": {{"role": "user", "content": "?"}}}})
    return text
emit({{"type": "system", "subtype": "init", "session_id": "q-1", "model": "fake", "apiKeySource": "none"}})
line = sys.stdin.readline()
while line:
    first = take(line)
    if first is None:
        line = sys.stdin.readline()
        continue
    texts = [first]
    if "yavaş" in texts[0]:
        time.sleep(30)
    else:
        end = time.time() + 0.8
        while time.time() < end:
            if select.select([sys.stdin], [], [], 0.1)[0]:
                more = sys.stdin.readline()
                taken = take(more) if more else None
                if taken:
                    texts.append(taken)
    emit({{"type": "result", "subtype": "success", "is_error": False, "session_id": "q-1",
          "result": "cevap: " + " + ".join(texts), "total_cost_usd": 0, "duration_ms": 800, "num_turns": 1}})
    line = sys.stdin.readline()
"""


@pytest.fixture
def queue_store(tmp_path, monkeypatch):
    fake = tmp_path / "claude"
    fake.write_text(QUEUE_FAKE.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VLOGKIT_CLAUDE", str(fake))
    monkeypatch.setattr(runner, "claude_session_exists", lambda sid: True)
    tools.cache_clear()
    yield runner.JobStore(tmp_path / "jobs")
    tools.cache_clear()


def _until(pred, timeout=15):
    t = time.time()
    while not pred() and time.time() - t < timeout:
        time.sleep(0.05)
    assert pred()


def test_messages_sent_while_running_join_the_running_turn(queue_store):
    store = queue_store
    job = store.create("kuyruk", None, "acceptEdits", None)
    assert store.send(job, "birinci") is False
    _until(lambda: job.session_id is not None)
    assert store.send(job, "ikinci habersiz") is True and store.send(job, "üçüncü") is True
    _until(lambda: job.status == "done")
    assert len(job.turns) == 1 and job.queue == []
    assert job.turns[0].result == "cevap: birinci + ikinci habersiz + üçüncü"  # one turn, all three
    assert "[İş sürerken eklenen mesaj]\nikinci" in job.turns[0].prompt
    users = [e for e in job.events if e["kind"] == "user"]
    # the stray replay after "ikinci" (not ours) neither showed nor took "üçüncü"'s place
    assert [u["text"] for u in users] == ["birinci", "ikinci habersiz", "üçüncü"]
    assert [u.get("live", False) for u in users] == [False, True, True]
    statuses = [e["status"] for e in job.events if e["kind"] == "status"]
    assert statuses == ["running", "done"]


def test_a_message_taken_after_the_answer_starts_a_new_turn(tmp_path):
    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("tur", None, "acceptEdits", None)
    job.turns.append(runner.Turn(prompt="birinci", started=0))
    job.queue.append({"text": "ikinci", "files": [], "sent": True, "uuid": "u2"})
    job.queue.append({"text": "üçüncü", "files": [], "sent": True, "uuid": "u3"})
    assert store._taken(job, "başka", answered=True) is False  # not ours: nothing moves
    assert store._taken(job, "u2", answered=True)
    assert [t.prompt for t in job.turns] == ["birinci", "ikinci"] and job.turns[0].ended
    assert store._taken(job, "u3", answered=False)
    assert len(job.turns) == 2 and "üçüncü" in job.turns[1].prompt and job.queue == []


def test_a_sent_message_stays_after_a_restart_only_as_a_queued_one(tmp_path):
    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("yeniden", None, "acceptEdits", None)
    job.status = "running"
    job.queue.append({"text": "yolda", "files": [], "sent": True, "uuid": "u1"})
    store.save(job)
    again = runner.JobStore(tmp_path / "jobs").jobs[job.id]
    assert again.status == "interrupted" and again.queue == [{"text": "yolda", "files": []}]


def test_a_message_written_to_claude_cannot_be_unqueued(tmp_path):
    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("geri alma", None, "acceptEdits", None)
    job.queue += [{"text": "yazıldı", "sent": True, "uuid": "u"}, {"text": "bekliyor"}]
    store.unqueue(job, 0)
    store.unqueue(job, 1)
    assert [q["text"] for q in job.queue] == ["yazıldı"]


def test_an_untaken_message_ends_the_run_after_a_while(tmp_path):
    class Pipe:
        closed = False

        def close(self):
            self.closed = True

    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("kayıp", None, "acceptEdits", None)
    pipe = store.live[job.id] = Pipe()
    job.queue.append({"text": "kayboldu", "files": [], "sent": True, "uuid": "u"})
    store._close_input(job, wait=0.05)
    _until(lambda: pipe.closed, timeout=2)  # nothing happened since: Claude never took it


def test_a_file_from_a_new_folder_waits_for_a_new_run(queue_store, tmp_path):
    store = queue_store
    job = store.create("ek", None, "acceptEdits", None)
    store.send(job, "yavaş iş")
    _until(lambda: job.session_id is not None)
    pic = tmp_path / "masaüstü" / "a.png"
    pic.parent.mkdir()
    pic.write_bytes(b"x")
    store.send(job, "şuna bak", [str(pic)])  # its folder is not in the running --add-dir
    assert "sent" not in job.queue[0] and str(pic.parent) in job.extra_dirs
    store.stop(job)
    _until(lambda: job.status == "stopped")


def test_input_stays_open_while_a_message_is_on_its_way(tmp_path):
    class Pipe:
        closed = False

        def close(self):
            self.closed = True

    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("açık", None, "acceptEdits", None)
    pipe = store.live[job.id] = Pipe()
    job.queue.append({"text": "yolda", "files": [], "sent": True})
    store._close_input(job)
    assert not pipe.closed and job.id in store.live
    job.queue.clear()
    store._close_input(job)
    assert pipe.closed and job.id not in store.live


def test_editing_a_message_sets_later_turns_aside_and_starts_fresh(queue_store):
    store = queue_store
    job = store.create("düzenle", None, "acceptEdits", None)
    store.send(job, "birinci")
    _until(lambda: job.status == "done")
    store.send(job, "ikinci")
    _until(lambda: job.status == "done" and len(job.turns) == 2)
    store.emit(job, {"kind": "tool", "name": "Edit", "summary": "/p/edit.py"})  # turn 2 changed it
    store.edit(job, 1, "ikinci ama farklı")
    _until(lambda: job.status == "done")
    assert [t.prompt for t in job.turns] == ["birinci", "ikinci ama farklı"]
    assert job.branches[0]["at"] == 1 and job.branches[0]["turns"][0]["prompt"] == "ikinci"
    got = job.turns[1].result  # the fake answers with what it was sent
    assert "1. istek:\nbirinci" in got and "- /p/edit.py" in got
    assert got.endswith("Düzenlenmiş mesaj:\nikinci ama farklı") and "ikinci\n" not in got
    assert [e["i"] for e in job.events] == list(range(len(job.events)))
    assert [e["text"] for e in job.events if e["kind"] == "user"] == [
        "birinci",
        "ikinci ama farklı",
    ]
    assert all(e["summary"] != "/p/edit.py" for e in job.events if e["kind"] == "tool")
    with pytest.raises(ValueError):
        store.edit(job, 5, "yok")
    job.status = "running"
    with pytest.raises(RuntimeError):
        store.edit(job, 0, "çalışırken")


def test_editing_the_first_message_sends_it_as_written():
    from vlogkit.ui import history

    assert history.branch_context([], "yeni istek", []) == "yeni istek"
    note = history.branch_context([], "yeni", ["a.py", "b.py"])
    assert "- a.py\n- b.py" in note and note.endswith("Düzenlenmiş mesaj:\nyeni")


def test_effort_changes_while_claude_works_and_waits_otherwise(queue_store, monkeypatch):
    store = queue_store
    monkeypatch.setattr(
        runner,
        "model_options",
        lambda: [
            {"id": runner.DEFAULT_MODEL, "efforts": ["low", "medium", "high", "xhigh", "max"]}
        ],
    )
    job = store.create("efor", None, "acceptEdits", None)
    store.send(job, "birinci")
    _until(lambda: job.session_id is not None)
    assert store.set_effort(job, "high") == "now"  # written to the running Claude
    assert store.set_effort(job, "max") == "now"  # this fake refuses max: the thread says so
    _until(lambda: job.status == "done")
    notes = [e["text"] for e in job.events if e["kind"] == "system" and "session_id" not in e]
    assert "Efor: Yüksek, bir sonraki adımdan itibaren." in notes
    assert "Ajan ayarı almadı: kapalı" in notes
    assert job.turns[0].result == "cevap: birinci" and job.effort == "max"
    assert store.set_effort(job, "medium") == "next"  # nothing runs: the next run gets --effort
    assert (
        "--effort" in (cmd := runner.claude_command(job))
        and cmd[cmd.index("--effort") + 1] == "medium"
    )
    with pytest.raises(ValueError):
        store.set_effort(job, "turbo")


def test_a_model_without_levels_keeps_its_effort_for_later(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "model_options", lambda: [{"id": "haiku", "efforts": []}])

    class Pipe:
        def __init__(self):
            self.lines: list[str] = []

        def write(self, s):
            self.lines.append(s)

        def flush(self):
            pass

    store = runner.JobStore(tmp_path / "jobs")
    job = store.create("haiku", None, "acceptEdits", "haiku")
    job.status = "running"
    pipe = store.live[job.id] = Pipe()
    assert store.set_effort(job, "high") == "next" and pipe.lines == []


def test_queue_waits_after_a_stop_and_can_be_sent(queue_store):
    store = queue_store
    job = store.create("durdur", None, "acceptEdits", None)
    store.send(job, "yavaş iş")
    _until(lambda: job.session_id is not None)
    store.send(job, "sonra bunu yap")  # written to Claude, but its long tool call never ends
    store.stop(job)
    _until(lambda: job.status == "stopped")
    assert [q["text"] for q in job.queue] == ["sonra bunu yap"]  # waits after a stop
    assert "sent" not in job.queue[0]  # not taken: it goes out again with the next message
    store.unqueue(job, 5)  # out of range: ignored
    assert store.flush(job) is True
    _until(lambda: job.status == "done")
    assert job.turns[-1].prompt == "sonra bunu yap" and job.queue == []


def test_message_starting_with_a_dash_reaches_claude(queue_store):
    # regression: "- 7 için ..." as an argument was parsed as an unknown CLI option
    store = queue_store
    job = store.create("tire", None, "acceptEdits", None)
    store.send(job, "- birinci not\n- ikinci not")
    _until(lambda: job.status == "done")
    assert job.turns[0].result == "cevap: - birinci not\n- ikinci not"


def test_attachments_go_into_the_message_and_the_user_event(queue_store, tmp_path):
    store = queue_store
    img = tmp_path / "shot.png"
    img.write_bytes(b"png")
    outside = tmp_path / "elsewhere" / "clip.mp4"
    outside.parent.mkdir()
    outside.write_bytes(b"mp4")
    job = store.create("ekler", None, "acceptEdits", None)
    store.send(job, "şuna bak", [str(img)])
    _until(lambda: job.session_id is not None)
    # a file from a folder the running agent may not read: queued, it goes out as the next run
    assert store.send(job, "bir de buna", [str(outside)]) is True
    _until(lambda: job.status == "done" and len(job.turns) == 2)
    first = job.turns[0]
    assert str(img) in first.prompt and "Ekler" in first.prompt and "Read" in first.prompt
    assert str(outside) in job.turns[1].prompt
    users = [e for e in job.events if e["kind"] == "user"]
    assert users[0]["text"] == "şuna bak" and users[0]["files"] == [
        {"path": str(img), "kind": "image"}
    ]
    assert users[1]["files"][0]["kind"] == "video"
    assert str(outside.parent) in job.extra_dirs  # the agent may read that folder


def test_attach_endpoint_stores_images_and_filters_paths(server, tmp_path, monkeypatch):
    from vlogkit.ui import server as srv

    app, port, _ = server
    monkeypatch.setattr(srv, "ATTACH_DIR", tmp_path / "att")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/attach?name=" + urllib.parse.quote("ekran görüntüsü.png"),
        method="PUT",
        data=b"png",
    )
    req.add_header("X-Vlogkit-Token", app.token)
    with urllib.request.urlopen(req, timeout=10) as r:
        got = json.loads(r.read())
    assert got["kind"] == "image" and Path(got["path"]).read_bytes() == b"png"
    assert Path(got["path"]).parent.parent == tmp_path / "att"
    with pytest.raises(urllib.error.HTTPError):
        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/attach?name=x.exe", method="PUT", data=b"x"
        )
        bad.add_header("X-Vlogkit-Token", app.token)
        urllib.request.urlopen(bad, timeout=10)
    # only files the studio may serve are passed on (not /etc/hosts)
    body = {"prompt": "bak", "attachments": [got["path"], "/etc/hosts"]}
    monkeypatch.setattr(app, "media_ok", lambda p: str(p).startswith(str(tmp_path)))
    jid = call(port, "/api/jobs", app.token, "POST", body)["id"]
    job = _wait_done(port, app.token, jid)
    files = next(e for e in job["events"] if e["kind"] == "user")["files"]
    assert [f["path"] for f in files] == [str(Path(got["path"]).resolve())]


def test_a_song_is_attached_under_its_own_name(server, tmp_path, monkeypatch):
    """A song for `vlogkit muzik-ekle`: its name is what the video's license note shows."""
    from vlogkit.ui import server as srv

    app, port, _ = server
    monkeypatch.setattr(srv, "ATTACH_DIR", tmp_path / "att")
    got = []
    for _ in range(2):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/attach?name=" + urllib.parse.quote("Benim Şarkım.mp3"),
            method="PUT",
            data=b"mp3",
        )
        req.add_header("X-Vlogkit-Token", app.token)
        with urllib.request.urlopen(req, timeout=10) as r:
            got.append(json.loads(r.read()))
    paths = [Path(g["path"]) for g in got]
    assert [g["kind"] for g in got] == ["audio", "audio"]
    assert [p.name for p in paths] == ["Benim_Şarkım.mp3"] * 2 and paths[0] != paths[1]
    assert paths[0].read_bytes() == b"mp3"


def test_job_types_use_known_efforts_and_the_4k_addon_waits_for_a_4k_source():
    """The studio's job types (app.js) and the guide's add-ons it treats specially."""
    import re

    from vlogkit import prompts

    js = (Path(runner.__file__).parent / "static" / "app.js").read_text()
    table = js[js.index("const TYPES = [") : js.index("const typeOf")]
    efforts = re.findall(r'effort: "(\w+)"', table)
    ids = re.findall(r'id: "(\w+)"', table)
    assert ids[0] == "auto" and {"vlog", "short", "motion", "pack", "ask"} <= set(ids)
    assert len(efforts) == len(ids) and set(efforts) <= set(runner.EFFORTS)
    assert efforts[0] == runner.DEFAULT_EFFORT  # Otomatik = what a job without a choice gets
    # exactly one 4K add-on, and it says it is conditional (the studio drops it without 4K)
    assert [a for a in prompts.load().addons if re.search(r"\b4K\b", a)] == [
        "Kaynak 4K ise 4K teslim et."
    ]


def test_the_ui_prompt_asks_for_the_goal_first_and_no_fixed_waits():
    assert '"İş türü:"' in runner.UI_SYSTEM_PROMPT
    assert "ilk satırında hedefi" in runner.UI_SYSTEM_PROMPT
    assert "`sleep`" in runner.UI_SYSTEM_PROMPT and "yeniden çağırır" in runner.UI_SYSTEM_PROMPT

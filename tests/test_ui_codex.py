"""vlogkit ui with Codex: `codex exec --json` translation, command line and a fake end-to-end job."""

import json
import stat
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from vlogkit.config import tools
from vlogkit.ui import codex, runner
from vlogkit.ui.server import App, make_handler

# Shapes recorded from codex-cli 0.155 (`codex exec --json`).
STREAM = [
    {"type": "thread.started", "thread_id": "01a0e969-0163-79e0-b976-07ac2f4e523a"},
    {"type": "turn.started"},
    {
        "type": "item.completed",
        "item": {"id": "item_0", "type": "agent_message", "text": "Bakıyorum.\n"},
    },
    {
        "type": "item.started",
        "item": {
            "id": "item_1",
            "type": "command_execution",
            "command": "/bin/zsh -lc 'ls docs'",
            "aggregated_output": "",
            "exit_code": None,
            "status": "in_progress",
        },
    },
    {
        "type": "item.completed",
        "item": {
            "id": "item_1",
            "type": "command_execution",
            "command": "/bin/zsh -lc 'ls docs'",
            "aggregated_output": "prompts.md\nshorts.md\n",
            "exit_code": 0,
            "status": "completed",
        },
    },
    {
        "type": "item.completed",
        "item": {"id": "item_2", "type": "agent_message", "text": "2 dosya var."},
    },
    {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 2}},
]


def test_translator_maps_codex_events():
    tr = codex.Translator(turn=0, model="gpt-6-astra")
    events = [e for obj in STREAM for e in tr(obj)]
    kinds = [e["kind"] for e in events]
    assert kinds == ["system", "activity", "text", "tool", "tool_result", "text", "result"]
    assert (
        events[0]["session_id"].startswith("01a0e969")
        and events[0]["label"] == "Codex · GPT-6 Astra"
    )
    assert events[3] == {"kind": "tool", "id": "0:item_1", "name": "Shell", "summary": "ls docs"}
    assert events[4]["ok"] and "prompts.md" in events[4]["preview"]
    res = events[-1]
    assert (
        res["ok"] and res["text"] == "2 dosya var." and res["session_id"] == events[0]["session_id"]
    )


def test_translator_failed_turn_and_file_change():
    tr = codex.Translator(turn=2, model=None)
    change = {
        "id": "item_3",
        "type": "file_change",
        "changes": [{"path": "/a.py", "kind": "update"}],
        "status": "completed",
    }
    ev = tr({"type": "item.completed", "item": change})
    assert [e["kind"] for e in ev] == ["tool", "tool_result"] and ev[0]["name"] == "Edit"
    assert ev[0]["id"] == "2:item_3"  # Codex item ids restart every turn
    res = tr({"type": "turn.failed", "error": {"message": "usage limit"}})[0]
    assert not res["ok"] and res["text"] == "usage limit"


def test_model_labels():
    assert codex.model_label("gpt-6-astra") == "GPT-6 Astra"
    assert codex.model_label("gpt-5.1-codex-max") == "GPT-5.1 Codex Max"
    assert codex.model_label(None) == "Codex"


def _fake_codex_home(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text('model = "gpt-9"\n')
    levels = lambda *ls: [{"effort": x} for x in ls]  # noqa: E731
    cache = {
        "models": [
            {
                "slug": "gpt-9",
                "display_name": "GPT-9",
                "visibility": "list",
                "priority": 1,
                "supported_reasoning_levels": levels(
                    "low", "medium", "high", "xhigh", "max", "ultra"
                ),
            },
            {
                "slug": "gpt-8",
                "display_name": "GPT-8",
                "visibility": "list",
                "priority": 2,
                "supported_reasoning_levels": levels("low", "medium", "high", "xhigh"),
            },
            {"slug": "hidden", "display_name": "Hidden", "visibility": "hide", "priority": 3},
        ]
    }
    (home / "models_cache.json").write_text(json.dumps(cache))


def test_models_follow_the_codex_menu():
    _fake_codex_home(codex.HOME)
    opts = codex.model_options()
    assert [m["id"] for m in opts] == ["", "gpt-9", "gpt-8"]  # hidden models stay hidden
    assert opts[0]["label"] == "Varsayılan · GPT-9" and "ultra" in opts[0]["efforts"]
    assert codex.effort_for("gpt-8", "max") == "xhigh"  # clamped to what the model supports
    assert codex.effort_for(None, "max") == "max"
    assert codex.clamp_effort([], "max") == "max"


def test_command_sandbox_resume_and_effort(monkeypatch):
    _fake_codex_home(codex.HOME)
    monkeypatch.setenv("VLOGKIT_CODEX", "/bin/echo")
    tools.cache_clear()
    job = runner.Job(id="j", title="t", created=0, engine="codex", effort="max", extra_dirs=["/x"])
    cmd = codex.command(job, "-selam", "KURALLAR")
    assert cmd[:3] == ["/bin/echo", "exec", "--json"]
    assert cmd[-2:] == ["--", "-selam"]  # a prompt starting with "-" is not taken as a flag
    assert 'model_reasoning_effort="max"' in cmd
    assert 'sandbox_mode="workspace-write"' in cmd and "-m" not in cmd
    roots = next(c for c in cmd if c.startswith("sandbox_workspace_write.writable_roots="))
    assert "/x" in roots and ".cache/uv" in roots
    assert any(c.startswith("developer_instructions=") and "KURALLAR" in c for c in cmd)

    job.session_id, job.permission_mode, job.model = "abc", "bypassPermissions", "gpt-8"
    cmd = codex.command(job, "devam", "K")
    assert 'model_reasoning_effort="xhigh"' in cmd
    assert cmd[1:3] == ["exec", "resume"] and cmd[-3:] == ["--", "abc", "devam"]
    assert "--dangerously-bypass-approvals-and-sandbox" in cmd and "sandbox_mode" not in " ".join(
        cmd
    )
    assert cmd[cmd.index("-m") + 1] == "gpt-8"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    assert "OPENAI_API_KEY" not in codex.env()
    tools.cache_clear()


FAKE = r"""#!{python}
import json, sys
args = sys.argv
resumed = "resume" in args
def emit(o): print(json.dumps(o, ensure_ascii=False), flush=True)
emit({{"type": "thread.started", "thread_id": "th-1"}})
emit({{"type": "turn.started"}})
emit({{"type": "item.started", "item": {{"id": "item_0", "type": "command_execution",
      "command": "/bin/zsh -lc 'uv run vlogkit check v.mp4'", "status": "in_progress"}}}})
emit({{"type": "item.completed", "item": {{"id": "item_0", "type": "command_execution",
      "command": "/bin/zsh -lc 'uv run vlogkit check v.mp4'", "aggregated_output": "ok", "exit_code": 0,
      "status": "completed"}}}})
emit({{"type": "item.completed", "item": {{"id": "item_1", "type": "agent_message",
      "text": "Devam turu" if resumed else "İlk tur"}}}})
emit({{"type": "turn.completed", "usage": {{}}}})
"""


@pytest.fixture
def server(tmp_path, monkeypatch):
    fake = tmp_path / "codex"
    fake.write_text(FAKE.format(python=sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VLOGKIT_CODEX", str(fake))
    monkeypatch.setattr(codex, "session_exists", lambda sid: True)
    tools.cache_clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    app = App(port, jobs_root=tmp_path / "jobs")
    httpd.RequestHandlerClass = make_handler(app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, port
    httpd.shutdown()
    tools.cache_clear()


def call(port, path, token, body=None):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
    )
    req.add_header("X-Vlogkit-Token", token)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def wait(port, token, jid):
    t = time.time()
    while time.time() - t < 15:
        job = call(port, f"/api/jobs/{jid}", token)
        if job["status"] != "running":
            return job
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_codex_job_end_to_end(server):
    app, port = server
    status = call(port, "/api/status", app.token)
    assert [e["id"] for e in status["engines"]] == ["claude", "codex"]
    jid = call(port, "/api/jobs", app.token, {"prompt": "bak", "engine": "codex"})["id"]
    job = wait(port, app.token, jid)
    assert job["status"] == "done" and job["engine"] == "codex" and job["model"] is None
    assert job["session_id"] == "th-1" and job["turns"][0]["result"] == "İlk tur"
    call(port, f"/api/jobs/{jid}/send", app.token, {"prompt": "devam"})
    job = wait(port, app.token, jid)
    assert job["turns"][1]["result"] == "Devam turu"
    tools_ = [e for e in job["events"] if e["kind"] == "tool"]
    assert tools_[0]["id"] != tools_[1]["id"]  # same Codex item id, different turns

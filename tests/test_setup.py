"""First run (agents signed in?), the local video model choices and the installed-copy mode."""

import json
import stat
import sys

import pytest

from vlogkit.analysis import localvlm
from vlogkit.config import tools
from vlogkit.ui import setup


@pytest.fixture
def models_here(tmp_path, monkeypatch):
    """A Hugging Face cache and a settings file of our own; only the 4B is downloaded."""
    hub = tmp_path / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    monkeypatch.delenv("VLOGKIT_VLM_MODEL", raising=False)
    monkeypatch.setattr(localvlm, "SETTINGS", tmp_path / "vlm.json")
    snap = localvlm.model_dir(localvlm.CHOICES["qwen3.5-4b"].repo) / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}")
    (snap / "model.safetensors").write_bytes(b"0" * 1000)
    return hub


def test_without_a_pick_the_best_downloaded_model_is_used(models_here, monkeypatch):
    assert localvlm.chosen() == "qwen3.5-4b"
    assert localvlm.current() == "mlx-community/Qwen3.5-4B-MLX-4bit"
    localvlm.choose(None)  # "Yok": no local model even though one is there
    assert localvlm.chosen() is None and localvlm.current() is None
    localvlm.choose("qwen3.5-9b")
    assert localvlm.current() == "mlx-community/Qwen3.5-9B-MLX-4bit"
    assert not localvlm.model_cached()  # picked but not downloaded: not available
    monkeypatch.setenv("VLOGKIT_VLM_MODEL", "x/y")
    assert localvlm.current() == "x/y"
    with pytest.raises(ValueError):
        localvlm.choose("gpt-9")


def test_model_rows_say_what_fits_this_mac(models_here, monkeypatch):
    monkeypatch.setattr(localvlm, "memory_gb", lambda: 8)
    monkeypatch.setattr(setup.disk, "free_bytes", lambda p: 100e9)
    m = setup.models()
    rows = {r["id"]: r for r in m["choices"]}
    assert m["memory_gb"] == 8 and m["selected"] == "qwen3.5-4b"
    assert rows["qwen3.5-2b"]["blocked"] is None and rows["qwen3.5-2b"]["recommended"]
    assert rows["qwen3.5-9b"]["blocked"] == "en az 16 GB bellek ister"
    assert rows["qwen3.5-4b"]["installed"] and rows["qwen3.5-4b"]["selected"]
    assert rows["qwen3.5-4b"]["blocked"] == "en az 16 GB bellek ister"  # here before: says so
    with pytest.raises(RuntimeError, match="kurulmaz: en az 16 GB"):
        setup.install_model("qwen3.5-9b")
    monkeypatch.setattr(setup.disk, "free_bytes", lambda p: 6e9)
    assert setup.blocked("qwen3.5-2b") == "diskte 7 GB boş yer ister"
    setup.remove_model("qwen3.5-4b")
    assert not localvlm.model_dir(localvlm.CHOICES["qwen3.5-4b"].repo).exists()
    assert localvlm.chosen() is None


@pytest.mark.parametrize(
    ("mem", "best", "allowed"),
    [
        (8, "qwen3.5-2b", ["qwen3.5-2b"]),
        (16, "qwen3.5-4b", ["qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b"]),
        (48, "qwen3.5-9b", ["qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b"]),
        (0, None, ["qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b"]),  # unknown: nothing held back
    ],
)
def test_memory_decides_what_installs_and_what_to_recommend(mem, best, allowed):
    assert localvlm.recommended(mem) == best
    assert [k for k in localvlm.CHOICES if localvlm.unfit(k, mem) is None] == allowed


AUTH = r"""#!{python}
import json, sys
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": {logged}, "subscriptionType": "pro"}}))
elif sys.argv[1:3] == ["login", "status"]:
    print("Logged in using ChatGPT" if {logged} else "Not logged in")
    sys.exit(0 if {logged} else 1)
"""


@pytest.mark.parametrize("logged", [True, False])
def test_agents_report_installed_and_signed_in(tmp_path, monkeypatch, logged):
    for name in ("claude", "codex"):
        exe = tmp_path / name
        exe.write_text(AUTH.format(python=sys.executable, logged=logged))
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv(f"VLOGKIT_{name.upper()}", str(exe))
    tools.cache_clear()
    setup._auth_cache.clear()
    try:
        a = setup.agents(fresh=True)
    finally:
        tools.cache_clear()
    assert a["claude"]["installed"] and a["claude"]["ready"] is logged
    assert a["codex"]["ready"] is logged
    if logged:
        assert a["claude"]["plan"] == "pro"


def test_login_opens_terminal_with_the_agents_own_command(monkeypatch, tmp_path):
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("VLOGKIT_CLAUDE", str(exe))
    tools.cache_clear()
    ran = []
    monkeypatch.setattr(setup.subprocess, "run", lambda cmd, **k: ran.append(cmd))
    try:
        setup.open_login("claude")
    finally:
        tools.cache_clear()
    assert ran and ran[0][0] == "osascript" and f"{exe} auth login" in ran[0][-1]
    with pytest.raises(ValueError):
        setup.install_agent("copilot")


def test_with_no_model_in_use_earlier_answers_still_fill_the_log(models_here, tmp_path):
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x")
    cache = tmp_path / "vlm"
    cache.mkdir()
    key9 = localvlm._span_key(0.0, 4.0, "mlx-community/Qwen3.5-9B-MLX-4bit")
    line = {"key": key9, "raw": '{"action": "opens the door", "camera_handling": false}'}
    localvlm._cache_file(clip, cache).write_text(json.dumps(line) + "\n")
    localvlm.choose(None)  # "Yok"
    got = localvlm.cached(clip, [(0.0, 4.0), (4.0, 8.0)], cache)
    assert list(got) == [(0.0, 4.0)] and got[(0.0, 4.0)]["action"] == "opens the door"
    localvlm.choose("qwen3.5-4b")  # another model in use: its own answers only
    assert localvlm.cached(clip, [(0.0, 4.0)], cache) == {}


def test_setup_steps_wait_for_the_step_they_need(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(setup, "_brew", lambda: None)  # no Homebrew yet
    monkeypatch.setattr(setup, "is_admin", lambda: True)
    monkeypatch.setattr(setup, "_library_done", lambda: (3, 40))
    fake = SimpleNamespace(
        ffmpeg=None, whisper_cli=None, aubio=None, whisper_model=tmp_path / "m.bin"
    )
    monkeypatch.setattr(setup, "tools", lambda: fake)
    rows = {r["id"]: r for r in setup.steps() if not r.get("optional")}  # the 3D rows: own test
    assert [r["done"] for r in rows.values()] == [False, False, False, False]
    assert rows["homebrew"]["ready"] and rows["speech"]["ready"]
    assert not rows["tools"]["ready"] and not rows["library"]["ready"]
    with pytest.raises(RuntimeError, match="önce"):
        setup.run_step("tools")
    started = []
    monkeypatch.setattr(setup, "_run_task", lambda name, *a, **k: started.append(name))
    setup.run_step("all")  # without Homebrew only the speech model can start
    assert started == ["step:speech"]
    opened = []
    monkeypatch.setattr(setup, "_terminal", lambda cmd: opened.append(cmd))
    setup.run_step("homebrew")
    assert "Homebrew/install" in opened[0]
    monkeypatch.setattr(setup, "is_admin", lambda: False)
    with pytest.raises(RuntimeError, match="yönetici"):
        setup.run_step("homebrew")
    with pytest.raises(ValueError):
        setup.run_step("dans")


def test_removing_a_model_frees_its_shared_store_files_only(models_here):
    shared = models_here.parent / "blobs"
    shared.mkdir()
    (shared / "ortak").write_bytes(b"t" * 10)  # e.g. the same tokenizer in two models
    (shared / "dort").write_bytes(b"4" * 100)
    (shared / "dokuz").write_bytes(b"9" * 200)

    def model(repo, own):
        blobs = localvlm.model_dir(repo) / "blobs"
        blobs.mkdir(parents=True, exist_ok=True)
        for name in ("ortak", own):
            (blobs / name).symlink_to(shared / name)

    model(localvlm.CHOICES["qwen3.5-4b"].repo, "dort")
    model(localvlm.CHOICES["qwen3.5-9b"].repo, "dokuz")
    assert localvlm.model_size(localvlm.CHOICES["qwen3.5-9b"].repo) == 210
    localvlm.remove_model_files(localvlm.CHOICES["qwen3.5-9b"].repo)
    assert not (shared / "dokuz").exists() and (shared / "ortak").exists()
    assert (shared / "dort").exists() and localvlm.model_dir(
        localvlm.CHOICES["qwen3.5-4b"].repo
    ).exists()


# Homebrew 7 (non-interactive): every bottle is fetched first, then poured one by one.
BREW_LOG = """==> Fetching downloads for: aubio and whisper-cpp
✔︎ Bottle Manifest aubio (0.4.9_6)
✔︎ Bottle Manifest whisper-cpp (1.8.0)
✔︎ Bottle libsndfile (1.2.2_1)
✔︎ Bottle aubio (0.4.9_6)
✔︎ Bottle whisper-cpp (1.8.0)
==> Installing dependencies for aubio: libsndfile
==> Pouring libsndfile--1.2.2_1.arm64_tahoe.bottle.tar.gz
==> Pouring aubio--0.4.9_6.arm64_tahoe.bottle.tar.gz
==> Pouring whisper-cpp--1.8.0.arm64_tahoe.bottle.tar.gz
"""


def test_tools_progress_moves_while_homebrew_downloads():
    task = {"progress": 0.0}
    seen = []
    for line in BREW_LOG.splitlines():
        setup.brew_progress(task, line, total=3)
        seen.append(round(task["progress"], 2))
    assert seen[3] > 0  # the first bottle is in: no more "%0" for the whole download
    assert seen[5] == 0.7  # all downloaded (manifests do not count)
    assert seen[-1] == 0.99 and seen == sorted(seen)
    old = {"progress": 0.0}  # Homebrew before 4.5: fetch and pour per formula
    for line in ("==> Fetching aubio", "==> Downloading https://ghcr.io/x", "==> Pouring aubio--1"):
        setup.brew_progress(old, line, total=1)
    assert old["progress"] == 0.99


def _fake_tools(tmp_path, monkeypatch, **have):
    from types import SimpleNamespace

    fake = SimpleNamespace(
        ffmpeg="/x/ffmpeg" if "ffmpeg" in have else None,
        whisper_cli="/x/whisper-cli" if "whisper" in have else None,
        aubio=None,
        whisper_model=tmp_path / "m.bin",
    )
    monkeypatch.setattr(setup, "tools", lambda: fake)
    monkeypatch.setattr(setup, "ffmpeg_full", lambda exe: have.get("ffmpeg") == "full")
    monkeypatch.setattr("vlogkit.ui.notify.notifier", lambda: None)
    monkeypatch.setattr(setup, "is_admin", lambda: True)
    monkeypatch.setattr(setup, "_library_done", lambda: (3, 40))
    return fake


def test_setup_counts_what_this_mac_has_and_installs_only_the_rest(tmp_path, monkeypatch):
    _fake_tools(tmp_path, monkeypatch, ffmpeg="full", whisper=True)
    monkeypatch.setattr(setup, "_brew", lambda: "/opt/homebrew/bin/brew")
    row = {r["id"]: r for r in setup.steps()}["tools"]
    assert not row["done"] and row["size"] == "~100 MB"
    assert row["detail"] == "Bu Mac'te var: ffmpeg-full, whisper. Eksik: aubio"
    ran = []
    monkeypatch.setattr(setup, "_brew_plan", lambda brew, pk: 4)
    monkeypatch.setattr(setup, "_run_task", lambda name, steps, **k: ran.append(steps))
    setup.run_step("tools")
    assert ran == [[["/opt/homebrew/bin/brew", "install", "aubio", "terminal-notifier"]]]


def test_plain_ffmpeg_is_not_enough_and_tools_without_homebrew_skip_it(tmp_path, monkeypatch):
    fake = _fake_tools(tmp_path, monkeypatch, ffmpeg="plain", whisper=True)
    monkeypatch.setattr(setup, "_brew", lambda: None)
    rows = {r["id"]: r for r in setup.steps()}
    assert "ffmpeg var ama ffmpeg-full değil" in rows["tools"]["detail"]
    assert rows["tools"]["size"] == "~1,5 GB" and not rows["homebrew"]["done"]
    fake.aubio = "/x/aubio"  # everything from elsewhere (MacPorts, an own build): no Homebrew
    monkeypatch.setattr(setup, "ffmpeg_full", lambda exe: True)
    rows = {r["id"]: r for r in setup.steps()}
    assert rows["tools"]["done"] and rows["homebrew"]["done"]
    assert "gerekmiyor" in rows["homebrew"]["detail"]


def test_what_was_here_first_is_remembered_and_left_by_the_uninstaller(
    tmp_path, monkeypatch, models_here
):
    from vlogkit import uninstall

    _fake_tools(tmp_path, monkeypatch, ffmpeg="full")
    monkeypatch.setattr(setup, "WHISPER_MODEL_HOME", tmp_path / "none.bin")
    first = setup.found()
    assert first == {"ffmpeg-full", "mlx-community/Qwen3.5-4B-MLX-4bit"}
    assert json.loads(setup.FOUND.read_text()) == sorted(first)
    monkeypatch.setattr(setup, "tool_status", lambda: dict.fromkeys(setup.BREW_PACKAGES, True))
    assert setup.found() == first  # written once: what vlogkit installs later is not "found"
    assert uninstall._packages() == ["whisper-cpp", "aubio", "terminal-notifier"]
    assert uninstall._models() == []  # the 4B was here before
    monkeypatch.setattr(uninstall, "_brew", lambda: "/b/brew")
    script = uninstall.script("all", tmp_path / "yedek")
    assert "uninstall whisper-cpp aubio terminal-notifier" in script and "ffmpeg-full" not in script


def test_a_whisper_model_already_downloaded_from_hugging_face_is_used(tmp_path, monkeypatch):
    from vlogkit import config

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.delenv("VLOGKIT_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(config, "WHISPER_MODEL_HOME", tmp_path / "ours" / "ggml-large-v3-turbo.bin")
    assert config._whisper_model() == config.WHISPER_MODEL_HOME  # nothing anywhere: ours
    snap = tmp_path / "hub" / "models--ggerganov--whisper.cpp" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "ggml-large-v3-turbo.bin").write_bytes(b"m")
    assert config._whisper_model() == snap / "ggml-large-v3-turbo.bin"
    config.WHISPER_MODEL_HOME.parent.mkdir()
    config.WHISPER_MODEL_HOME.write_bytes(b"m")
    assert config._whisper_model() == config.WHISPER_MODEL_HOME  # ours first


def test_ffmpeg_full_is_told_by_its_filters(tmp_path):
    from vlogkit.config import ffmpeg_full

    def fake(name, filters):
        exe = tmp_path / name
        lines = "".join(f" ... {f} V->V x\\n" for f in filters)
        exe.write_text(f"#!/bin/sh\nprintf '{lines}'\n")
        exe.chmod(0o755)
        return str(exe)

    assert ffmpeg_full(fake("full", ["drawtext", "scdet", "loudnorm"]))
    assert not ffmpeg_full(fake("plain", ["scdet", "loudnorm"]))
    assert not ffmpeg_full(None) and not ffmpeg_full(str(tmp_path / "yok"))

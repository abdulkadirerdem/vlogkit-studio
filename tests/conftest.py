import os

import pytest

from vlogkit.config import tools

# Typer colours its help and errors when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is set (read
# once, when Typer is imported; nothing above imports it). The colour codes split the words the
# CLI tests look for, so the suite runs uncoloured everywhere.
for _var in ("GITHUB_ACTIONS", "FORCE_COLOR", "PY_COLORS"):
    os.environ.pop(_var, None)


def pytest_collection_modifyitems(config, items):
    if tools().ffmpeg:
        return
    skip = pytest.mark.skip(reason="ffmpeg-full not installed")
    for item in items:
        if "ffmpeg" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolated_ui_state(tmp_path, monkeypatch):
    """UI tests never touch the real build/ui or ~/.codex (model caches, labels, sessions)."""
    from vlogkit.ui import codex, runner, setup

    monkeypatch.setattr(runner, "MODEL_SEEN", tmp_path / "models.json")
    monkeypatch.setattr(setup, "FOUND", tmp_path / "found.json")  # what this Mac had before
    monkeypatch.setattr(runner, "MODELS_CACHE", tmp_path / "claude-models.json")
    monkeypatch.setattr(codex, "HOME", tmp_path / "codex-home")  # never the user's ~/.codex
    monkeypatch.setenv("VLOGKIT_NOTIFY", "0")  # no macOS notifications from test jobs
    monkeypatch.setenv("VLOGKIT_CAFFEINATE", "0")

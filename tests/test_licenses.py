"""Licenses of the library media a build used: recorded per step, written next to the video."""

import contextlib
from pathlib import Path
from types import SimpleNamespace

from vlogkit import assets
from vlogkit.export import licenses
from vlogkit.project import Edit


def _use(asset_id):
    """Resolve an asset the way a project does (it may not be fetched on this machine)."""
    with contextlib.suppress(FileNotFoundError):
        assets.path(asset_id)


def test_recording_collects_ids_and_nests():
    with assets.recording() as outer:
        _use("orchestral_trap_bertsz")
        with assets.recording() as inner:
            _use("swiss_view_tvari")
    assert inner == {"swiss_view_tvari"}
    assert outer == {"orchestral_trap_bertsz", "swiss_view_tvari"}
    _use("swiss_view_tvari")  # outside a recording: nothing is kept, nothing breaks


def test_each_step_keeps_its_own_record(tmp_path):
    licenses.record(tmp_path, "audio", {"swiss_view_tvari", "orchestral_trap_bertsz"})
    licenses.record(tmp_path, "base", {"ice_cube_blue"})
    licenses.record(tmp_path, "audio", {"swiss_view_tvari"})  # a rebuilt step replaces its own
    assert licenses.used(tmp_path) == ["ice_cube_blue", "swiss_view_tvari"]
    assert licenses.used(tmp_path / "yok") == []


def test_note_lists_music_first_with_page_check_date_and_dispute(tmp_path):
    items = licenses.entries(["ice_cube_blue", "swiss_view_tvari", "kaldirildi"])
    assert [e["id"] for e in items] == ["swiss_view_tvari", "ice_cube_blue"]
    md = licenses.render_md("v_EDIT.mp4", items)
    assert "| swiss_view_tvari | müzik | TVARI | Pixabay Content License |" in md
    assert "2026-09-29" in md and "## İtiraz metni" in md
    dispute = licenses.dispute_text("v_EDIT.mp4", items)
    assert "pixabay.com/music/beats-tvari-swiss-view-163808" in dispute
    assert "ice_cube_blue" not in dispute  # the claim is about the music


def test_a_build_records_what_its_steps_used_and_writes_the_note(tmp_path, monkeypatch):
    work, out = tmp_path / "w", tmp_path / "v_EDIT.mp4"
    work.mkdir()
    calls = []

    def step_audio():
        calls.append("audio")
        assets.manifest()["swiss_view_tvari"]  # a plain lookup is not a use
        _use("swiss_view_tvari")

    edit = SimpleNamespace(
        ctx=SimpleNamespace(work=work),
        output_path=out,
        plan_steps=lambda steps: list(steps),
        space_needed=lambda steps: 0.0,
        _step_audio=step_audio,
        _step_overlay=lambda: calls.append("overlay"),
    )
    monkeypatch.setattr("vlogkit.disk.ensure", lambda need, where: None)
    Edit.run(edit, ["overlay", "audio"])
    assert calls == ["overlay", "audio"]
    assert licenses.used(work) == ["swiss_view_tvari"]
    note = licenses.write(edit)
    assert note == tmp_path / "v_EDIT.lisans.md" and "swiss_view_tvari" in note.read_text()
    licenses.record(work, "audio", set())  # the music left the edit: the note goes too
    assert licenses.write(edit) is None and not note.exists()


def test_a_local_manifest_adds_to_the_shipped_one(tmp_path, monkeypatch):
    local = tmp_path / "manifest.local.toml"
    local.write_text(
        '[[asset]]\nid = "benim_muzigim"\nkind = "music"\nfile = "music/b.mp3"\nurl = "u"\n'
        'page = "p"\nlicense = "CC0-1.0"\nauthor = "ben"\nattribution = false\n'
    )
    monkeypatch.setattr(assets, "MANIFEST_LOCAL", local)
    assets.manifest.cache_clear()
    try:
        m = assets.manifest()
        assert "benim_muzigim" in m and "swiss_view_tvari" in m
    finally:
        assets.manifest.cache_clear()


def test_sidecar_name():
    assert licenses.sidecar(Path("/x/a_EDIT_v2.mp4")) == Path("/x/a_EDIT_v2.lisans.md")

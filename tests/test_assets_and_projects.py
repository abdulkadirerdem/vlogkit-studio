from vlogkit import assets, project
from vlogkit.project import list_projects

ALLOWED = {"CC0-1.0", "Pixabay Content License", "Pexels License"}


def test_manifest_is_complete_and_licensed():
    m = assets.manifest()
    assert len(m) >= 20
    for a in m.values():
        assert a.license in ALLOWED, a.id
        assert a.url.startswith("https://") and a.page.startswith("https://"), a.id
        assert a.kind in {"sfx", "stock", "music"} and a.file.startswith(f"{a.kind}/"), a.id


def test_projects_discovered(tmp_path, monkeypatch):
    """Every projects/<name>/edit.py is a project; the template and other _folders are not.
    (The user's own projects stay out of the repo, so the test builds its own.)"""
    for name in ("gezi-short01", "_template", "_taslak"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "edit.py").write_text("# proje\n")
    (tmp_path / "bos").mkdir()  # no edit.py: not a project
    monkeypatch.setattr(project, "PROJECTS_DIR", tmp_path)
    assert list_projects() == ["gezi-short01"]

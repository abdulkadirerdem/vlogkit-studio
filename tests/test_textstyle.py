"""Fonts and text styles: the bundled fonts, presets, the project setting, the CLI and the
Studio picker."""

import json
import shutil

import pytest
from PIL import Image

from vlogkit.graphics import textstyle as ts
from vlogkit.graphics.captions import HookTitle, styled
from vlogkit.graphics.elements import Karaoke, caption
from vlogkit.graphics.render import compose_frame
from vlogkit.graphics.style import VERTICAL, font
from vlogkit.graphics.text import measure, render_line

EDIT_PY = """
from vlogkit.graphics.elements import caption
from vlogkit.project import Edit

class E(Edit):
    variants = ("v1", "v2")
    nframes = 30
    def build_base(self, out): ...
    def audio(self): ...
    def elements(self):
        return [caption("Göle [5 saat] kaldı", 0, 1)]

EDIT = E
"""


@pytest.fixture
def user_fonts(tmp_path, monkeypatch):
    d = tmp_path / "user-fonts"
    monkeypatch.setattr(ts, "USER_FONTS_DIR", d)
    return d


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "projects" / "deneme"
    p.mkdir(parents=True)
    (p / "edit.py").write_text(EDIT_PY)
    return p


def same(a: Image.Image, b: Image.Image) -> bool:
    return a.size == b.size and a.tobytes() == b.tobytes()


def test_default_is_the_house_look():
    assert ts.resolve(None) == ts.DEFAULT == ts.PRESETS["klasik"].style == ts.TextStyle()
    assert ts.current() == ts.DEFAULT
    assert ts.DEFAULT.font_for("ExtraBold", 84) is font("ExtraBold", 84)  # the same Montserrat
    plain = render_line("Göle [5 saat] kaldı", 84)
    with ts.using("klasik"):
        assert same(render_line("Göle [5 saat] kaldı", 84), plain)


@pytest.mark.parametrize("fid", list(ts.BUNDLED))
def test_bundled_fonts_draw_turkish(fid):
    fam = ts.BUNDLED[fid]
    for name in set(fam.files.values()):
        assert (fam.folder / name).is_file()
    lic = ts.FONTS_DIR / (
        "OFL.txt" if fid == "montserrat" else f"{fam.path().stem.split('-')[0]}-OFL.txt"
    )
    assert lic.is_file() and "Open Font License" in lic.read_text()
    assert ts.missing_glyphs(fam) == ""
    with ts.using({"font": fid}):
        assert render_line("Işık İğne Şöyle çğıöşü", 84).getbbox()


def test_missing_glyphs_are_found():
    assert ts.missing_glyphs(ts.MONTSERRAT, "a漢b") == "漢"


@pytest.mark.parametrize("pid", list(ts.PRESETS))
def test_every_preset_draws_captions_titles_and_karaoke(pid):
    with ts.using(pid):
        els = [
            HookTitle("Göle [5 saat] kaldı", 0, 2),
            caption("Işık söndü\n[ŞÖÇÜĞİ] ığüşöç", 0, 2),
            styled("karaoke", "Çadırı kurduk ışıklar", 0, 2),
        ]
    for el in els:
        assert compose_frame([el], 1.5, VERTICAL.size).getbbox()


def test_style_changes_the_pixels_and_using_restores():
    plain = render_line("Göle 5 saat", 84)
    with ts.using("neon") as st:
        assert st.font == "nunito" and st.shadow == "glow"
        assert not same(render_line("Göle 5 saat", 84), plain)
        with ts.using({"font": "anton"}):
            assert ts.current().font == "anton"
        assert ts.current() is st
    with pytest.raises(RuntimeError), ts.using("kutulu"):
        raise RuntimeError
    assert ts.current() == ts.DEFAULT
    assert same(render_line("Göle 5 saat", 84), plain)


def test_resolve_overrides_and_errors():
    st = ts.resolve({"stil": "Kalın kontur", "font": "Bebas Neue", "color": "#FFD23F", "box": 0.5})
    assert st.font == "bebas" and st.color == (255, 210, 63, 255) and st.box == 0.5
    assert st.outline == ts.PRESETS["kalin-kontur"].style.outline
    for bad in ({"stil": "yok"}, {"font": "yok"}, {"renk": "#fff"}, {"shadow": "bulanık"}):
        with pytest.raises(ValueError):
            ts.resolve(bad)


def test_case_is_turkish():
    with ts.using({"case": "upper"}):
        up = render_line("ışık iğne", 84, shadow=False)
    assert same(up, render_line("IŞIK İĞNE", 84, shadow=False))
    with ts.using({"case": "lower"}):
        assert same(
            render_line("IŞIK İĞNE", 84, shadow=False), render_line("ışık iğne", 84, shadow=False)
        )


def test_measure_follows_the_style():
    with ts.using("manset"):
        wide = measure("Göle", 84)
        k = Karaoke([[("Göle", 0.0), ("kaldı", 0.3)]], 1.0)
    assert wide != measure("Göle", 84)
    assert compose_frame([k], 0.5, VERTICAL.size).getbbox()


def test_element_override_beats_the_project_style():
    with ts.using("neon"):
        own = caption("Göle", 0, 1, yazi="klasik").img
        hook = HookTitle("Göle", 0, 1, yazi="klasik").img
    assert same(own, caption("Göle", 0, 1).img)
    assert same(hook, HookTitle("Göle", 0, 1).img)


def test_project_setting_restyles_every_element(proj):
    from vlogkit import project

    e = project.load(str(proj))
    assert e.text_style == ts.DEFAULT
    plain = e.elements()[0].img

    ts.write_setting(proj, font="anton", stil="kalin-kontur")
    ts.write_setting(proj, stil="neon", variant="v2")
    data = json.loads((proj / "yazi.json").read_text())
    assert data == {"font": "anton", "stil": "kalin-kontur", "varyant": {"v2": {"stil": "neon"}}}

    e = project.load(str(proj))
    assert e.text_style.font == "anton" and e.text_style.outline == 2.0
    styled_img = e.elements()[0].img
    assert not same(styled_img, plain)
    assert ts.describe(e.text_style) == "Anton · Kalın kontur"

    v2 = project.load(str(proj), "v2")
    assert v2.text_style == ts.resolve({"font": "anton", "stil": "neon"})

    ts.write_setting(proj, font="", stil="")
    assert json.loads((proj / "yazi.json").read_text()) == {"varyant": {"v2": {"stil": "neon"}}}
    assert project.load(str(proj)).text_style == ts.DEFAULT
    ts.use(None)


def test_user_fonts(user_fonts, tmp_path):
    src = tmp_path / "Benim Fontum.ttf"
    shutil.copyfile(ts.FONTS_DIR / "Anton-Regular.ttf", src)
    fam, missing = ts.add_user_font(src)
    assert fam.id == "benim-fontum" and fam.user and missing == ""
    assert (user_fonts / "Benim Fontum.ttf").is_file()
    assert "benim-fontum" in ts.families()
    with ts.using({"font": "benim-fontum"}):
        assert render_line("Işık", 84).getbbox()
    bad = tmp_path / "bozuk.ttf"
    bad.write_bytes(b"not a font")
    with pytest.raises(ValueError):
        ts.add_user_font(bad)
    assert not (user_fonts / "bozuk.ttf").exists()
    with pytest.raises(ValueError):
        ts.add_user_font(tmp_path / "notlar.txt", b"x")


def test_preview_sheet(tmp_path):
    pages = ts.sheet(tmp_path / "yazi.jpg")
    assert [p.name for p in pages] == ["yazi_stiller.jpg", "yazi_fontlar.jpg"]
    assert all(Image.open(p).width > 800 for p in pages)
    assert ts.frame({"stil": "tiktok"}).size == VERTICAL.size


def test_cli_lists_renders_and_sets(proj, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from vlogkit import cli

    monkeypatch.setattr(cli, "BUILD_DIR", tmp_path / "build")
    r = CliRunner().invoke(cli.app, ["yazi"])
    assert r.exit_code == 0, r.output
    assert "anton" in r.output and "kalin-kontur" in r.output
    assert (tmp_path / "build" / "yazi" / "yazi_stiller.jpg").is_file()

    r = CliRunner().invoke(cli.app, ["yazi", str(proj), "--font", "pacifico", "--stil", "minimal"])
    assert r.exit_code == 0, r.output
    assert json.loads((proj / "yazi.json").read_text()) == {"font": "pacifico", "stil": "minimal"}
    assert "Pacifico · Minimal" in r.output
    assert (tmp_path / "build" / "yazi" / "yazi_deneme_secim.jpg").is_file()
    ts.use(None)


def test_studio_picker(proj, tmp_path, monkeypatch, user_fonts):
    from vlogkit.export import timeline
    from vlogkit.ui import yazi

    video = tmp_path / "v.mp4"
    video.write_bytes(b"")
    monkeypatch.setattr(yazi, "PROJECTS_DIR", proj.parent)
    monkeypatch.setattr(yazi, "PREVIEW_DIR", tmp_path / "prev")
    monkeypatch.setattr(timeline, "load", lambda v: {"project": "deneme", "variant": "v2"})

    info = yazi.info(video)
    assert info["project"] == "deneme" and info["stil"] == "klasik" and info["font"] == ""
    assert {f["id"] for f in info["fonts"]} >= set(ts.BUNDLED)
    assert len(info["presets"]) == len(ts.PRESETS)

    for kind, font_id, stil in (
        ("stil", "", "neon"),
        ("stil", "anton", "kutulu"),
        ("font", "bebas", ""),
    ):
        out = yazi.preview(kind, font_id, stil)
        assert out.is_file() and Image.open(out).size[0] > 200

    r = yazi.apply(video, "anton", "tiktok", variant_only=True)
    assert r["label"] == "Anton · TikTok kutusu"
    assert "vlogkit build deneme -v v2 -s overlay -s compose" in r["prompt"]
    assert json.loads((proj / "yazi.json").read_text()) == {
        "varyant": {"v2": {"font": "anton", "stil": "tiktok"}}
    }
    added = yazi.add_font("x.otf", (ts.FONTS_DIR / "Bangers-Regular.ttf").read_bytes())
    assert added["id"] == "x" and added["missing"] == ""

    monkeypatch.setattr(timeline, "load", lambda v: None)
    assert yazi.info(video)["project"] is None
    with pytest.raises(ValueError):
        yazi.apply(video, "anton", "neon")

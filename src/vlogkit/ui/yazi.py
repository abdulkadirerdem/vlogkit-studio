"""The Studio's "Yazı stili" picker: the fonts and presets with previews drawn on a frame of the
video's picture, and applying one to the video's project (its yazi.json), then asking the agent
to rebuild the text layer."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from vlogkit.config import BUILD_DIR, PROJECTS_DIR
from vlogkit.graphics import textstyle as ts

PREVIEW_DIR = BUILD_DIR / "ui" / "yazi"
MAX_FONT_BYTES = 40 << 20
_lock = threading.Lock()  # the text style is process-wide: one preview is drawn at a time


def project_of(video: Path) -> tuple[Path, str] | None:
    """(project folder, variant) of a video a vlogkit build made, from its timeline data."""
    from vlogkit.export import timeline

    data = timeline.load(video) or {}
    name, variant = data.get("project"), data.get("variant")
    if not name or "/" in name or name.startswith("."):
        return None
    pdir = PROJECTS_DIR / name
    if not (pdir / "edit.py").is_file():
        return None
    return pdir, variant or ""


def _choice(pdir: Path, variant: str) -> dict:
    spec = ts.for_project(pdir, variant)
    style = ts.resolve(spec)
    stil = ts.preset_id(spec["stil"]) if spec.get("stil") else "klasik"
    own = ts.family(spec["font"]).id if spec.get("font") else ""
    return {"font": own, "shown_font": style.font, "stil": stil, "label": ts.describe(style)}


def info(video: Path) -> dict:
    """What the picker shows for the video: its project, the current choice, the options."""
    found = project_of(video)
    out: dict = {"project": None}
    if found:
        pdir, variant = found
        out = {"project": pdir.name, "variant": variant, **_choice(pdir, variant)}
    out["fonts"] = [
        {
            "id": f.id,
            "name": f.name,
            "kind": f.kind,
            "user": f.user,
            "missing": ts.missing_glyphs(f),
        }
        for f in ts.families().values()
    ]
    out["presets"] = [
        {"id": pid, "name": p.name, "desc": p.desc, "font": p.style.font}
        for pid, p in ts.PRESETS.items()
    ]
    return out


def _key(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def picture_of(video: Path) -> Path | None:
    """The video's picture without its text: the build's base.mov (the delivered video has the
    old text burned in)."""
    found = project_of(video)
    if not found:
        return None
    base = BUILD_DIR / found[0].name / found[1] / "base.mov"
    return base if base.is_file() else None


def _background(video: Path | None):
    """A frame from a third of the way into the video's picture (cached), or None."""
    pic = picture_of(video) if video else None
    if pic is None:
        return None
    from PIL import Image

    from vlogkit.ff import extract_frame, probe

    st = pic.stat()
    out = PREVIEW_DIR / "frames" / f"{_key(pic, st.st_size, st.st_mtime)}.png"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        extract_frame(pic, probe(pic).duration / 3, out)
    return Image.open(out)


def preview(kind: str, font: str, stil: str = "", video: Path | None = None) -> Path:
    """A cached preview image: kind "stil" = a vertical frame with the hook title and a caption
    in the preset (in font, or the preset's own), "font" = one line of Turkish sample text."""
    from PIL import Image

    if not font and kind == "stil":
        font = ts.PRESETS[ts.preset_id(stil or "klasik")].style.font
    fam = ts.family(font)
    mtime = fam.path().stat().st_mtime
    if kind == "font":
        out = PREVIEW_DIR / f"font_{_key(fam.id, mtime)}.jpg"
    elif kind == "stil":
        stil = ts.preset_id(stil or "klasik")
        pic = picture_of(video) if video else None
        vkey = _key(pic, pic.stat().st_mtime) if pic else "-"
        out = PREVIEW_DIR / f"stil_{_key(fam.id, mtime, stil, vkey)}.jpg"
    else:
        raise ValueError(f"önizleme türü: {kind}")
    with _lock:
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            if kind == "font":
                img = ts.font_strip({"font": fam.id}, width=600)
            else:
                img = ts.frame({"font": fam.id, "stil": stil}, background=_background(video))
                img = img.resize((216, 384), Image.LANCZOS)
            img.save(out, quality=88)
    return out


def apply(video: Path, font: str, stil: str, variant_only: bool = False) -> dict:
    """Write the choice into the video's project and the message that asks for the rebuild.
    An empty font means the preset's own."""
    found = project_of(video)
    if not found:
        raise ValueError("bu video bir vlogkit projesinden derlenmemiş")
    pdir, variant = found
    target = variant if variant_only and variant else None
    with _lock:
        ts.write_setting(pdir, font, stil, target)
    choice = _choice(pdir, variant)
    where = f", yalnız {variant} varyantı" if target else ""
    v = f" -v {variant}" if variant else ""
    prompt = (
        f"Yazı stili: {choice['label']} (projects/{pdir.name}/{ts.SETTING_FILE} güncellendi"
        f"{where}). Bu videonun ({video.name}) yazılarını yeni stille yeniden derle: "
        f"`uv run vlogkit build {pdir.name}{v} -s overlay -s compose`, sonra review. "
        "Başka bir şeyi değiştirme."
    )
    return {**choice, "project": pdir.name, "file": str(ts.setting_path(pdir)), "prompt": prompt}


def add_font(name: str, data: bytes) -> dict:
    """A .ttf/.otf the user dropped into the picker -> the user fonts folder."""
    if len(data) > MAX_FONT_BYTES:
        raise ValueError("font dosyası çok büyük")
    with _lock:
        fam, missing = ts.add_user_font(Path(Path(name).name), data)
    return {"id": fam.id, "name": fam.name, "missing": missing}

"""Fonts and text styles of the words in a video (captions, titles, subtitles, cards).

A text style bundles the font, weight, fill and accent colour, outline, shadow, the box behind
each line, letter case and letter spacing. One file in the project folder picks it for the whole
video, projects/<name>/yazi.json:

    {"font": "anton", "stil": "kalin-kontur"}

`stil` is a preset (PRESETS), `font` a family (families(): the bundled ones plus the user's own
.ttf/.otf in USER_FONTS_DIR); either may be left out. Any TextStyle field overrides the preset
("color": "#FFD23F", "outline": 1.5, "case": "upper") and "varyant": {"v2": {...}} changes it for
one variant. `project.load` applies it before the edit builds its elements, so one line restyles
every text element of that video. Without the file every element looks as it always did
(`klasik` in Montserrat).

One element in another style: `caption(..., yazi="neon")`, or build it inside
`with textstyle.using({"font": "pacifico"}):`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from vlogkit.config import FONTS_DIR, USER_FONTS_DIR
from vlogkit.graphics.style import ACCENT, BLACK, WHITE, font, tr_upper

FONT_EXT = (".ttf", ".otf")
SETTING_FILE = "yazi.json"
TURKISH = "çğıİöşüÇĞÖŞÜIi"
WEIGHTS = ("Thin", "ExtraLight", "Light", "Regular", "Medium", "SemiBold", "Bold", "ExtraBold",
           "Black")  # fmt: skip

RGBA = tuple[int, int, int, int]


@dataclass(frozen=True)
class Family:
    """A font family: weight name -> file. A family with one file uses it for every weight; a
    variable font picks the named instance of the weight (Nunito "Black")."""

    id: str
    name: str
    kind: str
    files: dict[str, str]
    scale: float = 1.0
    folder: Path = FONTS_DIR
    license: str = "OFL-1.1"
    user: bool = False

    def resolve(self, weight: str) -> tuple[Path, str | None]:
        """(file, variable-font instance name) for a Montserrat weight name."""
        upright = weight.replace("Italic", "") or "Regular"
        name = self.files.get(weight) or self.files.get(upright)
        if name is None:
            have = [w for w in WEIGHTS if w in self.files]
            if have:
                want = WEIGHTS.index(upright) if upright in WEIGHTS else WEIGHTS.index("Bold")
                name = self.files[min(have, key=lambda w: abs(WEIGHTS.index(w) - want))]
            else:
                name = next(iter(self.files.values()))
        return self.folder / name, upright

    def path(self, weight: str = "ExtraBold") -> Path:
        return self.resolve(weight)[0]


MONTSERRAT = Family(
    "montserrat",
    "Montserrat",
    "Geometrik, kalın: vlogkit'in ev fontu",
    {w: f"Montserrat-{w}.ttf" for w in
     ("SemiBold", "ExtraBold", "ExtraBoldItalic", "Black", "BlackItalic")},
)  # fmt: skip

BUNDLED: dict[str, Family] = {
    f.id: f
    for f in (
        MONTSERRAT,
        Family("anton", "Anton", "Dar ve çok kalın: TikTok başlığı, meme yazısı",
               {"Regular": "Anton-Regular.ttf"}, scale=1.1),
        Family("bebas", "Bebas Neue", "Dar, hep büyük harf: manşet, sayı, etiket",
               {"Regular": "BebasNeue-Regular.ttf"}, scale=1.2),
        Family("archivo", "Archivo Black", "Geniş ve ağır: yüksek sesle söylenen tek cümle",
               {"Regular": "ArchivoBlack-Regular.ttf"}, scale=0.96),
        Family("nunito", "Nunito", "Yuvarlak uçlu, sıcak: günlük vlog, sakin anlatım",
               {"Regular": "Nunito-Variable.ttf"}, scale=1.0),
        Family("pacifico", "Pacifico", "El yazısı (script): tatil, yemek, duygu",
               {"Regular": "Pacifico-Regular.ttf"}, scale=0.95),
        Family("caveat", "Caveat Brush", "Keçeli kalem el yazısı: not, iç ses, şaka",
               {"Regular": "CaveatBrush-Regular.ttf"}, scale=1.25),
        Family("dmserif", "DM Serif Display", "Tırnaklı (serif), zarif: estetik vlog, belgesel",
               {"Regular": "DMSerifDisplay-Regular.ttf"}, scale=1.08),
        Family("courier", "Courier Prime", "Daktilo: tarih, saat, günlük, anı",
               {"Regular": "CourierPrime-Regular.ttf", "Bold": "CourierPrime-Bold.ttf"},
               scale=1.0),
        Family("bangers", "Bangers", "Çizgi roman: komik an, efekt yazısı",
               {"Regular": "Bangers-Regular.ttf"}, scale=1.1),
    )
}  # fmt: skip


def _slug(text: str) -> str:
    table = str.maketrans("çğıİöşüÇĞÖŞÜ", "cgiiosucgosu")
    return re.sub(r"[^a-z0-9]+", "-", text.translate(table).lower()).strip("-")


def user_families() -> dict[str, Family]:
    """The user's own fonts: every .ttf/.otf in USER_FONTS_DIR is a family of one file."""
    out: dict[str, Family] = {}
    if not USER_FONTS_DIR.is_dir():
        return out
    for p in sorted(USER_FONTS_DIR.iterdir()):
        if p.suffix.lower() not in FONT_EXT or p.name.startswith("."):
            continue
        fid = _slug(p.stem) or "font"
        if fid in BUNDLED or fid in out:
            fid = f"kendi-{fid}"
        out[fid] = Family(
            fid, p.stem, "Kendi fontun", {"Regular": p.name}, scale=0.0, folder=p.parent,
            license="kullanıcının", user=True,
        )  # fmt: skip
    return out


def families() -> dict[str, Family]:
    return {**BUNDLED, **user_families()}


def family(fid: str) -> Family:
    """A family by id or name ("bebas", "Bebas Neue")."""
    fams = families()
    if fid in fams:
        return fams[fid]
    key = _slug(fid)
    for f in fams.values():
        if key in (f.id, _slug(f.name)):
            return f
    raise ValueError(f"font yok: {fid} (seçenekler: {', '.join(fams)})")


@cache
def _truetype(path: str, size: int, instance: str | None, mtime: float) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size)
    if instance:
        try:
            names = [n.decode() if isinstance(n, bytes) else n for n in f.get_variation_names()]
        except OSError:
            names = []
        if instance in names:
            f.set_variation_by_name(instance)
        elif names:
            f.set_variation_by_name(names[-1] if instance in ("Black", "ExtraBold") else names[0])
    return f


@cache
def _auto_scale(path: str, mtime: float) -> float:
    """How much bigger a user's font is drawn so its capitals match Montserrat ExtraBold's."""
    ref = font("ExtraBold", 200).getbbox("H")
    own = ImageFont.truetype(path, 200).getbbox("H")
    h = own[3] - own[1]
    return 1.0 if h <= 0 else max(0.75, min(1.4, (ref[3] - ref[1]) / h))


def family_font(fam: Family, weight: str, size: int) -> ImageFont.FreeTypeFont:
    if fam is MONTSERRAT:
        return font(weight, size)
    path, instance = fam.resolve(weight)
    mtime = path.stat().st_mtime
    scale = fam.scale or _auto_scale(str(path), mtime)
    return _truetype(str(path), max(1, round(size * scale)), instance, mtime)


@dataclass(frozen=True)
class TextStyle:
    """How text is drawn. outline multiplies the outline width each element asks for (0 = none);
    shadow: soft | hard | glow | none; box: opacity of a rounded box behind each line (0 = none);
    case: "" | upper | lower (the Turkish way); tracking: extra letter spacing, share of the size;
    weight: one weight for all text ("" = each element's own)."""

    font: str = "montserrat"
    weight: str = ""
    color: RGBA = WHITE
    accent: RGBA = ACCENT
    outline: float = 1.0
    outline_color: RGBA = BLACK
    shadow: str = "soft"
    shadow_color: RGBA = BLACK
    shadow_alpha: float = 0.6
    box: float = 0.0
    box_color: RGBA = BLACK
    case: str = ""
    tracking: float = 0.0

    @property
    def family(self) -> Family:
        return family(self.font)

    def font_for(self, weight: str, size: int) -> ImageFont.FreeTypeFont:
        if self.weight:
            weight = self.weight + ("Italic" if "Italic" in weight else "")
        return family_font(self.family, weight, size)

    def cased(self, text: str) -> str:
        if self.case == "upper":
            return tr_upper(text)
        if self.case == "lower":
            return text.replace("I", "ı").replace("İ", "i").lower()
        return text


@dataclass(frozen=True)
class Preset:
    name: str
    desc: str
    style: TextStyle


PINK = (255, 64, 190, 255)
PRESETS: dict[str, Preset] = {
    "klasik": Preset(
        "Klasik", "Beyaz yazı, siyah kontur, yumuşak gölge, [vurgu] sarı: vlogkit'in ev stili",
        TextStyle(),
    ),
    "kalin-kontur": Preset(
        "Kalın kontur", "Dar kalın font, çok kalın siyah kontur: karda, gökte, kalabalıkta okunur",
        TextStyle(font="anton", outline=2.0, shadow="hard", shadow_alpha=0.8),
    ),
    "kutulu": Preset(
        "Kutulu", "Her satır koyu yarı saydam kutuda, kontursuz: parlak ve karışık görüntü",
        TextStyle(outline=0, shadow="none", box=0.72),
    ),
    "tiktok": Preset(
        "TikTok kutusu", "Beyaz kutuda siyah yazı, [vurgu] kırmızı: uygulamanın kendi yazısı gibi",
        TextStyle(color=(18, 18, 18, 255), accent=(254, 44, 85, 255), outline=0, shadow="none",
                  box=1.0, box_color=WHITE),
    ),
    "golgeli": Preset(
        "Gölgeli", "Kontursuz, sert düşen gölge: temiz, dergi gibi",
        TextStyle(font="archivo", outline=0, shadow="hard", shadow_alpha=0.85),
    ),
    "neon": Preset(
        "Neon", "Pembe parıltı, [vurgu] camgöbeği: gece, şehir, parti",
        TextStyle(font="nunito", weight="Black", color=(255, 240, 252, 255),
                  accent=(90, 240, 255, 255), outline=0, shadow="glow", shadow_color=PINK,
                  shadow_alpha=1.0),
    ),
    "minimal": Preset(
        "Minimal", "İnce kontursuz yazı, hafif gölge, geniş aralık: sakin, estetik",
        TextStyle(font="dmserif", outline=0, shadow_alpha=0.45, tracking=0.02,
                  accent=(255, 226, 160, 255)),
    ),
    "sari": Preset(
        "Sarı", "Sarı yazı, siyah kontur, [vurgu] beyaz: dikkat çeken klasik YouTube yazısı",
        TextStyle(weight="Black", color=(255, 214, 10, 255), accent=WHITE, outline=1.3),
    ),
    "manset": Preset(
        "Manşet", "Dar, BÜYÜK HARF, aralıklı: haber manşeti, sayı, tek kelime",
        TextStyle(font="bebas", case="upper", tracking=0.04, outline=1.2),
    ),
}  # fmt: skip

DEFAULT = TextStyle()
_current: list[TextStyle] = [DEFAULT]


def preset_id(name: str) -> str:
    key = _slug(name)
    if key not in PRESETS:
        raise ValueError(f"yazı stili yok: {name} (seçenekler: {', '.join(PRESETS)})")
    return key


def _color(v) -> RGBA:
    if isinstance(v, str):
        h = v.lstrip("#")
        if len(h) not in (6, 8):
            raise ValueError(f"renk: {v} (#RRGGBB)")
        rgb = [int(h[i : i + 2], 16) for i in range(0, len(h), 2)]
        return (*rgb, 255)[:4] if len(rgb) == 3 else tuple(rgb)  # type: ignore[return-value]
    rgb = [int(x) for x in v]
    return tuple(rgb + [255] * (4 - len(rgb)))  # type: ignore[return-value]


_FIELDS = {f.name: f for f in fields(TextStyle)}


def resolve(spec: str | dict | TextStyle | None) -> TextStyle:
    """A text style from a preset name, a yazi.json-like dict or a TextStyle (None: default)."""
    if spec is None:
        return DEFAULT
    if isinstance(spec, TextStyle):
        return spec
    if isinstance(spec, str):
        spec = {"stil": spec}
    base = PRESETS[preset_id(spec["stil"])].style if spec.get("stil") else DEFAULT
    changes = {}
    for k, v in spec.items():
        if k in ("stil", "varyant") or v is None or v == "":
            continue
        if k not in _FIELDS:
            raise ValueError(f"yazi ayarı: bilinmeyen alan {k!r}")
        if k.endswith("color") or k == "accent":
            v = _color(v)
        elif k == "font":
            v = family(str(v)).id
        elif k in ("outline", "shadow_alpha", "box", "tracking"):
            v = float(v)
        elif k == "shadow" and v not in ("soft", "hard", "glow", "none"):
            raise ValueError(f"gölge: {v} (soft | hard | glow | none)")
        elif k == "case" and v not in ("upper", "lower"):
            raise ValueError(f"harf: {v} (upper | lower)")
        changes[k] = v
    return replace(base, **changes)


def current() -> TextStyle:
    return _current[-1]


def use(spec: str | dict | TextStyle | None) -> TextStyle:
    """Make `spec` the text style of everything drawn from now on (a build: the project's)."""
    _current[:] = [resolve(spec)]
    return _current[0]


@contextmanager
def using(spec: str | dict | TextStyle | None) -> Iterator[TextStyle]:
    """Draw the elements built inside the block in another style."""
    if spec is None:
        yield current()
        return
    _current.append(resolve(spec))
    try:
        yield _current[-1]
    finally:
        _current.pop()


# --------------------------------------------------------------------------- project setting
def setting_path(project_dir: Path) -> Path:
    return Path(project_dir) / SETTING_FILE


def read_setting(project_dir: Path) -> dict:
    p = setting_path(project_dir)
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8") or "{}")
    if not isinstance(data, dict):
        raise ValueError(f"{p}: bir JSON nesnesi olmalı")
    return data


def for_project(project_dir: Path, variant: str | None = None) -> dict:
    """The project's setting for one variant: the project-wide keys, then the variant's."""
    data = read_setting(project_dir)
    spec = {k: v for k, v in data.items() if k != "varyant"}
    spec.update((data.get("varyant") or {}).get(variant or "", {}))
    return spec


def write_setting(
    project_dir: Path, font: str | None = None, stil: str | None = None, variant: str | None = None
) -> dict:
    """Set the font and/or preset (project-wide, or for one variant) and keep everything else;
    "" removes it (the preset's own font, the klasik preset)."""
    data = read_setting(project_dir)
    target = data.setdefault("varyant", {}).setdefault(variant, {}) if variant else data
    for key, value, check in (("font", font, lambda v: family(v).id), ("stil", stil, preset_id)):
        if value == "":
            target.pop(key, None)
        elif value is not None:
            target[key] = check(value)
    resolve({k: v for k, v in target.items() if k != "varyant"})
    if not data.get("varyant"):
        data.pop("varyant", None)
    setting_path(project_dir).write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return data


def describe(style: TextStyle) -> str:
    """'Anton · Kalın kontur' for build logs and the Studio."""
    name = next((p.name for p in PRESETS.values() if p.style == style), None)
    if name is None:
        base = next(
            (p for p in PRESETS.values() if replace(p.style, font=style.font) == style), None
        )
        name = base.name if base else "özel"
    return f"{style.family.name} · {name}"


# --------------------------------------------------------------------------- checks
def missing_glyphs(fam: Family, chars: str = TURKISH) -> str:
    """The characters the family draws as an empty box (.notdef), e.g. Turkish ğ ş İ."""
    f = family_font(fam, "ExtraBold", 64)

    def ink(ch: str) -> bytes:
        im = Image.new("L", (160, 160))
        ImageDraw.Draw(im).text((30, 120), ch, font=f, fill=255, anchor="ls")
        return im.tobytes()

    notdef = ink("\U0010fffd")
    return "".join(c for c in dict.fromkeys(chars) if ink(c) == notdef)


def check_font_file(path: Path) -> str:
    """Raise if the file is not a font Pillow can draw; return the Turkish letters it lacks."""
    try:
        ImageFont.truetype(str(path), 40).getbbox("Ağ")
    except OSError as e:
        raise ValueError(f"font okunamadı: {path.name} ({e})") from e
    fam = Family("_", path.stem, "", {"Regular": path.name}, scale=1.0, folder=path.parent)
    return missing_glyphs(fam)


def add_user_font(src: Path, data: bytes | None = None) -> tuple[Family, str]:
    """Copy a .ttf/.otf into the user fonts folder; (family, missing Turkish letters)."""
    name = Path(src).name
    if Path(name).suffix.lower() not in FONT_EXT:
        raise ValueError("yalnız .ttf ya da .otf")
    USER_FONTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = USER_FONTS_DIR / name
    tmp = dest.with_name(f".{name}.part")
    tmp.write_bytes(data if data is not None else Path(src).read_bytes())
    try:
        check_font_file(tmp)
    except ValueError:
        tmp.unlink()
        raise
    tmp.replace(dest)
    fam = next(f for f in user_families().values() if f.folder / f.files["Regular"] == dest)
    return fam, missing_glyphs(fam)


# --------------------------------------------------------------------------- previews
SAMPLE = "Göle [5 saat] kaldı\nIşık, iğne, ŞÖÇÜĞİ"


def _bg(size: tuple[int, int], background: Image.Image | None) -> Image.Image:
    if background is not None:
        return background.convert("RGBA").resize(size)
    h = size[1]
    top, bottom = (64, 92, 120), (148, 120, 96)  # sky to warm ground: both light and dark parts
    grad = Image.new("RGBA", (1, h))
    for y in range(h):
        k = y / (h - 1)
        grad.putpixel(
            (0, y), (*(round(a + (b - a) * k) for a, b in zip(top, bottom, strict=True)), 255)
        )
    return grad.resize(size)


def frame(
    spec: str | dict | TextStyle | None,
    text: str = SAMPLE,
    hook: str = "Göle [5 saat] kaldı",
    background: Image.Image | None = None,
) -> Image.Image:
    """A vertical 1080x1920 frame: the hook title at the top and a pop caption, in one style."""
    from vlogkit.graphics.captions import HookTitle
    from vlogkit.graphics.elements import caption
    from vlogkit.graphics.render import compose_frame
    from vlogkit.graphics.style import VERTICAL

    with using(spec):
        els = [HookTitle(hook, 0, 3), caption(text, 0, 3)] if hook else [caption(text, 0, 3)]
    im = _bg(VERTICAL.size, background)
    im.alpha_composite(compose_frame(els, 1.5, VERTICAL.size))
    return im.convert("RGB")


STRIP_TEXT = "Göle 5 saat kaldı · Işık İğne Şöyle"


def font_strip(
    spec: str | dict | TextStyle | None, text: str = STRIP_TEXT, width: int = 900
) -> Image.Image:
    """One line of sample text in a style (e.g. {"font": "anton"}) on dark grey, fitted to width."""
    from vlogkit.graphics.text import render_line

    with using(spec):
        line = render_line(text, 72)
    k = min(1.0, (width - 40) / line.width)
    line = line.resize(
        (max(1, round(line.width * k)), max(1, round(line.height * k))), Image.LANCZOS
    )
    out = Image.new("RGB", (width, line.height + 20), (32, 35, 40))
    out.paste(line, ((width - line.width) // 2, 10), line)
    return out


def sheet(
    out: Path,
    font_id: str | None = None,
    text: str = SAMPLE,
    background: Image.Image | None = None,
    stil: str | None = None,
) -> list[Path]:
    """Two preview pages: every preset (in its own font, or in font_id) on a vertical frame, and
    every font as one line of Turkish sample text (in stil, default klasik)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    label = ImageFont.truetype(str(FONTS_DIR / "Montserrat-ExtraBold.ttf"), 26)
    small = ImageFont.truetype(str(FONTS_DIR / "Montserrat-SemiBold.ttf"), 17)
    tile_w, tile_h, cols = 360, 640, 5
    ids = list(PRESETS)
    rows = -(-len(ids) // cols)
    page = Image.new("RGB", (tile_w * cols, (tile_h + 74) * rows), (18, 20, 23))
    d = ImageDraw.Draw(page)
    for i, pid in enumerate(ids):
        x, y = (i % cols) * tile_w, (i // cols) * (tile_h + 74)
        spec = {"stil": pid, **({"font": font_id} if font_id else {})}
        tile = frame(spec, text, background=background).resize((tile_w, tile_h), Image.LANCZOS)
        page.paste(tile, (x, y + 74))
        st = resolve(spec)
        d.text((x + 10, y + 8), f"{pid}", font=label, fill=(255, 207, 64))
        d.text((x + 10, y + 42), st.family.name, font=small, fill=(210, 210, 210))
    presets_out = out.with_name(out.stem + "_stiller.jpg")
    page.save(presets_out, quality=90)

    strips = []
    for fid, fam in families().items():
        missing = missing_glyphs(fam)
        strip = font_strip({"font": fid, **({"stil": stil} if stil else {})})
        strips.append((f"{fid}  ·  {fam.name}  ·  {fam.kind}", missing, strip))
    h = sum(s.height + 64 for _, _, s in strips)
    page = Image.new("RGB", (900, h), (18, 20, 23))
    d = ImageDraw.Draw(page)
    y = 0
    for head, warn, strip in strips:
        d.text((16, y + 12), head, font=small, fill=(255, 207, 64))
        if warn:
            d.text((16, y + 36), f"Türkçe harf eksik: {warn}", font=small, fill=(255, 110, 110))
        page.paste(strip, (0, y + 60))
        y += strip.height + 64
    fonts_out = out.with_name(out.stem + "_fontlar.jpg")
    page.save(fonts_out, quality=90)
    return [presets_out, fonts_out]

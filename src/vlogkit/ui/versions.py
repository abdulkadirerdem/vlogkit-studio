"""Versions of a chat's videos and trial branches (optional: Ayarlar > Depolama > Sürümler).

A rebuild writes the delivery file again under the same name, so every earlier card in every chat
would play the newest edit. With versions on, each video a turn reports is cloned when the turn
ends (APFS clone: no extra disk until the original is rewritten), with its timeline and the
project files that made it; the card plays its own copy. A branch starts a new job from one
version on a copy of that project, so the trial never touches the main edit. Branches run one at
a time (JobStore._schedule).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from vlogkit.config import BUILD_DIR, PROJECTS_DIR, VLOGS_ROOT

ROOT = BUILD_DIR / "ui" / "versions"
PROJECT_LIMIT = 20 * 1024**2
COPY_LIMIT = 2 * 1024**3
MAX_SCENARIOS = 5
_V = re.compile(r"^v(\d+)$")
_OUTPUT = re.compile(r"^(OUTPUT\s*=\s*)([\"'])(.+?)\2", re.M)


def _stamp(p: Path) -> dict:
    st = os.stat(p)
    return {"size": st.st_size, "mtime": round(st.st_mtime, 3)}


def folder(video: Path) -> Path:
    full = str(video.expanduser().resolve())
    return ROOT / f"{video.stem[:40]}-{hashlib.sha1(full.encode()).hexdigest()[:12]}"


def _versions(d: Path) -> list[int]:
    if not d.is_dir():
        return []
    return sorted(int(m.group(1)) for p in d.iterdir() if (m := _V.match(p.name)))


def _size(d: Path) -> int:
    return sum(f.stat().st_size for f in d.rglob("*") if f.is_file())


def _clone(src: Path, dst: Path) -> None:
    if sys.platform == "darwin":
        r = subprocess.run(["cp", "-c", "-p", str(src), str(dst)], capture_output=True)
        if r.returncode == 0:
            return
    if src.stat().st_size > COPY_LIMIT:
        raise OSError(f"{src.name} kopyalanamayacak kadar büyük (klonlama desteklenmiyor)")
    shutil.copy2(src, dst)


def _meta(vdir: Path) -> dict:
    try:
        return json.loads((vdir / "version.json").read_text())
    except (OSError, ValueError):
        return {}


def snapshot(video: Path) -> dict:
    from vlogkit.export import timeline

    video = video.expanduser().resolve()
    d = folder(video)
    have = _versions(d)
    stamp = _stamp(video)
    if have:
        last = _meta(d / f"v{have[-1]}")
        if last.get("stamp") == stamp and Path(last.get("snap", "")).is_file():
            return {k: last[k] for k in ("v", "snap", "stamp", "project", "variant") if k in last}
    n = (have[-1] if have else 0) + 1
    vdir = d / f"v{n}"
    vdir.mkdir(parents=True)
    snap = vdir / video.name
    try:
        _clone(video, snap)
    except OSError:
        shutil.rmtree(vdir, ignore_errors=True)
        raise
    info: dict = {"v": n, "snap": str(snap), "stamp": stamp}
    data = timeline.load(video)
    if data and not data.get("stale"):
        keep = {k: v for k, v in data.items() if k not in ("stale", "video", "stamp")}
        with contextlib.suppress(OSError):
            timeline.write(keep, snap)
        project = data.get("project")
        pdir = PROJECTS_DIR / project if project else None
        if pdir and pdir.is_dir() and _size(pdir) <= PROJECT_LIMIT:
            shutil.copytree(pdir, vdir / "proje", ignore=shutil.ignore_patterns("__pycache__"))
            info |= {"project": project, "variant": data.get("variant")}
    (vdir / "version.json").write_text(json.dumps(info, ensure_ascii=False))
    return info


def current(f: dict) -> bool:
    try:
        return _stamp(Path(f["path"])) == f.get("stamp")
    except OSError:
        return False


def version_dir(snap: str) -> Path | None:
    p = Path(snap).resolve().parent
    root = ROOT.resolve()
    return p if root in p.parents and _V.match(p.name) else None


def snaps_of(job) -> set[str]:
    return {
        f["snap"]
        for e in job.events
        if e.get("kind") == "outputs"
        for f in e["files"]
        if f.get("snap")
    }


def remove(snaps: set[str]) -> None:
    for s in snaps:
        vdir = version_dir(s)
        if vdir:
            shutil.rmtree(vdir, ignore_errors=True)
            with contextlib.suppress(OSError):
                vdir.parent.rmdir()


def _free_name(base: str) -> str:
    k = 1
    while (PROJECTS_DIR / f"{base}-deneme{k}").exists():
        k += 1
    return f"{base}-deneme{k}"


def fork_project(f: dict) -> dict | None:
    vdir = version_dir(f.get("snap", ""))
    src = vdir / "proje" if vdir else None
    project = f.get("project")
    if not (src and src.is_dir() and project):
        return None
    name = _free_name(project)
    dst = PROJECTS_DIR / name
    shutil.copytree(src, dst)
    suffix = name.removeprefix(project)
    output = None
    edit = dst / "edit.py"
    scene = dst / "scene.json"
    if edit.exists():
        text = edit.read_text()
        m = _OUTPUT.search(text)
        if m:
            output = m.group(3) + suffix
            edit.write_text(text[: m.start(3)] + output + text[m.end(3) :])
    if output is None and scene.exists():
        with contextlib.suppress(OSError, ValueError):
            spec = json.loads(scene.read_text())
            if spec.get("output"):
                spec["output"] = output = f"{spec['output']}{suffix}"
                scene.write_text(json.dumps(spec, ensure_ascii=False, indent=2))
    return {
        "project": name,
        "dir": str(dst),
        "variant": f.get("variant"),
        "output": str(VLOGS_ROOT / output) if output else None,
    }


def branch_prompt(parent_title: str, turns, f: dict, fork: dict | None, scenario: str) -> str:
    from vlogkit.ui.history import _clip

    lines = [
        f'Bu bir deneme dalı. Ana iş: "{parent_title}". Kullanıcı aynı videonun farklı '
        "senaryolarını sırayla deneyip karşılaştırmak istiyor; bu dal yalnız aşağıdaki senaryoyu dener.",
        "",
        "Ana işte şimdiye kadar olanlar:",
    ]
    for i, t in enumerate(turns, 1):
        lines.append(f"\n{i}. istek:\n{_clip(t.prompt, 900)}")
        if t.result.strip():
            lines.append(f"{i}. sonuç:\n{_clip(t.result, 1200)}")
    lines += ["", f"Başlangıç noktası: sürüm {f.get('v')} (`{f.get('snap')}`)."]
    if fork:
        lines += [
            f"Bu sürümün proje dosyaları `{fork['dir']}` klasörüne kopyalandı (proje adı "
            f"`{fork['project']}`"
            + (f", varyant `{fork['variant']}`" if fork.get("variant") else "")
            + "). Yalnız bu projede çalış ve onu derle.",
        ]
        if fork.get("output"):
            lines.append(f"Çıktı adı ayrıldı: `{fork['output']}`. Ana videoya dokunma.")
        else:
            lines.append(
                "Çıktı adını ana videodan farklı yap (sonuna proje adındaki `-denemeN` ekini koy)."
            )
    else:
        lines.append(
            "Bu videonun kopyalanabilir bir vlogkit projesi yok: yeni bir proje aç ya da "
            "mevcut olanı kopyala; ana videonun ve ana projenin üzerine yazma, çıktıya farklı ad ver."
        )
    lines += [
        "",
        "Kurallar: plan onayı bekleme, senaryoyu uygula, derle, `review` çalıştır. Başka denemeler "
        "sırada bekliyor: gereksiz derleme yapma, yalnız bu senaryonun gerektirdiği adımları derle.",
        "",
        f"Denenecek senaryo:\n{scenario}",
    ]
    return "\n".join(lines)

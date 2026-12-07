"""Release a version of vlogkit: a release pull request, then the tag installed copies update to.

    uv run python scripts/release.py prepare 0.24.0   # release PR: version numbers + CHANGELOG
    uv run python scripts/release.py publish          # once that PR is merged: tag v0.24.0
    (both take --dry-run: run the checks, show the result, change nothing)

Merging into main reaches no one: installed copies and new installs follow the newest `v*` tag,
so a version goes out only when `publish` tags it.

`prepare` works on origin/main in a temporary worktree (the checkout it runs in is not touched).
It turns the CHANGELOG's "Yayınlanmadı" section into the version's section, sets the version in
pyproject.toml, src/vlogkit/__init__.py, uv.lock and .release, pushes `release/<version>` and
opens the pull request; CI checks it like any other.

`publish` tags main's head when it is that version's release (its section in the CHANGELOG,
nothing unreleased after it) and its CI is green, then makes a GitHub Release with the version's
notes (immutable releases: the tag can no longer move). The tag is signed when git has a signing
key (`user.signingkey`). Only the repo's admins may push `v*` tags (a ruleset).

Both stop when the tree names this machine's home folder, the git email or a term from
scripts/private-terms.txt (people, private details; the list stays on this machine, git ignores
it). Commits and tags carry the GitHub account's noreply address, never this machine's. A version
already tagged is never released again.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "abdulkadirerdem/vlogkit-studio"
TERMS = ROOT / "scripts" / "private-terms.txt"
UNRELEASED = "## [Yayınlanmadı]"
CHECK = "test"  # the CI job a release needs green (.github/workflows/ci.yml)
_SECTION = re.compile(r"^## \[", re.M)


def git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=cwd or ROOT, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def parse(version: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def version_of(ref: str) -> str:
    text = git("show", f"{ref}:src/vlogkit/__init__.py")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("sürüm bulunamadı")
    return m.group(1)


# CHANGELOG


def _bounds(text: str, heading: str) -> tuple[int, int] | None:
    """Where the body of the `heading` section starts and ends (the next `## [` heading)."""
    start = next((m.end() for m in re.finditer(rf"^{re.escape(heading)}.*$", text, re.M)), None)
    if start is None:
        return None
    nxt = _SECTION.search(text, start)
    return start, nxt.start() if nxt else len(text)


def section(text: str, heading: str) -> str:
    """The body of a CHANGELOG section ("## [Yayınlanmadı]", "## [0.24.0]"), stripped."""
    b = _bounds(text, heading)
    return text[b[0] : b[1]].strip() if b else ""


def cut_changelog(text: str, version: str, date: str) -> str:
    """The "Yayınlanmadı" section becomes the version's; an empty one stays on top."""
    b = _bounds(text, UNRELEASED)
    body = text[b[0] : b[1]].strip() if b else ""
    if not body:
        raise SystemExit(f"CHANGELOG'da {UNRELEASED} bölümü boş: yayınlanacak bir şey yok")
    head = text[: b[0]]
    return f"{head}\n\n## [{version}] - {date}\n\n{body}\n\n{text[b[1] :].lstrip()}"


# version numbers

VERSION_SPOTS = (  # (file, pattern whose group 1 is the version), each must match exactly once
    ("pyproject.toml", r'(?m)^version = "([^"]+)"'),
    ("src/vlogkit/__init__.py", r'(?m)^__version__ = "([^"]+)"'),
    ("uv.lock", r'(?m)^name = "vlogkit"\nversion = "([^"]+)"'),
)


def set_version(root: Path, version: str) -> None:
    for rel, pattern in VERSION_SPOTS:
        p = root / rel
        text = p.read_text(encoding="utf-8")
        found = list(re.finditer(pattern, text))
        if len(found) != 1:
            raise SystemExit(f"{rel}: sürüm satırı {len(found)} kez bulundu (1 olmalı)")
        m = found[0]
        p.write_text(text[: m.start(1)] + version + text[m.end(1) :], encoding="utf-8")
    release = root / ".release"  # tracked: a copy unpacked from an archive reads its version here
    data = json.loads(release.read_text())
    release.write_text(json.dumps({**data, "version": version}) + "\n")


# private details


def _words(terms: list[str]) -> re.Pattern:
    """Whole words, any case ("ali" finds "Ali" and "ali-vlog", not "alive")."""
    alts = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.I)


def private_terms(path: Path | None = None) -> list[str]:
    path = path or TERMS
    if not path.exists():
        return []
    lines = (ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines())
    return [ln for ln in lines if ln]


def export(ref: str, dest: Path) -> None:
    data = subprocess.run(["git", "archive", ref], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")


def leaks(tree: Path, terms: list[str] | None = None) -> list[str]:
    email = git("config", "user.email", check=False).strip()
    needles = [n for n in (str(Path.home()), email) if n]
    words = terms if terms is not None else private_terms()
    pattern = _words(words) if words else None
    found = []
    for p in sorted(tree.rglob("*")):
        if not p.is_file() or p.suffix in (".ttf", ".png", ".jpg", ".icns"):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found += [f"{p.relative_to(tree)}: {n}" for n in needles if n in text]
        if pattern:
            found += [f"{p.relative_to(tree)}: {m}" for m in sorted(set(pattern.findall(text)))]
    return found


def no_leaks(ref: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        export(ref, Path(tmp))
        bad = leaks(Path(tmp))
    if bad:
        raise SystemExit(
            "Kişisel bilgi bulundu, durdu (o yeri genelleştir, terimi listeden çıkarma):\n  "
            + "\n  ".join(bad)
        )


# GitHub


def identity() -> list[str]:
    """Commit and tag as the GitHub account's noreply address (not this machine's user)."""
    r = subprocess.run(["gh", "api", "user", "--jq", ".id, .login"], capture_output=True, text=True)
    uid, login = [*r.stdout.split(), "", ""][:2] if r.returncode == 0 else ("", "")
    if not login:
        raise SystemExit("gh ile GitHub hesabı okunamadı: `gh auth login`")
    return ["-c", f"user.name={login}", "-c", f"user.email={uid}+{login}@users.noreply.github.com"]


def gh(*args: str) -> str:
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"gh {args[0]}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def ci_state(sha: str) -> str:
    """The CI job's result on a commit: success, failure, ..., pending or missing."""
    out = gh("api", f"repos/{REPO}/commits/{sha}/check-runs", "--jq", ".check_runs")
    runs = [r for r in json.loads(out or "[]") if r.get("name") == CHECK]
    if not runs:
        return "missing"
    run = max(runs, key=lambda r: r.get("started_at") or "")
    return run.get("conclusion") or "pending"


def signs() -> bool:
    """git has a key to sign tags with (`user.signingkey`; SSH or GPG, `gpg.format`)."""
    return bool(git("config", "user.signingkey", check=False).strip())


def release_page(tag: str, version: str, notes: str) -> str:
    """A GitHub Release for the pushed tag ("" when made; else why not)."""
    r = subprocess.run(
        ["gh", "release", "create", tag, "--repo", REPO, "--verify-tag",
         "--title", f"vlogkit {version}", "--notes", notes],
        capture_output=True, text=True,
    )  # fmt: skip
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()


def sync() -> None:
    url = git("remote", "get-url", "origin", check=False).strip()
    if REPO not in url.removesuffix(".git").replace(":", "/"):
        raise SystemExit(f"origin {REPO} değil ({url or 'yok'}): yayın yalnız o repodan yapılır")
    git("fetch", "--quiet", "--tags", "origin", "main")


def tagged(version: str) -> bool:
    return bool(git("ls-remote", "--tags", "origin", f"refs/tags/v{version}").strip())


# the two steps


def prepare(version: str, dry_run: bool) -> None:
    sync()
    current = version_of("origin/main")
    if not parse(version):
        raise SystemExit(f"sürüm X.Y.Z biçiminde olmalı: {version}")
    if parse(version) <= parse(current):
        raise SystemExit(f"{version}, main'deki {current}'dan büyük olmalı")
    if tagged(version):
        raise SystemExit(f"v{version} zaten yayında: başka bir sürüm numarası seç")
    no_leaks("origin/main")
    date = dt.date.today().isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "release"
        git("worktree", "add", "--quiet", "--detach", str(wt), "origin/main")
        try:
            cl = wt / "CHANGELOG.md"
            cl.write_text(
                cut_changelog(cl.read_text(encoding="utf-8"), version, date), encoding="utf-8"
            )
            set_version(wt, version)
            notes = section(cl.read_text(encoding="utf-8"), f"## [{version}]")
            print(git("diff", "--stat", cwd=wt).rstrip())
            if dry_run:
                print(f"\n--- {version} notları ---\n{notes}\n\n(kuru çalıştırma: değişiklik yok)")
                return
            branch = f"release/{version}"
            git(*identity(), "commit", "--quiet", "-am", f"vlogkit {version}", cwd=wt)
            git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", cwd=wt)
        finally:
            git("worktree", "remove", "--force", str(wt), check=False)
    body = (
        f"{notes}\n\n---\nSürüm PR'ı (`scripts/release.py prepare`). Birleşmesi kimseye ulaşmaz; "
        f"CI yeşilken birleştir, sonra `uv run python scripts/release.py publish`."
    )
    url = gh(
        "pr", "create", "--repo", REPO, "--base", "main", "--head", branch,
        "--title", f"vlogkit {version}", "--body", body,
    )  # fmt: skip
    print(f"sürüm PR'ı: {url}")


def publish_problems(changelog: str, version: str, is_tagged: bool, ci: str) -> list[str]:
    """Why main's head cannot be tagged as `version` (empty: it can)."""
    problems = []
    if is_tagged:
        problems.append(f"v{version} zaten yayında: yeni sürüm için önce `prepare`")
    if not section(changelog, f"## [{version}]"):
        problems.append(f"CHANGELOG'da {version} bölümü yok: önce `prepare {version}`")
    if section(changelog, UNRELEASED):
        problems.append(
            f"main'de {version}'dan sonra yayınlanmamış değişiklik var ({UNRELEASED} dolu): "
            "yeni bir sürüm hazırla (`prepare`)"
        )
    if ci == "pending":
        problems.append(f"main'in CI'ı ({CHECK}) sürüyor: bitince tekrar çalıştır")
    elif ci != "success":
        problems.append(f"main'in CI'ı ({CHECK}) yeşil değil: {ci}")
    return problems


def publish(dry_run: bool) -> None:
    sync()
    sha = git("rev-parse", "origin/main").strip()
    version = version_of(sha)
    changelog = git("show", f"{sha}:CHANGELOG.md")
    problems = publish_problems(changelog, version, tagged(version), ci_state(sha))
    if problems:
        raise SystemExit("Yayınlanmadı:\n  " + "\n  ".join(problems))
    no_leaks(sha)
    tag = f"v{version}"
    signed = signs()
    print(f"{tag} -> {sha[:7]} ({'imzalı' if signed else 'imzasız: git user.signingkey yok'})")
    if dry_run:
        print("(kuru çalıştırma: etiket açılmadı)")
        return
    git(*identity(), "tag", "-s" if signed else "-a", tag, sha, "-m", f"vlogkit {version}")
    try:
        git("push", "--quiet", "origin", f"refs/tags/{tag}")
    except SystemExit:
        git("tag", "-d", tag, check=False)  # nothing left behind; the next run starts clean
        raise
    error = release_page(tag, version, section(changelog, f"## [{version}]"))
    if error:
        print(f"Etiket yayında ama GitHub Release açılamadı: {error}")
    print(
        f"yayında: https://github.com/{REPO}/releases/tag/{tag}\n"
        "Kurulu kopyalar en geç bir saat içinde sol altta 'Güncelleme var' görür."
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="step", required=True)
    p = sub.add_parser("prepare", help="sürüm PR'ı aç (sürüm numaraları + CHANGELOG)")
    p.add_argument("version", help="ör. 0.24.0")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("publish", help="birleşmiş sürüm PR'ını etiketle ve yayınla")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.step == "prepare":
        prepare(a.version, a.dry_run)
    else:
        publish(a.dry_run)


if __name__ == "__main__":
    main()

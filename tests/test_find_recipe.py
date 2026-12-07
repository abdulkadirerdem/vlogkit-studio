"""Searching raw footage by meaning (the footage log) and recipes of approved edits."""

from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from vlogkit.analysis import find
from vlogkit.analysis.footage import Chunk, Clip, Log
from vlogkit.export import recipe, timeline


# --------------------------------------------------------------------------- find
def _log():
    def ch(t0, desc="", action="", speech="", labels=(), flags=(), beat=""):
        return Chunk(
            "a.mp4",
            t0,
            t0 + 4,
            labels=list(labels),
            speech=speech,
            flags=list(flags),
            local={"action": action, "setting": ""} if action else None,
            desc=desc,
            beat=beat,
        )

    a = Clip(
        "/x/a.mp4",
        "a.mp4",
        None,
        40.0,
        3840,
        2160,
        chunks=[
            ch(0, "Kamerayı kuruyor", flags=["kurulum"]),
            ch(4, "Gölde yüzüyor", "swimming in a lake", labels=["su"]),
            ch(8, "Gölün kıyısında ateş yakıyor", "lighting a campfire by the lake"),
            ch(12, "", "walking on a trail", speech="göle az kaldı"),
            ch(16, "Gölde yüzüyor", "swimming", flags=["karanlık"]),
        ],
    )
    b = Clip(
        "/x/b.mp4",
        "b.mp4",
        None,
        8.0,
        1920,
        1080,
        chunks=[
            Chunk("b.mp4", 0, 4, labels=["gölge"]),  # 'göl' also hits 'gölge': ranked last
        ],
    )
    return Log("/x", [a, b])


def test_norm_folds_turkish_letters_and_case():
    assert find.norm("GÖL kıyısında İlk ATEŞ") == ["gol", "kiyisinda", "ilk", "ates"]


def test_suffixes_do_not_hide_a_hit():
    assert find.term_hits("gol", find.norm("gölde yüzüyor"))
    assert not find.term_hits("go", find.norm("gölde"))  # two letters: whole words only


def test_search_ranks_by_matched_terms_then_field_and_flags():
    hits = find.search(_log(), ["göl", "ateş", "fire"])
    first = hits[0]
    assert (first.clip, first.best) == ("/x/a.mp4", (8, 12))  # göl + ateş (+ campfire)
    assert set(first.matched) == {"gol", "ates", "fire"}
    assert hits[-1].usable is False  # the dark chunk comes last
    assert all(h.clip != "/x/a.mp4" or h.t0 != 0 for h in hits)  # setup chunk does not match


def test_neighbouring_hits_join_but_stay_short():
    log = _log()
    long = Clip(
        "/x/c.mp4",
        "c.mp4",
        None,
        60.0,
        1920,
        1080,
        chunks=[Chunk("c.mp4", t, t + 4, desc="Yolda yürüyor") for t in range(0, 40, 4)],
    )
    log.clips.append(long)
    runs = [h for h in find.search(log, ["yürüyor"], 20) if h.clip == "/x/c.mp4"]
    assert all(h.t1 - h.t0 <= find.RUN_MAX for h in runs)
    assert runs[0].t0 == 0 and runs[-1].t1 == 40  # the whole stretch is covered


def test_no_terms_no_hits():
    assert find.search(_log(), ["  ", "?"]) == []


def test_log_path_tells_how_to_make_the_log(tmp_path):
    import pytest

    with pytest.raises(FileNotFoundError, match="vlogkit log"):
        find.log_path(tmp_path / "ham-yok")


# --------------------------------------------------------------------------- recipe
class Cap:
    def __init__(self, text, t0, t1):
        self.text, self.t0, self.t1 = text, t0, t1


class FakeEdit:
    variant = "v1"
    fps = Fraction(30)
    duration = 30.0
    layout = SimpleNamespace(w=1080, h=1920)

    def __init__(self, folder: Path):
        self.ctx = SimpleNamespace(name="deneme", project_dir=folder)
        self.output_path = folder / "v.mp4"

    def cuts(self):
        return [1.5, 4.0, 8.0, 14.0, 20.0, 24.0, 27.0, 28.5]

    def elements(self):
        from PIL import Image

        from vlogkit.graphics.elements import Caption

        caps = []
        for k, t in enumerate((0.2, 5.0, 10.0, 16.0)):
            c = Caption(Image.new("RGBA", (10, 10)), t, t + 2)
            c.text = "Göl 🏞" if k == 0 else f"yazı {k}"
            caps.append(c)
        return [*caps, SimpleNamespace(t0=3.0, t1=3.3, dur=0.3)]

    def audio(self):
        return SimpleNamespace(stem_names=lambda: ["main", "music"])

    def chapters(self):
        return []

    def notes(self):
        return []


def test_recipe_measures_rhythm_text_sound_and_effects(tmp_path):
    (tmp_path / "edit.py").write_text(
        "from vlogkit.video.fx import SpeedRamp\nz = zoom_crop(...)\n"
    )
    (tmp_path / "NOTES.md").write_text(
        "## Amaç\n- Vaat, platform (Short / Reels / uzun), hedef süre:\n- Göle 5 saatte varış, Short\n"
        "## Kararlar\n- 2026-10-01: müzik sakin\n## Strateji\n- Sonucu başta göster\n"
    )
    edit = FakeEdit(tmp_path)
    data = timeline.from_edit(edit)
    m = recipe.measure(edit, data, "-14.0 LUFS")
    assert m["shots"] == 9 and m["first_cut"] == 1.5
    assert m["shot_min"] == 1.5 and m["shot_max"] == 6.0
    assert m["texts"] == 4 and m["kinds"] == {"Caption": 4}
    assert m["graphics"] == {"SimpleNamespace": 1}
    assert m["emoji_caps"] == 1 and m["caps"] == 4
    assert m["stems"] == ["main", "music"]
    assert m["effects"] == ["hız rampası", "zoom / punch-in"]
    assert m["notes"] == ["- Göle 5 saatte varış, Short", "- Sonucu başta göster"]
    md = recipe.render_md("deneme-v1", "v.mp4", m)
    for part in ("## Plan ritmi", "## Uygularken", "Sonucu başta göster", "hız rampası"):
        assert part in md


def test_recipe_advice_follows_the_rhythm():
    base = {
        "first_cut": 1.0,
        "shot_avg": 2.0,
        "kinds": {},
        "hook_title": False,
        "effects": [],
        "caps": 0,
        "emoji_caps": 0,
    }
    faster = recipe.advice({**base, "thirds": [3.0, 2.5, 1.5]})
    assert any("hızlan" in x for x in faster)
    slower = recipe.advice({**base, "thirds": [1.5, 2.0, 3.0]})
    assert any("yavaşla" in x for x in slower)
    emoji = recipe.advice({**base, "thirds": [], "caps": 9, "emoji_caps": 8})
    assert any("Emojiyi kopyalama" in x for x in emoji)


def test_log_path_picks_the_log_of_that_folder(tmp_path, monkeypatch):
    import json

    from vlogkit import config

    monkeypatch.setattr(config, "BUILD_DIR", tmp_path / "build")
    for name, folder in (("ham", "/x/28-09/ham"), ("rize-ham", str(tmp_path / "rize" / "ham"))):
        d = tmp_path / "build" / "log" / name
        d.mkdir(parents=True)
        (d / "log.json").write_text(json.dumps({"folder": folder, "clips": []}))
    (tmp_path / "rize" / "ham").mkdir(parents=True)
    got = find.log_path(tmp_path / "rize" / "ham")
    assert got.parent.name == "rize-ham"  # not build/log/ham, which is another "ham"


def test_moments_fall_back_to_shots_when_speech_is_sparse(monkeypatch):
    from vlogkit.analysis import loudness, moments, pacing
    from vlogkit.analysis import transcribe as tr
    from vlogkit.analysis.transcribe import Segment

    monkeypatch.setattr(
        "vlogkit.analysis.moments.probe", lambda p: SimpleNamespace(has_audio=True, duration=120.0)
    )
    monkeypatch.setattr(
        tr, "transcribe", lambda *a, **k: [Segment(10, 12, "Selam."), Segment(100, 101, "Bitti.")]
    )
    monkeypatch.setattr(
        pacing, "scores", lambda p: [(t / 10, 50.0 if t % 70 == 0 else 0.5) for t in range(1200)]
    )
    monkeypatch.setattr(loudness, "momentary", lambda p: [])
    found = moments.find("v.mp4", lo=15, hi=60)
    assert found and all(15 <= m.length <= 60 for m in found)
    import pytest

    with pytest.raises(ValueError):
        moments.find("v.mp4", lo=50, hi=20)

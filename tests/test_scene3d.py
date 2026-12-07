"""3D videos: scene.json validation, the kit catalogue, timing, the counter, voices, Windows bits.

Blender itself is not needed here (tests/test_scene3d_render.py renders when it is installed).
"""

import ast
import json
from pathlib import Path

import pytest

from vlogkit.scene3d import catalog, plan
from vlogkit.scene3d import spec as specmod
from vlogkit.scene3d.hud import tr_number
from vlogkit.speech import tts

KIT = Path(__file__).resolve().parents[1] / "src" / "vlogkit" / "scene3d" / "bpy_kit"


def _good() -> dict:
    return {
        "output": "3d/test",
        "cast": {"ali": {"sex": "male", "shirt": "#f2b134"}},
        "hud": {"label": "SAYAÇ"},
        "beats": [
            {
                "say": "Peki ya herkes aynı anda [zıplasaydı]?",
                "set": "room",
                "actors": [{"who": "ali", "do": [{"do": "shock", "to": 0.4}, {"do": "jump"}]}],
                "camera": {"frame": "full", "move": "push", "on": "ali"},
                "hud": {"value": 1},
                "sfx": ["whoosh"],
            }
        ],
    }


def test_a_good_scene_passes_and_every_mistake_is_named_at_once():
    assert specmod.validate(_good()) == []
    bad = _good()
    bad["beats"][0]["set"] = "uzay_gemisi"
    bad["beats"][0]["actors"][0]["do"] = "uçmak"
    bad["beats"][0]["camera"]["frame"] = "çok yakın"
    bad["cast"]["ali"]["shirt"] = "kırmızı"
    bad["beats"][0]["sfx"] = ["patlama"]
    problems = specmod.validate(bad)
    assert len(problems) == 5
    assert any("uzay_gemisi" in p and "room" in p for p in problems)  # the allowed names are listed
    assert any("uçmak" in p for p in problems)


def test_walking_needs_a_path_and_the_camera_a_real_actor():
    s = _good()
    s["beats"][0]["actors"][0]["do"] = "walk"
    s["beats"][0]["camera"]["on"] = "veli"
    problems = specmod.validate(s)
    assert any("path" in p for p in problems)
    assert any("veli" in p for p in problems)


def test_every_named_emotion_reaches_the_model_and_a_wrong_one_is_caught_early():
    # the names scene.json may use are the ones the kit advertises ...
    for name in tts.POCKET_EMOTIONS:
        assert name in tts.POCKET_EMOTION_TAGS
        tag = tts.emotion_tag(name)
        assert tag is None or tag in ("mutlu", "üzgün", "kızgın", "şaşkın", "sakin")
    assert tts.emotion_tag("notr") is None
    assert tts.emotion_tag("uzgun") == "üzgün"  # ASCII in, the model's own spelling out
    with pytest.raises(RuntimeError, match="bilinmeyen duygu"):
        tts.emotion_tag("neşeli")
    # ... and the validator says so before a single frame is rendered
    s = _good()
    s["voice"] = {"engine": "pocket", "voice": "male_9", "emotion": "neşeli"}
    problems = specmod.validate(s)
    assert any("emotion" in p for p in problems)
    assert any("male_9" in p for p in problems)
    s["voice"] = {"engine": "pocket", "voice": "male_2", "emotion": "heyecanli"}
    assert specmod.validate(s) == []


def test_text_outside_the_camera_frame_is_measured_and_reported():
    from vlogkit.scene3d import framing
    from vlogkit.scene3d.bpy_kit import framecheck

    # a box well inside the frame is fine; one hanging over the right edge is half seen
    assert framecheck.visible(0.2, 0.8, 0.3, 0.6) == pytest.approx(1.0)
    assert framecheck.visible(0.6, 1.4, 0.3, 0.6) == pytest.approx(0.5)
    assert framecheck.visible(1.2, 1.6, 0.3, 0.6) == 0.0  # fully out
    assert framecheck.side(0.6, 1.4, -0.2, 0.6) == "alt sağ"
    assert framecheck.side(0.2, 0.8, 0.3, 0.6) == ""
    assert framecheck.wanted("prop0.txt") and framecheck.wanted("set.boardtxt")
    assert not framecheck.wanted("shop3.txt")  # a set's own dressing down the street

    c = framing.Collector({"b04": 13.5})
    assert c.feed('VKEDGE {"shot": "b04", "frame": 7, "text": "0,6 g PROTEİN", "visible": 0.62}')
    assert c.feed(
        'VKEDGE {"shot": "b04", "frame": 9, "text": "0,6 g PROTEİN", "visible": 0.38,'
        ' "side": "sağ"}'
    )
    assert not c.feed("VKFRAME b04 9 120")
    notes = c.notes()
    assert len(notes) == 1  # the same text, the worst reading
    assert "0,6 g PROTEİN" in notes[0] and "%62" in notes[0] and "sağ" in notes[0]
    assert "13,5 sn" in notes[0]


def test_load_reports_broken_json(tmp_path):
    p = tmp_path / "scene.json"
    p.write_text("{ bozuk", encoding="utf-8")
    with pytest.raises(specmod.SpecError, match="JSON"):
        specmod.load(p)


def _names(file: str, var: str) -> set[str]:
    tree = ast.parse((KIT / file).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign)
            else []
        )
        if any(getattr(t, "id", None) == var for t in targets):
            v = node.value
            if isinstance(v, ast.Dict):
                return {k.value for k in v.keys if isinstance(k, ast.Constant)}
            if isinstance(v, ast.DictComp):  # BUILDERS = {f.__name__: f for f in (...)}
                return {e.id for e in v.generators[0].iter.elts}
    raise AssertionError(f"{var} yok: {file}")


def test_the_catalogue_names_exactly_what_the_kit_builds():
    assert set(catalog.SETS) == _names("sets.py", "SETS")
    assert set(catalog.PROPS) == _names("props.py", "BUILDERS") | _names("props.py", "KIT")
    toon = _names("anim.py", "POSES") | {
        "walk",
        "run",
        "sneak",
        "jump",
        "wave",
        "fall",
        "shake",
        "nod",
        "spin",
    }
    real = _names("humanim.py", "LIB") | _names("humanim.py", "GESTURES")
    for a in catalog.ACTIONS:
        assert a in toon or a in real, a
    assert set(catalog.FRAMES) == _names("camera.py", "FRAMES")
    assert set(catalog.FX) == _names("fx.py", "EFFECTS")
    from vlogkit.scene3d import looks

    assert set(catalog.LOOKS) == set(looks.LOOKS)


def test_words_are_timed_by_turkish_syllables_and_grouped_for_captions():
    words = plan.word_times("Sekiz milyar insan [aynı anda] zıplıyor.", 1.0, 3.0)
    assert words[0][1] == pytest.approx(1.0) and words[-1][2] == pytest.approx(4.0)
    assert plan.syllables("milyar") == 2 and plan.syllables("insan") == 2
    groups = plan.chunks(words)
    assert all(len(specmod.spoken(t)) <= 18 or len(t.split()) == 1 for t, _, _ in groups)
    assert " ".join(t for t, _, _ in groups) == "Sekiz milyar insan [aynı anda] zıplıyor."
    assert specmod.spoken("Peki ya [zıplasaydı]?") == "Peki ya zıplasaydı?"


def test_numbers_read_the_turkish_way():
    assert tr_number(1250000) == "1.250.000"
    assert tr_number(2.5) == "2,5"
    assert tr_number(8_000_000_000) == "8.000.000.000"


def test_the_channel_voice_is_the_only_automatic_one(monkeypatch):
    monkeypatch.setattr(tts, "vox_installed", lambda: False)
    monkeypatch.setattr(tts, "qwen_installed", lambda: False)
    monkeypatch.setattr(tts, "pocket_installed", lambda: True)
    with pytest.raises(RuntimeError, match="Türkçe ses modeli"):
        tts.pick_engine("auto")  # neither Pocket nor the robotic system voice stands in
    assert tts.pick_engine("system") == "system"  # only when asked for
    monkeypatch.setattr(tts, "qwen_installed", lambda: True)
    assert tts.pick_engine("auto") == "qwen"
    assert tts.CHANNEL_VOICE.exists()


def test_a_longer_line_keeps_the_frames_it_already_rendered(tmp_path):
    """Slowing the narration must not re-render a shot whose content did not change."""
    beat = {
        "say": "Peki ya tüm para [eşit] paylaşılsa?",
        "set": "studio",
        "actors": [{"who": "ali", "do": [{"do": "shock", "to": 0.5}, {"do": "idle"}]}],
        "fx": [{"kind": "rain", "item": "money", "at": 0.1}],
        "camera": {"frame": "full", "move": "push"},
    }
    spec = {"cast": {"ali": {"body": "adult"}}, "quality": "draft"}

    def shots(seconds, raw=beat):
        b = plan.Beat(index=0, raw=raw, t0=0.0, t1=seconds, speech=None, speech_at=0.0,
                      speech_len=seconds)  # fmt: skip
        return plan.render_plan(spec, [b], tmp_path, 30.0, (1080, 1920), "eevee")["shots"]

    normal, slower = shots(3.0)[0], shots(3.3)[0]
    assert normal["frames"] != slower["frames"]
    assert normal["key"] != slower["key"]  # the render differs: more frames
    assert plan.same_shape(normal["shape"], slower["shape"])  # the same shot, just longer

    other = shots(3.3, dict(beat, camera={"frame": "wide", "move": "pan"}))[0]
    assert not plan.same_shape(other["shape"], slower["shape"])  # a new camera is a new shot
    moved = shots(3.0, dict(beat, fx=[{"kind": "rain", "item": "money", "at": 0.6}]))[0]
    assert not plan.same_shape(moved["shape"], normal["shape"])  # the rain starts elsewhere

    # the shot on disk is marked for reuse; a changed one is not
    (tmp_path / normal["id"]).mkdir(exist_ok=True)
    (tmp_path / normal["id"] / "done.json").write_text(
        json.dumps({"key": normal["key"], "shape": normal["shape"], "frames": normal["frames"]}),
        encoding="utf-8",
    )
    p = {"shots": [dict(slower)]}
    assert plan.mark_reuse(p) and p["shots"][0]["reuse"] is True
    p2 = {"shots": [dict(other)]}
    assert plan.mark_reuse(p2) == [] and "reuse" not in p2["shots"][0]

    # 90 frames on disk stretched over 99: every source frame is used, in order, none invented
    taken = [plan.source_frame(f, 99, 90) for f in range(1, 100)]
    assert taken[0] == 1 and taken[-1] == 90
    assert taken == sorted(taken) and set(taken) == set(range(1, 91))
    assert [plan.source_frame(f, 90, 90) for f in range(1, 91)] == list(range(1, 91))


def _ffmpeg() -> bool:
    try:
        from vlogkit.config import tools

        return bool(tools().ffmpeg)
    except Exception:
        return False


@pytest.mark.skipif(
    not _ffmpeg(), reason="ffmpeg yok (Windows CI testleri ffmpeg kurulmadan önce koşar)"
)
def test_a_slower_delivery_stretches_the_line_and_leaves_1x_alone(tmp_path):
    """The channel voice has no speed of its own, so `voice.speed` retimes the rendered line."""
    import wave

    def tone(p, seconds=1.0):
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(22050)
            w.writeframes(b"\0\0" * int(22050 * seconds))
        return p

    same = tone(tmp_path / "same.wav")
    tts.retime(same, 1.0)  # no work, no rewrite
    assert tts.wav_duration(same) == pytest.approx(1.0, abs=0.02)

    slow = tone(tmp_path / "slow.wav")
    tts.retime(slow, 0.8)
    assert tts.wav_duration(slow) == pytest.approx(1.25, abs=0.05)  # calmer: a fifth longer

    with pytest.raises(RuntimeError, match="0,5"):
        tts.retime(tone(tmp_path / "nope.wav"), 0.2)


def test_numbers_are_spoken_in_turkish_words():
    from vlogkit.speech.sayilar import spell

    assert spell("8 milyar insan") == "sekiz milyar insan"
    assert spell("%38 oranında 1.250 kez") == "yüzde otuz sekiz oranında bin iki yüz elli kez"
    assert spell("2,5 litre, 64 günde") == "iki virgül beş litre, altmış dört günde"
    assert spell("1.000.000 derece") == "bir milyon derece"


def test_render_plan_keys_change_only_with_the_shot(tmp_path, monkeypatch):
    from vlogkit.scene3d import library

    monkeypatch.setattr(library, "ready", lambda: False)
    s = _good()
    s["beats"].append({**s["beats"][0], "say": "İkinci cümle.", "set": "street"})
    beats = [
        plan.Beat(i, i * 3.0, i * 3.0 + 3.0, None, i * 3.0, 2.5, [], b)
        for i, b in enumerate(s["beats"])
    ]
    p1 = plan.render_plan(s, beats, tmp_path, 30, (1080, 1920), "eevee")
    s["beats"][1]["camera"] = {"frame": "wide"}
    p2 = plan.render_plan(s, beats, tmp_path, 30, (1080, 1920), "eevee")
    assert p1["shots"][0]["key"] == p2["shots"][0]["key"]  # an untouched shot stays cached
    assert p1["shots"][1]["key"] != p2["shots"][1]["key"]
    assert p1["shots"][0]["frames"] == 90
    acts = p1["shots"][0]["actors"][0]["acts"]
    assert [a["do"] for a in acts] == ["shock", "jump"] and acts[1]["t0"] == pytest.approx(
        0.4 * 3.0
    )


def test_template_is_a_valid_scene():
    t = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "vlogkit"
        / "scene3d"
        / "template"
        / "scene.json"
    )
    assert specmod.validate(json.loads(t.read_text(encoding="utf-8"))) == []


def test_windows_helpers_quote_and_list_rows():
    from vlogkit import winsupport

    assert winsupport.ps_quote("C:\\Users\\O'Neil\\x") == "'C:\\Users\\O''Neil\\x'"
    rows = winsupport.setup_rows({"ffmpeg": True, "git": False}, (40, 40))
    assert [r["id"] for r in rows] == ["ffmpeg", "git", "library"]
    assert rows[0]["done"] and not rows[1]["done"] and rows[2]["done"]
    assert "--id" in str(winsupport.WINGET) or winsupport.WINGET["ffmpeg"][0] == "Gyan.FFmpeg"


def test_windows_output_paths_are_previewed(tmp_path, monkeypatch):
    from vlogkit.ui import runner

    hits = [
        m.group(1)
        for m in runner._PATH.finditer(
            "Çıktılar:\n- C:\\Users\\a\\yt-vlogs\\3d\\x.mp4\n- /Users/a/b.png"
        )
    ]
    assert hits == ["C:\\Users\\a\\yt-vlogs\\3d\\x.mp4", "/Users/a/b.png"]


def test_a_detached_render_reports_frames_and_a_killed_worker(tmp_path, monkeypatch):
    from vlogkit.scene3d import detach

    monkeypatch.setattr(detach, "BUILD_DIR", tmp_path)
    work = tmp_path / "p" / "v1"
    (work / "frames" / "b01").mkdir(parents=True)
    (work / "frames" / "b02").mkdir(parents=True)
    (work / "frames" / "b03").mkdir(parents=True)
    (work / "frames" / "b01" / "done.json").write_text('{"key": "k1"}')
    for i in range(1, 4):
        (work / "frames" / "b02" / f"{i:05d}.png").write_bytes(b"x")
    # an older render's finished shot (another key) does not count as done
    (work / "frames" / "b03" / "done.json").write_text('{"key": "old"}')
    plan = {
        "shots": [
            {"frames": 10, "key": "k1", "out": str(work / "frames" / "b01")},
            {"frames": 10, "key": "k2", "out": str(work / "frames" / "b02")},
            {"frames": 10, "key": "k3", "out": str(work / "frames" / "b03")},
        ]
    }
    (work / "render_plan.json").write_text(json.dumps(plan))
    (work / "render.json").write_text(
        json.dumps({"status": "running", "pid": 999999, "started": 0})
    )
    p = detach.progress("p")
    assert (p["frames"], p["total"]) == (13, 30)
    assert p["status"] == "killed" and not p["alive"]  # the process is gone without an outcome


def test_windows_background_processes_keep_a_hidden_console():
    from vlogkit import winsupport

    flags = winsupport.background_flags()
    assert flags & winsupport.CREATE_NO_WINDOW
    assert not flags & winsupport.DETACHED_PROCESS  # without a console every child opened a window


def _beat(say: str, raw: dict, t0: float = 0.0, dur: float = 4.0) -> plan.Beat:
    words = plan.word_times(say, t0, dur)
    return plan.Beat(0, t0, t0 + dur, None, t0, dur, words, {"say": say, **raw})


def test_cues_find_words_by_their_start_in_turkish():
    say = "Peki ya İstanbul'da herkes aynı anda [zıplasaydı]?"
    assert plan.find_cue(say, "zıpla") == 6
    assert plan.find_cue(say, "aynı anda") == 4
    assert plan.find_cue(say, "istanbul") == 2  # İ lower-cases to i, the apostrophe is ignored
    assert plan.find_cue(say, "uçtu") is None
    b = _beat(say, {"set": "room"}, t0=10.0)
    assert plan.cue_time(b, 0.5) == pytest.approx(2.0)
    assert plan.cue_time(b, "zıplasaydı") == pytest.approx(b.words[6][1] - 10.0)


def test_a_sentence_cuts_into_shots_on_its_words_and_time_keeps_running():
    say = "Su sokaklara taştı ve herkes panikle kaçtı."
    raw = {
        "set": "street",
        "actors": [{"who": "ali", "do": [{"do": "jump", "from": "herkes"}]}],
        "shots": [
            {"camera": {"frame": "wide"}},
            {"cue": "herkes", "camera": {"frame": "face", "on": "ali"}, "look": "security"},
            {"cue": "kaçtı", "set": "city", "fx": [{"kind": "smoke", "at": 0.5}]},
        ],
    }
    b = _beat(say, raw, t0=2.0, dur=4.0)
    shots = plan.beat_shots(b, 30)
    assert [s["id"] for s in shots] == ["b01a", "b01b", "b01c"]
    assert sum(s["frames"] for s in shots) == 120 and shots[0]["start"] == 1
    assert shots[1]["start"] == 1 + round(plan.cue_time(b, "herkes") * 30)
    assert shots[1]["at"] == pytest.approx(2.0 + (shots[1]["start"] - 1) / 30, abs=1e-3)
    # the beat's actor plays on across the cuts, timed on the beat's clock
    assert shots[0]["actors"] == shots[1]["actors"]
    assert shots[1]["actors"][0]["acts"][0]["t0"] == pytest.approx(plan.cue_time(b, "herkes"))
    assert (
        shots[1]["look"] == "security" and shots[2]["set"] == "city" and shots[0]["set"] == "street"
    )
    # a fraction written inside a shot counts in that shot
    s3 = shots[2]
    assert s3["fx"][0]["t"] == pytest.approx((s3["start"] - 1) / 30 + 0.5 * s3["frames"] / 30)


def test_shots_are_never_shorter_than_a_glance():
    b = _beat(
        "Bir iki üç dört.", {"set": "room", "shots": [{}, {"cue": "iki"}, {"cue": "üç"}]}, dur=1.2
    )
    bounds = plan.shot_bounds(b, 30)
    assert all(n >= round(plan.MIN_SHOT * 30) for _, _, n in bounds)
    assert sum(n for _, _, n in bounds) == 36 and len(bounds) == 2  # the third had no room


def test_props_hands_and_moves_resolve_their_words():
    say = "Ali telefonu Veli'ye uzattı."
    raw = {"set": "room", "props": [{"kind": "phone", "id": "tel", "hand": [{"who": "ali"}, {"who": "veli", "at": "uzattı"}],
                                     "anim": [{"at": "veli'ye", "by": [0, 0, 1]}]}]}  # fmt: skip
    b = _beat(say, raw)
    p = plan.beat_shots(b, 30)[0]["props"][0]
    assert p["hand"][0]["t"] == 0 and p["hand"][1]["t"] == pytest.approx(b.words[3][1])
    assert p["anim"][0]["t"] == pytest.approx(b.words[2][1])


def test_the_validator_names_wrong_effects_looks_cues_and_crowds():
    s = _good()
    s["beats"][0].update(
        {
            "fx": [
                {"kind": "lazer"},
                {"kind": "crack", "at": "uçtu"},
                {"kind": "split", "target": "ay"},
            ],
            "look": "vhs",
            "crowd": {"count": 10, "do": "fly"},
            "shots": [{}, {"camera": {"frame": "face"}}],
        }
    )
    s["beats"][0]["actors"][0]["do"] = [{"do": "jump", "from": "uçtu"}]
    text = " | ".join(specmod.validate(s))
    for part in ("kind bilinmiyor", "'uçtu' kelimesi cümlede yok", "target", "look 'vhs'",
                 "kalabalık: do 'fly'", "plan 2: cue gerekli"):  # fmt: skip
        assert part in text, part
    ok = _good()
    ok["beats"][0].update(
        {
            "props": [{"kind": "moon", "id": "ay", "at": [0, 9, 2]}],
            "fx": [{"kind": "split", "target": "ay", "at": "zıplasaydı"}],
            "shots": [{}, {"cue": "aynı", "look": {"kind": "news", "text": "SON DAKİKA"}}],
        }
    )
    assert specmod.validate(ok) == []


def test_every_look_draws_over_a_frame_of_any_size():
    from PIL import Image

    from vlogkit.scene3d import looks

    for size in ((1080, 1920), (540, 960)):
        img = Image.new("RGB", size, (90, 120, 160))
        for kind in looks.LOOKS:
            out = looks.apply(
                img, {"kind": kind, "text": "#pekiya", "ticker": "Uzmanlar şaşkın"}, 0.8, 12.3
            )
            assert out.size == size and out.mode == "RGB"
            assert out.tobytes() != img.tobytes()


def test_every_format_example_is_a_valid_scene():
    from vlogkit.scene3d import formats

    tpl = Path(__file__).resolve().parents[1] / "src" / "vlogkit" / "scene3d" / "template"
    for f in formats.FORMATS:
        p = tpl / f"scene_{f}.json"
        if p.exists():
            assert specmod.validate(json.loads(p.read_text(encoding="utf-8"))) == [], f
        assert (
            Path(__file__).resolve().parents[1] / formats.FORMATS[f]["doc"]
        ).exists() or f == "pekiya"


def test_a_build_up_scene_carries_what_came_before():
    from vlogkit.scene3d import formats

    s = {
        "format": "kesit",
        "beats": [
            {"say": "Bir.", "set": "cutaway", "set_opts": {"season": "summer"},
             "props": [{"kind": "pit", "id": "p"},
                       {"kind": "layer", "id": "su", "pit": "p", "scale": [1, 1, 0.01],
                        "anim": [{"at": 0.5, "scale": [1, 1, 1]}]},
                       {"kind": "box", "id": "k", "at": [0, 0], "anim": [{"by": [1, 0, 0]}]}]},
            {"say": "İki.", "props": [{"kind": "layer", "id": "su", "pit": "p", "material": "murky"}],
             "remove": ["k"], "set_opts": {"season": "winter"}},
        ],
    }  # fmt: skip
    out = formats.expand(s)
    b2 = out["beats"][1]
    assert b2["set"] == "cutaway" and b2["set_opts"]["season"] == "winter"
    kinds = {p.get("id"): p for p in b2["props"]}
    assert set(kinds) == {"p", "su"} and kinds["su"]["material"] == "murky"
    assert "anim" not in out["beats"][1]["props"][0]
    assert formats.caption_mode(s) == "word" and formats.caption_mode({"captions": False}) == "off"
    b1_box = next(p for p in out["beats"][0]["props"] if p.get("id") == "k")
    assert b1_box["anim"]  # the beat that wrote the move still plays it
    assert formats._settle(b1_box)["at"] == [1, 0, 0]
    assert "pump" not in formats._settle({"kind": "hand_pump", "pump": {"at": "Kolu"}})


def test_the_studio_offers_the_same_formats_as_the_kit():
    import re

    from vlogkit.scene3d import formats

    js = (Path(__file__).resolve().parents[1] / "src/vlogkit/ui/static/app.js").read_text(
        encoding="utf-8"
    )
    block = js[js.index("const FORMATS = {") : js.index("};", js.index("const FORMATS = {"))]
    assert set(re.findall(r"^\s+(\w+): \{ title", block, re.M)) == set(formats.FORMATS)


def test_the_channel_voice_prefers_voxcpm_and_reads_the_delivery_from_the_line(monkeypatch):
    monkeypatch.setattr(tts, "vox_installed", lambda: True)
    assert tts.pick_engine("auto") == "voxcpm"
    assert "merak" in tts.line_style("Peki ya herkes zıplasaydı?")
    assert "gerilim" in tts.line_style("Ama asıl şok... ertesi sabah başlıyor.")
    assert "gerilimli" in tts.line_style("Ama ilk yağmurda duvarlar çöker.")
    assert "terim" in tts.line_style("Buna yeraltı suyu denir.")
    assert tts.CHANNEL_VOX.exists() and tts.VOX_WORKER.exists()


def test_a_wipe_holds_both_states_side_by_side_then_hands_over():
    from PIL import Image

    from vlogkit.scene3d import cards

    hold = cards.wipe_spec(True)["hold"]
    assert cards.wipe_split(0.0, hold) == 0.0
    assert cards.wipe_split(cards.SLIDE + hold / 2, hold) == 0.5  # the comparison
    assert cards.wipe_split(2 * cards.SLIDE + hold, hold) == 1.0
    before = Image.new("RGB", (540, 960), (200, 0, 0))
    after = Image.new("RGB", (540, 960), (0, 0, 200))
    mid = cards.wipe_frame(before, after, cards.SLIDE + 0.3, {"labels": ["bulanık", "berrak"]})
    assert mid.getpixel((20, 20)) == (200, 0, 0) and mid.getpixel((520, 20)) == (0, 0, 200)
    assert cards.wipe_spec({"labels": ["bulanık", "berrak"]})["labels"] == ["BULANIK", "BERRAK"]
    assert cards.wipe_frames(True, 30) == round((2 * cards.SLIDE + hold) * 30)


def test_choices_draw_numbered_answers_and_the_validator_bounds_them():
    from PIL import Image

    from vlogkit.scene3d import cards

    c = cards.Choices("İlk hangisi bozulur?", ["taş duvar", "pompa", "boru"], 1.0, 4.0)
    canvas = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    c.draw(canvas, 3.0)
    assert canvas.getbbox() is not None
    blank = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    c.draw(blank, 0.5)  # not yet
    assert blank.getbbox() is None
    base = {"set": "cutaway", "say": "Sence ilk hangisi bozulur?"}
    bad = {"beats": [{**base, "choices": {"at": "Sence", "items": ["tek"]}}]}
    assert any("choices.items" in e for e in specmod.validate(bad))
    ok = {"beats": [{**base, "choices": {"at": "Sence", "items": ["a", "b", "c"]}}]}
    assert not [e for e in specmod.validate(ok) if "choices" in e]
    first = {"beats": [{**base, "shots": [{"wipe": True}]}]}
    assert any("wipe" in e for e in specmod.validate(first))


def test_the_dive_move_is_in_the_catalog():
    assert "dive" in catalog.MOVES


def test_a_problem_line_lands_on_its_verb_in_the_cutaway_format():
    from vlogkit.scene3d import formats

    spec = {"format": "kesit", "beats": [
        {"say": "Ama ilk yağmurda duvarlar [çöker].", "set": "cutaway"},
        {"say": "Ama toprak derinde donmaz.", "punch": False},
        {"say": "O yüzden taş örersin.", "fx": []},
    ]}  # fmt: skip
    b = formats.expand(spec)["beats"]
    assert {"kind": "shake", "at": "çöker", "dur": 0.45, "amount": 0.05} in b[0]["fx"]
    assert {"id": "impact", "at": "çöker"} in b[0]["sfx"]
    assert not b[1].get("fx") and not b[2]["fx"]
    assert spec["beats"][0].get("fx") is None  # the author's scene is left as written


def test_a_term_card_pops_on_its_word_and_needs_text():
    from PIL import Image

    from vlogkit.scene3d import cards

    t = cards.Term("yeraltı suyu", 1.0, 3.0)
    c = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    t.draw(c, 2.0)
    assert c.getbbox() is not None
    say = "Çünkü taşların arasında yeraltı suyu var."
    bad = {"beats": [{"set": "cutaway", "say": say, "term": {"at": "yeraltı"}}]}
    assert any("term" in e for e in specmod.validate(bad))
    ok = {
        "beats": [{"set": "cutaway", "say": say, "term": {"text": "YERALTI SUYU", "at": "yeraltı"}}]
    }
    assert not [e for e in specmod.validate(ok) if "term" in e]


def test_a_counter_runs_from_a_to_b_and_holds():
    from vlogkit.scene3d import cards

    c = cards.Counter(0, 6, 1.0, 1.5, 4.0, unit="m", label="derinlik")
    assert c.value(1.0) == 0 and c.value(2.5) == 6 and c.value(3.5) == 6
    assert 0 < c.value(1.5) < 6
    say = "Bahçene bir çukur kazarsan su birikir."
    bad = {"beats": [{"set": "cutaway", "say": say, "count": {"to": 6}}]}
    assert any("count" in e for e in specmod.validate(bad))


def test_a_stamp_and_a_picked_answer_draw():
    from PIL import Image

    from vlogkit.scene3d import cards

    st = cards.Stamp("yanlış", 1.0, 2.3)
    c = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    st.draw(c, 1.5)
    assert c.getbbox() is not None
    ch = cards.Choices(
        "Hangisi?", ["su", "un", "kapak"], 0.0, 2.0, pick={"n": 1, "t": 0.2, "ok": False}
    )
    c2 = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    ch.draw(c2, 0.3)
    r = ch.rows[0]
    x = round(ch.cx - r.width / 2 - 4)
    assert c2.getpixel((x, round(ch.row_y[0])))[0] > 200  # the red frame around the picked row
    say = "Su mu? Yanlış!"
    bad = {"beats": [{"set": "kitchen", "say": say,
                      "choices": {"at": "Su", "items": ["su", "un"], "pick": {"n": 5, "at": "Su"}}}]}  # fmt: skip
    assert any("pick" in e for e in specmod.validate(bad))


def test_ordinals_are_read_as_ordinals():
    from vlogkit.speech.sayilar import ordinal, spell

    assert [ordinal(n) for n in (1, 3, 4, 6, 9, 10, 20, 29, 40, 100)] == [
        "birinci", "üçüncü", "dördüncü", "altıncı", "dokuzuncu", "onuncu", "yirminci",
        "yirmi dokuzuncu", "kırkıncı", "yüzüncü",
    ]  # fmt: skip
    assert spell("Ama 5. gün internet kesiliyor.") == "Ama beşinci gün internet kesiliyor."
    assert spell("Seviye 8. Hazır mısın?") == "Seviye sekiz. Hazır mısın?"  # a sentence end


def test_the_new_motion_verbs_are_in_the_catalog_and_the_library_map():
    import re

    src = (
        Path(__file__).resolve().parents[1] / "src/vlogkit/scene3d/bpy_kit/humanim.py"
    ).read_text(encoding="utf-8")
    lib = src[src.index("LIB = {") : src.index("\n}\n", src.index("LIB = {"))]
    verbs = set(re.findall(r'^\s+"(\w+)": \(\[', lib, re.M))
    assert {"nod", "clap", "fold_arms", "phone", "sleep", "lie", "sit", "cry"} <= verbs
    assert verbs <= set(catalog.ACTIONS)  # every clip verb can be written in a scene


def test_a_cast_entry_may_name_a_person_of_the_library():
    base = {"beats": [{"set": "room", "say": "Merhaba.", "actors": [{"who": "a", "at": [0, 0]}]}]}
    ok = {**base, "cast": {"a": {"person": "f_young_long", "shirt": "#aa3322"}}}
    assert not [e for e in specmod.validate(ok) if "person" in e]
    bad = {**base, "cast": {"a": {"person": "biri"}}}
    assert any("person" in e for e in specmod.validate(bad))
    assert len(catalog.PEOPLE) == 14


def test_a_new_reading_of_a_line_is_spoken_again(monkeypatch):
    from vlogkit.speech import sayilar

    ln = tts.Line("Ama 5. gün internet kesiliyor.")
    k1 = tts._key(ln, "voxcpm", "v")
    monkeypatch.setattr(sayilar, "spell", lambda t: t.replace("5.", "beş."))  # the old reading
    assert tts._key(ln, "voxcpm", "v") != k1


def test_an_ordinal_stays_with_its_word_in_the_captions():
    w = [("5.", 0, 0.2), ("gün:", 0.2, 0.4), ("internet", 0.4, 0.8), ("kesiliyor.", 0.8, 1.2)]
    assert plan.chunks(w)[0][0] == "5. gün:"


def test_a_hidden_prop_is_reported_under_the_preview():
    from vlogkit.scene3d import framing

    c = framing.Collector({"b10a": 23.5})
    c.feed('VKEDGE {"shot": "b10a", "kind": "blocked", "text": "takvim", "by": "shelf", "visible": 0.5}')
    assert "takvim" in c.notes()[0] and "shelf" in c.notes()[0]


def test_a_voice_worker_out_of_memory_says_so_in_words():
    from vlogkit.speech.tts import _worker_failed

    oom = "Traceback ...\nRuntimeError: [enforce fail at alloc_cpu.cpp:117] data. \nDefaultCPUAllocator: not enough memory: you tried to allocate 16777216 bytes."
    assert "bellek yetmedi" in str(_worker_failed("Türkçe ses modeli", oom))
    other = str(_worker_failed("Türkçe ses modeli", "a\nb\nValueError: x"))
    assert other.startswith("Türkçe ses modeli çalışmadı") and "ValueError: x" in other

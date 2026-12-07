"""3B scenarios: the files Claude writes in projects/_senaryolar/, their checks, the list order,
status changes and the studio routes behind the Senaryolar page."""

import json
import urllib.error

import pytest
import test_ui
from test_ui import call

from vlogkit.scene3d import scenarios

server = test_ui.server  # the studio fixture


def _scenario(sid="herkes-ziplasa", **kw) -> dict:
    s = {
        "id": sid,
        "title": "Peki ya herkes aynı anda zıplasaydı?",
        "hook": "8 milyar insan aynı saniyede zıplıyor.",
        "scores": {"merak": 9, "tirmanis": 8, "gorsel": 9, "hesap": 7, "yorum": 8},
        "beats": [{"say": f"Cümle {i}.", "visual": f"Olay {i}."} for i in range(8)],
        "status": "yeni",
    }
    s.update(kw)
    return s


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(scenarios, "DIR", tmp_path / "_senaryolar")
    scenarios.DIR.mkdir()

    def put(s):
        (scenarios.DIR / f"{s['id']}.json").write_text(
            json.dumps(s, ensure_ascii=False), encoding="utf-8"
        )

    return put


def test_a_full_scenario_passes_and_every_gap_is_named():
    assert scenarios.validate(_scenario()) == []
    bad = _scenario(
        sid="Kötü Ad",
        scores={"merak": 11},
        status="belki",
        beats=[{"say": "Bir.", "visual": ""}] * 3,
    )
    problems = " | ".join(scenarios.validate(bad))
    for part in (
        "id:",
        "beats: 6-16",
        "beat 1: 'visual'",
        "scores.merak",
        "scores.yorum",
        "status:",
    ):
        assert part in problems
    assert scenarios.total(_scenario()) == 8.2


def test_ids_cannot_leave_the_folder():
    for sid in ("../etc", "a/b", "A", ""):
        with pytest.raises(ValueError):
            scenarios.path(sid)


def test_list_puts_new_and_best_first_and_hides_the_archive(store):
    store(_scenario("orta", scores=dict.fromkeys(scenarios.SCORES, 7)))
    store(_scenario("en-iyi", scores=dict.fromkeys(scenarios.SCORES, 9)))
    store(_scenario("bitti", status="uretildi", scores=dict.fromkeys(scenarios.SCORES, 10)))
    store(_scenario("eski", status="arsiv"))
    (scenarios.DIR / "bozuk.json").write_text("{", encoding="utf-8")
    assert [r["id"] for r in scenarios.list_all()] == ["en-iyi", "orta", "bitti"]
    assert [r["id"] for r in scenarios.list_all(include_archived=True)][-1] == "eski"
    assert scenarios.list_all()[0]["beats"] == 8


def test_status_changes_keep_the_scenario_and_record_the_project(store):
    store(_scenario())
    scenarios.set_status("herkes-ziplasa", "uretiliyor", "pekiya-zipla")
    s = scenarios.load("herkes-ziplasa")
    assert (s["status"], s["project"], s["title"]) == (
        "uretiliyor",
        "pekiya-zipla",
        _scenario()["title"],
    )
    with pytest.raises(ValueError):
        scenarios.set_status("herkes-ziplasa", "belki")


def test_one_command_checks_every_scenario(store):
    from typer.testing import CliRunner

    from vlogkit.cli import app

    store(_scenario("saglam"))
    store(_scenario("eksik", beats=[{"say": "Bir.", "visual": ""}] * 8))
    run = CliRunner().invoke(app, ["3d", "senaryo-kontrol", "--tum"])
    assert run.exit_code == 1  # one is broken, so the whole check fails
    assert "✅ saglam: tamam" in run.output and "! eksik: beat 1: 'visual'" in run.output
    assert CliRunner().invoke(app, ["3d", "senaryo-kontrol", "saglam"]).exit_code == 0
    assert (
        CliRunner().invoke(app, ["3d", "senaryo-kontrol"]).exit_code != 0
    )  # id or --tum, not both
    assert CliRunner().invoke(app, ["3d", "senaryo-kontrol", "saglam", "--tum"]).exit_code != 0


def test_studio_lists_shows_and_selects_scenarios(store, server):
    app, port, _ = server
    store(_scenario())
    listed = call(port, "/api/scenarios", app.token)
    assert [r["id"] for r in listed["items"]] == ["herkes-ziplasa"]
    one = call(port, "/api/scenarios/herkes-ziplasa", app.token)
    assert (
        one["problems"] == []
        and one["total"] == 8.2
        and one["file"].endswith("herkes-ziplasa.json")
    )
    call(
        port,
        "/api/scenarios/herkes-ziplasa/status",
        app.token,
        method="POST",
        body={"status": "secildi"},
    )
    assert scenarios.load("herkes-ziplasa")["status"] == "secildi"
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/scenarios/..%2Fetc", app.token)

"""Publishing package: the checks against each platform's limits, the texts the studio copies, the
draft from a scenario, the covers, and the studio routes behind the Paylaş buttons."""

import json
import shutil
import urllib.error

import pytest
import test_ui
from test_ui import call

from vlogkit import publish

server = test_ui.server  # the studio fixture


def _pkg(**kw) -> dict:
    p = {
        "video": "v.mp4",
        "cover_text": "HERKES ZIPLARSA?",
        "youtube": {
            "title": "Herkes aynı anda zıplarsa Dünya'ya ne olur?",
            "description": "8 milyar insan aynı saniyede zıplıyor.\n\nSen olsan zıplar mıydın?",
            "tags": ["peki ya", "what if"],
            "hashtags": ["#shorts", "#pekiya", "#bilim"],
            "cover": "v.kapak-youtube.jpg",
        },
        "instagram": {
            "caption": "8 milyar insan zıplasa?\n\nYoruma yaz",
            "hashtags": ["#pekiya", "#whatif", "#bilim"],
        },
        "tiktok": {"caption": "Sonuna kadar izle", "hashtags": ["#pekiya", "#whatif", "#keşfet"]},
    }
    p.update(kw)
    return p


def test_a_good_package_passes_and_limits_are_named(tmp_path):
    (tmp_path / "v.kapak-youtube.jpg").write_bytes(b"x")
    assert publish.check(_pkg(), tmp_path) == ([], [])
    bad = _pkg(
        youtube={"title": "x" * 101, "hashtags": ["#a b", "#pekiya"]},
        instagram={"caption": "", "hashtags": [f"#t{i}" for i in range(6)]},
        tiktok={"caption": "ok", "hashtags": ["#pekiya", "#PEKIYA", "#x"]},
        extra=1,
    )
    problems, warnings = publish.check(bad, tmp_path)
    text = " | ".join(problems)
    for part in ("youtube.title 101", "'#a b'", "instagram.caption gerekli", "en fazla 5",
                 "aynı etiket", "bilinmeyen alan 'extra'"):  # fmt: skip
        assert part in text, part
    assert any("#shorts" in w for w in warnings)
    long = _pkg(youtube={**_pkg()["youtube"], "title": "y" * 70})
    assert any("Shorts akışında" in w for w in publish.check(long)[1])


def test_texts_end_with_the_hashtags_once_and_urls_point_at_the_upload_pages():
    pkg = _pkg()
    yt = publish.fields(pkg, "youtube")
    assert [f["label"] for f in yt] == ["Başlık", "Açıklama", "Etiketler"]
    assert yt[1]["text"].endswith("#shorts #pekiya #bilim")
    already = {"caption": "Bak #pekiya #whatif", "hashtags": ["#pekiya", "#whatif"]}
    assert publish.full_caption("tiktok", already) == "Bak #pekiya #whatif"
    assert publish.fields({"tiktok": {"hashtags": ["#a"]}}, "tiktok")[0]["text"] == "#a"
    assert publish.upload_url("tiktok").startswith("https://www.tiktok.com/")
    assert publish.upload_url("youtube") == "https://www.youtube.com/upload"
    assert publish.path_for("/x/v.mp4").name == "v.yayin.json"
    assert publish.cover_path("/x/v.mp4", "instagram").name == "v.kapak-instagram.jpg"


def _three_d_video(tmp_path, monkeypatch, with_scenario=True):
    from vlogkit import config
    from vlogkit.scene3d import scenarios

    projects, vlogs, build = tmp_path / "projects", tmp_path / "vlogs", tmp_path / "build"
    (projects / "zipla").mkdir(parents=True)
    scene = {
        "title": "Peki ya herkes zıplasaydı?",
        "output": "3d/zipla",
        "beats": [
            {"say": "a", "hud": {"value": 1}},
            {"say": "b", "hud": {"value": 8000}},
            {"say": "c"},
        ],
    }
    (projects / "zipla" / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    monkeypatch.setattr(config, "PROJECTS_DIR", projects)
    monkeypatch.setattr(config, "VLOGS_ROOT", vlogs)
    monkeypatch.setattr(config, "BUILD_DIR", build)
    monkeypatch.setattr(scenarios, "DIR", projects / "_senaryolar")
    work = build / "zipla" / "v1"
    work.mkdir(parents=True)
    shots = [{"id": "b01", "frames": 60}, {"id": "b02s1", "frames": 30}, {"id": "b02s2", "frames": 30},
             {"id": "b03", "frames": 90}]  # fmt: skip
    (work / "render_plan.json").write_text(json.dumps({"fps": 30, "shots": shots}))
    if with_scenario:
        scenarios.DIR.mkdir()
        s = {"id": "herkes-zipla", "title": scene["title"], "hook": "8 milyar insan zıplıyor.",
             "ending": "Sen olsan zıplar mıydın?", "project": "zipla", "hashtags": ["#pekiya", "whatif"],
             "titles": {"youtube": ["Herkes zıplarsa ne olur?"], "instagram": "Herkes zıplasa?", "tiktok": "8 milyar zıplama"}}  # fmt: skip
        (scenarios.DIR / "herkes-zipla.json").write_text(json.dumps(s), encoding="utf-8")
    video = vlogs / "3d" / "zipla.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"fake")
    return video, work


def test_a_3d_video_finds_its_project_scenario_and_strongest_moment(tmp_path, monkeypatch):
    video, _ = _three_d_video(tmp_path, monkeypatch)
    assert publish.project_of(video).name == "zipla"
    # beat 2 has the biggest counter and two shots: 2.0 s - 4.0 s
    assert publish.strong_moment(video) == 3.0
    d = publish.draft(video)
    assert d["scenario"] == "herkes-zipla"
    assert d["youtube"]["title"] == "Herkes zıplarsa ne olur?"
    assert d["youtube"]["hashtags"] == ["#shorts", "#pekiya", "#whatif"]
    assert "Sen olsan zıplar mıydın?" in d["instagram"]["caption"]
    assert d["tiktok"]["cover"] == "zipla.kapak-tiktok.jpg"
    assert publish.check(d)[0] == []
    other = tmp_path / "other.mp4"
    other.write_bytes(b"x")
    assert publish.project_of(other) is None and publish.strong_moment(other) is None
    assert publish.draft(other)["youtube"]["title"] == ""


def test_posted_marks_are_kept_in_the_package(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    with pytest.raises(FileNotFoundError):
        publish.mark_posted(video, "youtube")
    publish.save(video, _pkg())
    assert "youtube" in publish.mark_posted(video, "youtube")["posted"]
    assert publish.mark_posted(video, "youtube", posted=False)["posted"] == {}
    with pytest.raises(ValueError):
        publish.mark_posted(video, "myspace")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg yok")
def test_covers_are_vertical_and_come_from_the_picture_without_captions(tmp_path, monkeypatch):
    from PIL import Image

    from vlogkit.ff import ffmpeg

    video, work = _three_d_video(tmp_path, monkeypatch, with_scenario=False)
    src = ["-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=7"]
    ffmpeg(["-y", *src, "-pix_fmt", "yuv420p", str(video)])
    ffmpeg(["-y", *src, "-c:v", "mjpeg", str(work / "base.mov")])
    assert publish.picture_source(video) == work / "base.mov"
    t, made = publish.cover(video, "HERKES\n[ZIPLARSA?]", None, ("youtube", "tiktok"))
    assert t == 3.0
    assert [p.name for p in made] == ["zipla.kapak-youtube.jpg", "zipla.kapak-tiktok.jpg"]
    with Image.open(made[0]) as im:
        assert im.size == (1080, 1920)


def test_studio_shows_the_package_and_marks_it_posted(server, tmp_path):
    app, port, video = server  # the fixture's video lives under tmp_path/vlog
    clip = video.with_name("short.mp4")
    clip.write_bytes(b"fake")
    app.picked.add(clip)  # the studio only serves files it was shown
    empty = call(port, f"/api/publish?video={clip}", app.token)
    assert empty["exists"] is False and empty["platforms"] == {}
    pkg = _pkg()
    pkg["youtube"]["cover"] = publish.cover_path(clip, "youtube").name
    publish.save(clip, pkg)
    publish.cover_path(clip, "youtube").write_bytes(b"jpg")
    got = call(port, f"/api/publish?video={clip}", app.token)
    yt = got["platforms"]["youtube"]
    assert yt["url"] == "https://www.youtube.com/upload" and yt["cover"].endswith(
        "short.kapak-youtube.jpg"
    )
    assert got["platforms"]["tiktok"]["cover"] is None
    assert [f["label"] for f in got["platforms"]["instagram"]["fields"]] == ["Açıklama"]
    after = call(port, "/api/publish/posted", app.token, method="POST",
                 body={"video": str(clip), "platform": "tiktok"})  # fmt: skip
    assert after["platforms"]["tiktok"]["posted"]
    with pytest.raises(urllib.error.HTTPError):
        call(port, "/api/publish?video=/etc/hosts", app.token)

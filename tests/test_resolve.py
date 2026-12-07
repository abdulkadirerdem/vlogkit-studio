"""DaVinci Resolve export: FCPXML timeline, per-element layers, editable titles, stems."""

import array
import subprocess
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import ImageChops

from vlogkit.audio import synth
from vlogkit.audio.mix import AudioGraph, Sfx
from vlogkit.config import tools
from vlogkit.export import resolve as R
from vlogkit.graphics import Checklist, Clock, Flash, Karaoke, caption
from vlogkit.graphics.render import compose_frame
from vlogkit.graphics.style import VERTICAL
from vlogkit.project import Context, Edit
from vlogkit.timecode import FPS_NTSC

SIZE = VERTICAL.size


def test_rational_times_are_whole_frames():
    assert R.rt(0, FPS_NTSC) == "0s"
    assert R.rt(3, FPS_NTSC) == "3003/30000s"
    assert R.rt(45, Fraction(30)) == "45/30s"
    for t in (0.0, 0.1, 2.77, 3.77, 13.62, 44.99):
        f = R.first_frame_at(t, FPS_NTSC)
        assert float(f / FPS_NTSC) >= t and (f == 0 or float((f - 1) / FPS_NTSC) < t)


def test_time_windows_of_known_elements():
    assert R.time_window(caption("a", 1.0, 2.0)) == (1.0, 2.0)
    assert R.time_window(Flash(3.0, 0.2, 0.8)) == (3.0, 3.0 + 0.2)
    assert R.time_window(Clock(1.0, 2.0, 3.0)) == (1.0, 3.0)
    k = Karaoke([[("bir", 0.5), ("iki", 0.8)]], t_end=1.5)
    assert R.time_window(k) == (0.5, 1.5) and k.text == "bir iki"
    assert R.time_window(Checklist([("a", 2.0), ("b", 2.5)], t_end=4.0)) == (2.0, 4.0)


def test_lanes_keep_the_draw_order_of_overlapping_layers():
    ls = [
        R.Layer(0, "Caption", 0, 10),
        R.Layer(1, "Flash", 5, 8),  # over the caption
        R.Layer(2, "Caption", 12, 20),  # alone again: back to lane 1
        R.Layer(3, "Clock", 0, 30),  # drawn last, overlaps everything
    ]
    assert R.pack_lanes(ls) == 3
    assert [x.lane for x in ls] == [1, 2, 1, 3]


def test_layers_stack_back_to_the_overlay():
    els = [
        caption("alarmdan [5 dk] önce", 0.1, 1.2),
        Flash(0.5, 0.2, 0.8),
        Karaoke([[("En", 0.3), ("az", 0.5)], [("dört", 0.7)]], t_end=1.0),
        caption("ikinci", 1.3, 1.6),
    ]
    layers = R.plan_layers(els, 60, FPS_NTSC, SIZE)
    assert [x.lane for x in layers] == [1, 2, 3, 1]
    assert [x.editable for x in layers] == [True, False, True, True]
    for n in range(0, 60, 3):
        t = float(n / FPS_NTSC)
        full = compose_frame(els, t, SIZE)
        act = [x for x in layers if x.first <= n < x.last]
        if not act:
            assert full.getbbox() is None
            continue
        stacked = R.stack([(compose_frame([els[x.index]], t, SIZE), x.lane) for x in act])
        diff = ImageChops.difference(full, stacked)
        # Single-part elements (a caption, a flash) stack exactly. An element drawn from several
        # overlapping parts (karaoke words, RewindFX) over another one is pre-composited on its
        # own layer first: 8-bit rounding order, <= 3/255 on a few edge pixels.
        assert max(hi for _, hi in diff.getextrema()) <= 3, n
        if not any(x.kind == "Karaoke" for x in act[:-1]) and (
            act[-1].kind != "Karaoke" or len(act) == 1
        ):
            assert diff.getbbox() is None, n


def test_transparent_lead_in_is_trimmed():
    c = caption("pop", 0.0, 1.0)  # alpha 0 on its very first frame
    first, last = R.frame_span(c, 60, FPS_NTSC, SIZE)
    assert first == 1 and last == 30


def _fake_layers(tmp_path):
    layers = [
        R.Layer(0, "Caption", 5, 40, "Hedef: [04:30]", cx=525, cy=1180, lane=1),
        R.Layer(1, "Flash", 30, 33, lane=2),
        R.Layer(2, "ChapterCard", 50, 70, "Sabah", lane=1),
    ]
    for x in layers:
        x.path = tmp_path / x.filename
    return layers


def test_fcpxml_structure(tmp_path):
    tree = R.build_fcpxml(
        name="deneme",
        fps=FPS_NTSC,
        size=SIZE,
        nframes=90,
        base=tmp_path / "base.mov",
        shots=[0, 45],
        layers=_fake_layers(tmp_path),
        audio=[R.AudioClip(tmp_path / "audio.wav", "Son miks", "dialogue")],
        markers=[R.Marker(50, "Sabah")],
    )
    root = tree.getroot()
    assert root.tag == "fcpxml" and root.get("version") == "1.10"
    fmt = root.find("resources/format")
    assert fmt.get("frameDuration") == "1001/30000s" and fmt.get("width") == "1080"
    spine = root.find(".//sequence/spine")
    shots = spine.findall("asset-clip")
    assert [s.get("offset") for s in shots] == ["0s", R.rt(45, FPS_NTSC)]
    assert all(s.get("start") == s.get("offset") for s in shots)  # base.mov time = timeline time
    first, second = shots
    assert [c.get("lane") for c in first.findall("asset-clip")] == ["1", "2", "-1"]
    assert second.find("asset-clip").get("offset") == R.rt(50, FPS_NTSC)  # anchored where it starts
    title = first.find("title")
    assert title.get("enabled") == "0" and title.get("lane") == "3"  # above all graphics
    assert title.find("adjust-blend").get("amount") == "0"
    assert title.find("text/text-style").text == "Hedef: 04:30"  # accent brackets stripped
    assert title.find("param").get("value") == f"{525 - 540} {960 - 1180}"
    effect = root.find("resources/effect")
    assert effect.get("id") == title.get("ref") and effect.get("name") == "Basic Title"
    # DTD order: anchored items before markers
    tags = [c.tag for c in second]
    assert tags.index("marker") > tags.index("asset-clip")
    assert second.find("marker").get("value") == "Sabah"
    for el in root.iter():
        for key in ("offset", "duration", "start"):
            v = el.get(key)
            if v and v != "0s":
                num, den = v[:-1].split("/")
                assert int(den) == 30000 and int(num) % 1001 == 0, (el.tag, key, v)
    src = root.find("resources/asset/media-rep").get("src")
    assert src.startswith("file:///")


def test_audio_stems_and_subset_graph():
    g = AudioGraph(2.0)
    music = g.input("music.wav")
    g.chain(f"[{music}:a]atrim=0:2", "mus")
    g.chain(synth.pop(0.5), "pop")
    g.sfx(Sfx("boom.wav", at=1.0, dur=0.3))
    assert g.stem_names() == ["main", "sfx"]
    assert g.stem_labels("sfx") == ["pop", "a2"]
    full = g.filter_complex()
    assert "anullsink" not in full and "_t0" not in full  # the build's mix graph is unchanged
    sub = g.filter_complex(only=g.stem_labels("sfx"))
    assert "[mus]anullsink" in sub and "[_t0][pop][a2]amix=inputs=3" in sub


# --------------------------------------------------------------------------- end to end
FF = tools().ffmpeg


class Tiny(Edit):
    """1 s, two shots (red -> blue at 0.5 s), a caption with a flash on top, tone + pop."""

    fps = Fraction(30)

    @property
    def nframes(self) -> int:
        return 30

    def build_base(self, out: Path) -> None:
        subprocess.run(
            [
                FF,
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=1080x1920:r=30:d=0.5",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=1080x1920:r=30:d=0.5",
                "-filter_complex",
                "concat=n=2:v=1:a=0",
                "-c:v",
                "prores_ks",
                "-profile:v",
                "3",
                str(out),
            ],
            check=True,
        )

    def elements(self):
        return [caption("bir [iki] üç", 0.1, 0.9), Flash(0.6, 0.1, 0.8)]

    def audio(self) -> AudioGraph:
        tone = self.ctx.work / "tone.wav"
        subprocess.run(
            [FF, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1:r=48000", str(tone)],
            check=True,
        )
        g = AudioGraph(self.duration)
        i = g.input(tone)
        g.chain(f"[{i}:a]aformat=channel_layouts=stereo,volume=0.2", "tone")
        g.chain(synth.pop(0.4, gain=0.5), "pop")
        return g


def _decode(path: Path, n: int, fps: float, fmt: str = "rgba64le") -> bytes:
    ss = "0" if n == 0 else f"{(n - 0.5) / fps:.6f}"
    cmd = [FF, "-v", "error", "-ss", ss, "-i", str(path), "-frames:v", "1", "-f", "rawvideo"]
    return subprocess.run([*cmd, "-pix_fmt", fmt, "-"], capture_output=True, check=True).stdout


def _pcm(path: Path) -> array.array:
    r = subprocess.run(
        [FF, "-v", "error", "-i", str(path), "-f", "f32le", "-"], capture_output=True, check=True
    )
    return array.array("f", r.stdout)


@pytest.mark.ffmpeg
def test_export_end_to_end(tmp_path):
    work = tmp_path / "work"
    edit = Tiny(Context("tiny", "v1", tmp_path, work, tmp_path / "tiny_EDIT.mp4"))
    edit.run(["base", "overlay", "audio"])
    assert edit.audio_meta_path.exists()  # the build remembers its final gain for the stems

    folder = R.export(edit)
    assert folder == tmp_path / "tiny_EDIT_resolve"
    main = ET.parse(folder / "tiny_EDIT.fcpxml").getroot()
    stems = ET.parse(folder / "tiny_EDIT_stems.fcpxml").getroot()
    assert len(main.findall(".//spine/asset-clip")) == 2  # red / blue shot, cut detected
    assert len(main.findall(".//title")) == 1  # the caption as editable text
    assert [a.get("name") for a in stems.findall(".//asset-clip[@audioRole]")] == [
        "Ana ses",
        "Efektler",
    ]
    assert (folder / "README.txt").read_text().count("V2") >= 1
    assert (folder / "media" / "base.mov").stat().st_ino == edit.base_path.stat().st_ino

    # the caption layer is the overlay, frame for frame, where it is alone on screen
    layer = folder / "media" / "layers" / "000_caption.mov"
    first = R.plan_layers(edit.elements(), edit.nframes, edit.fps, SIZE)[0].first
    assert first == R.first_frame_at(0.1, edit.fps) + 1  # its fully transparent frame is trimmed
    for n in (first, first + 5, 17):
        assert _decode(layer, n - first, 30.0) == _decode(edit.overlay_path, n, 30.0)

    # the stems add up to the mix before its limiter, at the build's gain
    gain = R.mix_gain(edit.audio(), edit.audio_path, tmp_path / "g.wav", edit.audio_meta_path)
    edit.audio().render(["-c:a", "pcm_f32le", str(tmp_path / "full.wav")], f"volume={gain:.2f}dB")
    full = _pcm(tmp_path / "full.wav")
    a, b = (_pcm(folder / "media" / "stems" / f"{s}.wav") for s in ("main", "sfx"))
    assert len(a) == len(b) == len(full)
    assert max(abs(x - y - z) for x, y, z in zip(full, a, b, strict=True)) < 1e-5

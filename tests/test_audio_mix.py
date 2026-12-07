from fractions import Fraction

from vlogkit.audio import synth
from vlogkit.audio.mix import AudioGraph, Sfx, duck_expr, sfx_chain
from vlogkit.timecode import FPS_NTSC


def test_duck_expr_none():
    assert duck_expr([Sfx("a.mp3", at=1, dur=1)]) == "1"


def test_duck_expr_ramps():
    e = duck_expr([Sfx("a.mp3", at=2.0, dur=1, duck=-6, duck_len=1.0)])
    assert e.startswith("(1-0.4988*clip(min((t-2.000)/0.04,(3.000-t)/0.12),0,1))")


def test_duck_at_overrides_start():
    e = duck_expr([Sfx("a.mp3", at=34.17, dur=2, duck=-8, duck_at=35.42, duck_len=1.0)])
    assert "(t-35.420)" in e and "(36.420-t)" in e


def test_sfx_chain_places_hit():
    c = sfx_chain(Sfx("x.mp3", at=32.45, dur=1.6, gain=1.7), 3)
    assert c.startswith("[3:a]atrim=0.0:1.6,")
    assert "adelay=32450|32450" in c


def test_graph_mixes_all_labels():
    g = AudioGraph(45.145)
    i = g.input("music.mp4")
    g.chain(f"[{i}:a]anull", "mus")
    g.chain(synth.impact(3.77), "imp")
    g.sfx(Sfx("boom.mp3", at=1.0, dur=1.0))
    fc = g.filter_complex()
    assert "[mus][imp][a2]amix=inputs=3:normalize=0" in fc
    assert fc.endswith("[mix]anull[out]")
    assert g.inputs == ["music.mp4", "boom.mp3"]


def test_synth_whoosh_is_seeded():
    assert "seed=42" in synth.whoosh(2.33)


def test_graph_length_rounds_up_to_whole_samples():
    # 1719 frames @ 29.97 = 2753150.4 samples; 2753150 was 8 us short and the mp4 lost a frame
    g = AudioGraph(float(Fraction(1719) / FPS_NTSC))
    assert g.samples == 2753151
    g.chain("sine=f=440:d=1:r=48000", "s")
    assert "aresample=48000,apad=whole_len=2753151,atrim=end_pts=2753151[mix]" in (
        g.filter_complex()
    )
    assert AudioGraph(1.0).samples == 48000  # exact lengths stay exact


def test_append_extends_a_chain_in_place():
    g = AudioGraph(2.0)
    i = g.input("cam.mp4")
    g.chain(f"[{i}:a]atrim=0:2;[x]anull", "natural", stem="main")
    g.chain(synth.impact(1.0), "hit")
    g.append("natural", "volume=0.5")
    assert g.chains[0] == "[0:a]atrim=0:2;[x]anull,volume=0.5[natural]"
    assert g.labels == ["natural", "hit"] and g.stems["natural"] == "main"

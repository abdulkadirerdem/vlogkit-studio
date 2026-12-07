import pytest

from vlogkit.analysis.loudness import measure
from vlogkit.audio.level import energy_mean, gain_at, gain_expr, keyframes, peak_limiter, plan
from vlogkit.audio.mix import AudioGraph


def _momentary(spans):
    """Fake momentary loudness: (t0, t1, LUFS) spans sampled every 0.1 s."""
    out = []
    for a, b, v in spans:
        t = a
        while t < b - 1e-9:
            out.append((round(t, 3), v))
            t += 0.1
    return out


def test_energy_mean_is_power_average():
    assert energy_mean([-20, -20]) == pytest.approx(-20)
    assert energy_mean([-20, -80]) == pytest.approx(-23.0, abs=0.02)


def test_plan_levels_and_merges_the_bed():
    m = _momentary([(0, 4, -37), (4, 6, -36), (6, 9, -17), (9, 12, -37)])
    spans = plan(m, [0, 4, 6, 9, 12], target=-20)
    assert [(s.t0, s.t1) for s in spans] == [(0, 6), (6, 9), (9, 12)]  # -37/-36 share a gain
    assert spans[0].gain == pytest.approx(16.7, abs=0.2)
    assert spans[1].gain == pytest.approx(-3.0, abs=0.01)


def test_plan_caps_and_emphasis():
    m = _momentary([(0, 5, -50), (5, 10, -18)])
    spans = plan(m, [0, 5, 10], target=-20, max_boost=18, emphasis={5: 2.5})
    assert spans[0].gain == 18
    assert spans[1].gain == pytest.approx(0.5)


def test_keyframes_duck_before_the_cut_and_boost_after_it():
    m = _momentary([(0, 5, -37), (5, 10, -17), (10, 15, -37)])
    keys = keyframes(plan(m, [0, 5, 10, 15], target=-20), ramp=0.12)
    assert gain_at(keys, 4.87) == pytest.approx(17)  # still the bed's gain
    assert gain_at(keys, 5.0) == pytest.approx(-3)  # loud shot starts already turned down
    assert gain_at(keys, 10.0) == pytest.approx(-3)  # boost only after the cut
    assert gain_at(keys, 10.12) == pytest.approx(17)


def test_gain_expr_is_db_to_linear():
    e = gain_expr([(0, 0.0), (1, -6.0)])
    assert e.startswith("pow(10,") and e.endswith("/20)")
    assert gain_expr([]) == "1"


@pytest.mark.ffmpeg
def test_gain_expr_levels_a_real_signal(tmp_path):
    # 4 s tone, second half 12 dB quieter; leveling pulls it back up
    g = AudioGraph(4.0)
    g.chain("sine=f=440:d=4:r=48000,volume='if(lt(t,2),0.5,0.125)':eval=frame", "tone")
    keys = [(0, 0.0), (2.0, 0.0), (2.05, 12.0), (4, 12.0)]
    flat = tmp_path / "flat.wav"
    g.render(["-c:a", "pcm_s24le", str(flat)], f"volume='{gain_expr(keys)}':eval=frame")
    first = AudioGraph(2.0)
    i = first.input(flat)
    first.chain(f"[{i}:a]atrim=0.2:1.8", "a")
    a = tmp_path / "a.wav"
    first.render(["-c:a", "pcm_s24le", str(a)])
    second = AudioGraph(1.6)
    j = second.input(flat)
    second.chain(f"[{j}:a]atrim=2.2:3.8,asetpts=PTS-STARTPTS", "b")
    b = tmp_path / "b.wav"
    second.render(["-c:a", "pcm_s24le", str(b)])
    assert measure(a).integrated == pytest.approx(measure(b).integrated, abs=0.3)


def test_peak_limiter_sits_above_the_target():
    f = peak_limiter(-20, headroom=12)
    assert f.startswith("alimiter=limit=0.3981:attack=1:release=25")


def test_duck_keys_hold_through_back_to_back_lines():
    # regression (rize-1_SHORT_plan): one duck per line put a 0 dB key just before every next
    # line, so the music jumped up for ~0.3 s at each cut between two sentences
    from vlogkit.audio.level import duck_keys

    keys = duck_keys([(1.0, 2.0), (2.0, 3.5), (3.9, 5.0)], -10.0, end=8.0, bridge=0.6)
    inside = [db for t, db in keys if 1.0 <= t <= 5.0]
    assert inside and all(db == -10.0 for db in inside)  # one hold from the first line to the last
    assert keys[0] == (0.0, 0.0) and keys[-1] == (8.0, 0.0)
    far = duck_keys([(1.0, 2.0), (4.0, 5.0)], -10.0, end=8.0, bridge=0.6)
    assert any(db == 0.0 and 2.0 < t < 4.0 for t, db in far)  # a real pause lets the music up


def test_duck_keys_from_the_first_frame_and_past_the_end():
    from vlogkit.audio.level import duck_keys

    keys = duck_keys([(0.0, 18.0), (20.0, 24.0)], -10.0, end=24.0)
    assert [t for t, _ in keys] == sorted(t for t, _ in keys)  # in time order
    assert gain_at(keys, 0.0) == -10.0 and gain_at(keys, 9.0) == -10.0  # ducked from frame 1
    assert gain_at(keys, 19.0) == 0.0 and gain_at(keys, 22.0) == -10.0
    assert keys[-1][0] == 24.0

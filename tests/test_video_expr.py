from fractions import Fraction
from itertools import pairwise

from vlogkit.analysis.letterbox import Box
from vlogkit.video import reframe
from vlogkit.video.expr import between, piecewise, piecewise_at, ramp, window
from vlogkit.video.grade import INDOOR_WARM, OUTDOOR_MILD, auto_lift, lift, lift_for, mono_look
from vlogkit.video.rewind import reverse_scrub_times
from vlogkit.video.zoom import Focus, Zoom, zoom_crop


def test_window_terms_are_lazy():
    # regression: `between(...)*exp(big)` gave 0*inf = NaN and crashed scale
    z = Zoom().snap(32.45, 32.93, 0.4)
    assert z.expr().startswith("(1+if(between(t,32.45,32.93),")
    assert window(1, 2, "x") == "if(between(t,1,2),x,0)"


def test_zoom_crop_is_nan_safe():
    f = zoom_crop(Zoom().push(0, 2.77, 0.06))
    assert "if(isnan(t),1.06," in f  # configured at the peak zoom (crop keeps that frame size)
    assert "if(isnan(t),(iw-1080)/2," in f
    assert "if(isnan(t),(ih-1920)/2," in f


def test_zoom_peak_bounds_every_term():
    assert Zoom(["0.25"]).push(0, 1, 0.03).peak() == 1.28
    assert abs(Zoom().punch(0, 1, 0.08, drift=0.02).snap(2, 3, 0.3).peak() - 1.4) < 1e-9
    assert Zoom(["if(lt(t,1),0.1,0)"]).peak() == 2.0  # unknown expression: assume up to 2x


def test_focus_offsets_and_shake():
    f = Focus().offset(1, 2, dfx=0.03, dfy=-0.17).shake(1, 1.28)
    crop = zoom_crop(Zoom(), f)
    assert "(-0.17)*between(t,1,2)" in crop
    assert "14*sin(t*97)*between(t,1,1.28)" in crop


def test_ramp():
    assert ramp(1.6, 2.3) == "clip((t-1.6)/0.7,0,1)"


def test_grade_static_and_dynamic():
    static = INDOOR_WARM.filter()
    assert "eq=contrast=1.07:brightness=0.01:saturation=1.2:gamma=1.07," in static
    assert ":eval=frame" not in static
    dyn = INDOOR_WARM.but(gamma=f"1.07*{lift([(1, 2, 0.25)])}").filter()
    assert "gamma='1.07*(1+0.25*between(t,1,2))':eval=frame" in dyn
    assert OUTDOOR_MILD.filter().startswith("eq=contrast=1.05:saturation=1.08,")


def test_lift_fade_out_ramps_to_zero():
    e = lift([(39.13, 41.9, 0.3, 0.5)])
    assert "0.3*between(t,39.13,41.4)" in e
    assert "0.3*between(t,41.4,41.9)*(41.9-t)/0.5" in e


def test_mono_look_window():
    look = mono_look(35.47, 39.138)
    assert look[0] == "hue=s='1-between(t,35.47,39.138)'"


def test_reverse_scrub_goes_backwards_and_lands_on_start():
    valid = [(3.86, 12.2), (13.7, 39.1)]
    ts = reverse_scrub_times(valid, 30)
    assert ts[0] > ts[-1]
    assert abs(ts[-1] - 3.86) < 1e-9
    assert not any(12.2 < t < 13.7 for t in ts)  # skipped span
    assert all(a >= b for a, b in pairwise(ts))


def test_between_format():
    assert between(35.47, 39.138) == "between(t,35.47,39.138)"


def _eval(expr: str, t: float) -> float:
    """Evaluate a vlogkit time expression in Python (if/lt/gte/between/pow/clip subset)."""
    env = {
        "t": t,
        "lt": lambda a, b: float(a < b),
        "gte": lambda a, b: float(a >= b),
        "between": lambda x, a, b: float(a <= x <= b),
        "_if": lambda c, a, b: a if c else b,
        "pow": pow,
    }
    return eval(expr.replace("if(", "_if("), env)


def test_piecewise_tree_matches_python_twin():
    keys = [(0.0, 0.0), (1.0, 0.2), (2.0, 0.2), (2.4999, 0.2), (2.5, 0.05), (4.0, 0.3)]
    e = piecewise(keys)
    for t in (-1, 0, 0.5, 1.5, 2.49, 2.5, 3.0, 3.99, 4.0, 9.0):
        assert abs(_eval(e, t) - piecewise_at(keys, t)) < 1e-9, t


def test_piecewise_is_a_shallow_tree():
    # ffmpeg rejects flat sums of ~100+ terms; the tree keeps nesting at log2(n)
    keys = [(i * 0.5, (i % 7) * 0.01) for i in range(600)]
    e = piecewise(keys)
    depth = max_depth = 0
    for ch in e:
        depth += ch == "("
        depth -= ch == ")"
        max_depth = max(max_depth, depth)
    assert max_depth < 40
    assert abs(_eval(e, 100.25) - piecewise_at(keys, 100.25)) < 1e-9


def test_lift_for_caps_night_shots():
    assert lift_for(120) == 0.0
    assert 0.05 < lift_for(85) < lift_for(75) < 0.3
    assert lift_for(30) == 0.3


def test_auto_lift_steps_at_cuts_and_glides_inside():
    # shot A bright, shot B gets dark halfway (like a room tour turning to the bedroom)
    curve = [(i / 4, 130.0) for i in range(40)] + [
        (10 + i / 4, 130.0 if i < 20 else 55.0) for i in range(40)
    ]
    keys = auto_lift(curve, [0.0, 10.0, 20.0])
    assert piecewise_at(keys, 5.0) == 0.0
    assert piecewise_at(keys, 12.0) == 0.0
    assert piecewise_at(keys, 19.0) == 0.3
    mid = piecewise_at(keys, 15.1)
    assert 0.0 < mid < 0.3  # gradual, not a jump inside the shot
    assert all(a <= b for (a, _), (b, _) in pairwise(keys))


def test_auto_lift_cut_step_is_half_a_frame_early():
    curve = [(i / 4, 130.0) for i in range(40)] + [(10 + i / 4, 55.0) for i in range(40)]
    keys = auto_lift(curve, [0.0, 10.0, 20.0])
    assert piecewise_at(keys, 10 - 1 / 30) == 0.0  # last frame of shot A
    assert piecewise_at(keys, 10 - 1 / 90) == 0.3  # the step lies before the cut frame


def test_reframe_filters():
    box = Box(464, 266, 0, 284).inset(2)
    assert box == Box(460, 262, 2, 286)
    assert (
        reframe.crop(box, y="if(lt(t,1),300,286)") == "crop=460:262:x='2':y='if(lt(t,1),300,286)'"
    )
    assert reframe.upscale(1920, 1080).startswith("spp=4:3,")
    assert reframe.cfr(Fraction(30)) == "fps=30/1"

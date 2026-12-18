"""Pure helpers behind the editing tools."""

import math

from animfix import server
from animfix.cascadeur import runtime


def test_ramp_eases_around_frames():
    weights = runtime._ramp([10, 11], falloff=2)
    assert weights[10] == weights[11] == 1.0
    assert 0.0 < weights[8] < weights[9] < 1.0
    assert weights[9] == weights[12] and weights[8] == weights[13]
    assert 7 not in weights and 14 not in weights


def test_ramp_without_falloff():
    assert runtime._ramp([3, 3, 5], falloff=0) == {3: 1.0, 5: 1.0}


def test_handbook_topics():
    listing = server.cascadeur_handbook()
    for topic in (
        "rig",
        "keys",
        "editing",
        "render",
        "selection",
        "tools",
        "workflows",
        "locomotion",
        "engines",
        "api",
    ):
        assert topic in listing
        assert server.cascadeur_handbook(topic)


def test_rotate_keeps_distance_and_turns():
    vec = [0.0, -40.0, 0.0]  # a shin pointing down from the knee
    out = runtime._rotate(vec, [1.0, 0.0, 0.0], math.radians(90))
    assert math.isclose(math.dist(out, [0, 0, 0]), 40.0, rel_tol=1e-9)
    assert math.isclose(out[1], 0.0, abs_tol=1e-9) and math.isclose(abs(out[2]), 40.0, rel_tol=1e-9)


def test_cross_is_perpendicular():
    a, b = [1.0, 2.0, 3.0], [-2.0, 0.5, 4.0]
    c = runtime._cross(a, b)
    assert abs(sum(x * y for x, y in zip(a, c, strict=True))) < 1e-9
    assert abs(sum(x * y for x, y in zip(b, c, strict=True))) < 1e-9

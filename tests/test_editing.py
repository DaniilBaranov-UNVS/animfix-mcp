"""Pure helpers behind the editing tools."""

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
    for topic in ("rig", "keys", "editing", "selection", "tools", "workflows", "api"):
        assert topic in listing
        assert server.cascadeur_handbook(topic)

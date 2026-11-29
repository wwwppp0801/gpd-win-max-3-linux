import pytest

from gpd_tdp import config


def test_presets_exact():
    assert [(w, l) for w, l, _ in config.PRESETS] == [
        (25, "省电"), (35, "轻载"), (45, "平衡"), (60, "高性能"), (80, "狂暴")]


@pytest.mark.parametrize("watts,profile", [
    (25, "low-power"), (35, "low-power"), (45, "balanced"), (60, "performance"), (80, "performance"),
])
def test_preset_profile_mapping(watts, profile):
    assert config.profile_for_watts(watts) == profile


@pytest.mark.parametrize("watts,profile", [
    (15, "low-power"), (30, "low-power"), (40, "balanced"), (50, "balanced"), (55, "balanced"),
    (65, "performance"), (100, "performance"), (110, "performance"),
])
def test_free_form_mapping(watts, profile):
    assert config.profile_for_watts(watts) == profile


def test_resolve_profile():
    assert config.resolve_profile("auto", 25) == "low-power"
    assert config.resolve_profile("balanced", 80) == "balanced"


def test_helper_mapping_agrees_with_config(helper):
    for w in range(config.MIN_W, config.MAX_W + 1, config.STEP_W):
        assert helper.profile_for_watts(w) == config.profile_for_watts(w)


def test_watts_to_mw_and_clamp():
    assert config.watts_to_mw(55) == 55000
    assert config.clamp_watts(7) == 15
    assert config.clamp_watts(200) == 110
    assert config.clamp_watts(47.4) == 45
    assert config.clamp_watts(48) == 50


def test_presets_within_slider_range():
    for w, _l, p in config.PRESETS:
        assert config.MIN_W <= w <= config.MAX_W and w % config.STEP_W == 0
        assert p in ("low-power", "balanced", "performance")

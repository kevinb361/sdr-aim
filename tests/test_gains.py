import pytest

from sdr_aim.gains import GainError, Stage, airspy_presets, airspy_stage_map, choose_presets, grid_presets, initial_gains
from sdr_aim.synth import AIRSPY_STAGES


def test_airspy_presets_match_libairspy():
    p = airspy_presets(AIRSPY_STAGES)
    assert len(p) == 41                                   # 44 presets, 3 repeats (as aim700 measured live)
    d = dict(p)
    assert d["linearity 17"] == {"LNA": 12, "MIX": 8, "VGA": 11}
    assert d["linearity 21"] == {"LNA": 14, "MIX": 12, "VGA": 13}
    assert d["linearity 0"] == {"LNA": 0, "MIX": 0, "VGA": 4}
    for dup in ("sensitivity 0", "sensitivity 20", "sensitivity 21"):   # same stage values as linearity 0/20/21
        assert dup not in d
    assert d["sensitivity 13"] == {"LNA": 14, "MIX": 9, "VGA": 5}


def test_airspy_preset_names_follow_device_stage_names():
    soapy_style = [Stage("LNA", 0, 15, 1), Stage("MIX", 0, 15, 1), Stage("VGA", 0, 15, 1)]
    assert dict(airspy_presets(soapy_style))["linearity 17"] == {"LNA": 12, "MIX": 8, "VGA": 11}
    mixer = [Stage("lna", 0, 14, 1), Stage("Mixer", 0, 15, 1), Stage("vga", 0, 15, 1)]
    assert dict(airspy_presets(mixer))["linearity 17"] == {"lna": 12, "Mixer": 8, "vga": 11}


def test_airspy_hf_is_not_matched():
    hf = [Stage("LNA", 0, 6, 6), Stage("RF", -48, 0, 6)]
    assert airspy_stage_map(hf) is None
    kind, presets = choose_presets("auto", hf, True, 5, 60)
    assert kind == "grid"
    with pytest.raises(GainError):
        choose_presets("airspy", hf, True, 5, 60)


def test_stage_snap_and_values():
    s = Stage("TUNER", 0, 49.6, 0.1)
    assert s.snap(12.34) == 12.3 and s.snap(-5) == 0 and s.snap(99) == 49.6
    assert Stage("X", 0, 3, 1).values() == [0, 1, 2, 3]
    assert Stage("Y", 0, 1, 0).step > 0                   # a device reporting step 0 still gets a usable step


def test_grid_presets_cap_and_coverage():
    stages = [Stage("AMP", 0, 14, 14), Stage("LNA", 0, 40, 8), Stage("VGA", 0, 62, 2)]
    p = grid_presets(stages, points=5, max_points=60)
    assert 0 < len(p) <= 60
    amps = {g["AMP"] for _, g in p}
    assert amps == {0, 14}                                # a two-value stage keeps both values
    vgas = sorted({g["VGA"] for _, g in p})
    assert vgas[0] == 0 and vgas[-1] == 62                # ends of the range always tried


def test_grid_cap_below_endpoint_product_is_balanced():
    stages = [Stage("A", 0, 1, 1), Stage("B", 0, 1, 1), Stage("C", 0, 1, 1)]
    p = [g for _, g in grid_presets(stages, points=2, max_points=2)]
    assert p == [{"A": 0, "B": 0, "C": 0}, {"A": 1, "B": 1, "C": 1}]     # review 01 N3: not two all-minimum A/B rows
    p4 = [g for _, g in grid_presets(stages, points=2, max_points=4)]
    assert len(p4) == 4 and {g["A"] for g in p4} == {0, 1} and p4[-1] == {"A": 1, "B": 1, "C": 1}


def test_grid_single_stage():
    p = grid_presets([Stage("TUNER", 0, 49.6, 0.1)], points=8, max_points=60)
    vals = [g["TUNER"] for _, g in p]
    assert len(vals) == 8 and vals[0] == 0 and vals[-1] == 49.6


def test_choose_presets_auto():
    assert choose_presets("auto", AIRSPY_STAGES, True, 5, 60)[0] == "airspy"
    assert choose_presets("auto", AIRSPY_STAGES, False, 5, 60)[0] == "grid"
    assert choose_presets("grid", AIRSPY_STAGES, True, 3, 60)[0] == "grid"


def test_initial_gains():
    g = initial_gains(AIRSPY_STAGES, {"LNA": 12, "MIX": 8}, {"vga": 3})
    assert g == {"LNA": 12, "MIX": 8, "VGA": 3}
    assert initial_gains(AIRSPY_STAGES, {}, {})["MIX"] == 8   # unset stage starts mid-range (7.5 -> 8)
    with pytest.raises(GainError, match="no gain stage"):
        initial_gains(AIRSPY_STAGES, {"IF": 3}, {})
    with pytest.raises(GainError, match="outside"):
        initial_gains(AIRSPY_STAGES, {}, {"LNA": 15})

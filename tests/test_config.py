from pathlib import Path

import pytest

from sdr_aim.config import ConfigError, load_config, parse_config, parse_gain_overrides, parse_pins, remote_args

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "lcra-700.yaml"


def test_example_config_loads():
    cfg = load_config(EXAMPLE)
    assert cfg.backend == "airspy_rx"
    assert cfg.center_hz == 771_500_000 and cfg.rate == 10_000_000
    assert cfg.airspy_rx.serial is None  # the example selects the first device; it ships no serial
    assert cfg.soapy.args == "driver=airspy"
    assert [s.label for s in cfg.sites] == ["Cibolo", "New Braunfels", "Seguin", "Smithson Valley"]
    seguin = cfg.site("Seguin")
    assert seguin.usual == 769_268_750 and len(seguin.candidates) == 7
    assert cfg.gains.initial == {"LNA": 12, "MIX": 8, "VGA": 11}


def test_frequencies_are_exact_integers(cfg):
    a = cfg.site("Alpha")
    assert a.usual == 99_800_000 and a.usual in a.candidates


def test_unknown_key_rejected(raw):
    raw["radio"]["centre_mhz"] = 1
    with pytest.raises(ConfigError, match="unknown key"):
        parse_config(raw)


def test_usual_must_be_a_candidate(raw):
    raw["systems"][0]["sites"][0]["usual_cc_mhz"] = 99.85
    with pytest.raises(ConfigError, match="not in control_channels_mhz"):
        parse_config(raw)


def test_out_of_window_channel_rejected(raw):
    raw["systems"][0]["sites"][0]["control_channels_mhz"].append(100.49)   # inside rate/2 but past the edge margin
    with pytest.raises(ConfigError, match="outside the capture window"):
        parse_config(raw)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "770", True, -1])
def test_bad_frequency_values(raw, bad):
    raw["systems"][0]["sites"][1]["control_channels_mhz"] = [bad]
    raw["systems"][0]["sites"][1].pop("usual_cc_mhz")
    with pytest.raises(ConfigError):
        parse_config(raw)


def test_nfft_power_of_two(raw):
    raw["measure"]["nfft"] = 3000
    with pytest.raises(ConfigError, match="power of two"):
        parse_config(raw)


def test_system_filter_and_duplicate_labels(raw):
    raw["systems"].append({"name": "Other", "sites": [{"name": "Alpha", "control_channels_mhz": [100.0]}]})
    both = parse_config(raw)
    assert [s.label for s in both.sites] == ["Test/Alpha", "Bravo", "Charlie", "Other/Alpha"]
    only = parse_config(raw, ["Other"])
    assert [s.label for s in only.sites] == ["Alpha"]
    with pytest.raises(ConfigError, match="unknown system"):
        parse_config(raw, ["Nope"])


def test_label_collision_rejected(raw):
    # Review 01 B2: A/X, B/X and a site literally named "A/X" in system C would share a label and drop a site.
    raw["systems"] = [
        {"name": "A", "sites": [{"name": "X", "control_channels_mhz": [99.8]}]},
        {"name": "B", "sites": [{"name": "X", "control_channels_mhz": [100.1]}]},
        {"name": "C", "sites": [{"name": "A/X", "control_channels_mhz": [100.2]}]},
    ]
    with pytest.raises(ConfigError, match="would both be shown as 'A/X'"):
        parse_config(raw)
    raw["systems"][2]["sites"][0]["name"] = "Y"
    assert [s.label for s in parse_config(raw).sites] == ["A/X", "B/X", "Y"]


def test_fft_too_coarse_for_channel(raw):
    # Review 01 N2: 10 MS/s with nfft 256 gives 39 kHz bins; a 12 kHz channel could hold none.
    raw["radio"]["center_mhz"] = 771.5
    raw["radio"]["rate"] = 10_000_000
    raw["measure"]["nfft"] = 256
    for site in raw["systems"][0]["sites"]:
        site["control_channels_mhz"] = [771.52]
        site.pop("usual_cc_mhz")
    with pytest.raises(ConfigError, match="too coarse.*use nfft 4096 or more"):
        parse_config(raw)
    raw["measure"]["nfft"] = 4096
    raw["systems"][0]["sites"] = raw["systems"][0]["sites"][:1]
    assert parse_config(raw).measure.nfft == 4096


def test_pins(cfg):
    assert parse_pins(["Alpha=99.9"], cfg) == {"Alpha": 99_900_000}
    for bad, msg in (["Bogus=100"], "unknown site"), (["Alpha=nan"], "not a usable"), (["Alpha=800"], "outside"), \
                     (["Alpha"], "SITE=MHz"), (["Alpha=x"], "not a number"):
        with pytest.raises(ConfigError, match=msg):
            parse_pins(bad, cfg)


def test_gain_overrides():
    assert parse_gain_overrides(["LNA=12", "vga=3.5"]) == {"LNA": 12.0, "vga": 3.5}
    for bad in (["LNA"], ["LNA=x"], ["LNA=inf"]):
        with pytest.raises(ConfigError):
            parse_gain_overrides(bad)


def test_remote_args():
    assert remote_args("sdr-host", "airspy") == "driver=remote,remote=tcp://sdr-host:55132,remote:driver=airspy"
    assert remote_args("192.0.2.5:6000", "rtlsdr").startswith("driver=remote,remote=tcp://192.0.2.5:6000,")
    for bad in ("", "a,b", "h:x", ":1"):
        with pytest.raises(ConfigError):
            remote_args(bad, "airspy")


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nope.yaml")

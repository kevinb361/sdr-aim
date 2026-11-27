"""Shared fixtures. Everything here is synthetic: no radio, no network, no files outside tmp_path."""
from __future__ import annotations

import copy

import pytest

from sdr_aim.config import parse_config
from sdr_aim.dsp import Analyzer
from sdr_aim.synth import Carrier, SignalModel, SyntheticBackend

CENTER = 100_000_000
RATE = 1_000_000
NFFT = 2048

BASE = {
    "title": "Test aiming",
    "radio": {"backend": "synthetic", "center_mhz": 100.0, "rate": RATE,
              "gains": {"initial": {"LNA": 12, "MIX": 8, "VGA": 11}}},
    "measure": {"nfft": NFFT, "frames": 2, "channel_width_khz": 12, "read_timeout_s": 1, "settle_s": 0,
                "start_tries": 2, "retry_delay_s": 0},
    "verify": {"seconds": 0.2},
    "sweep": {"frames": 2, "log": None},
    "systems": [{"name": "Test", "sites": [
        {"name": "Alpha", "control_channels_mhz": [99.8, 99.9, 100.1], "usual_cc_mhz": 99.8},
        {"name": "Bravo", "control_channels_mhz": [100.2, 100.3], "usual_cc_mhz": 100.2},
        {"name": "Charlie", "control_channels_mhz": [100.35], "usual_cc_mhz": 100.35},
    ]}],
}


def mhz(x: float) -> int:
    return int(round(x * 1e6))


@pytest.fixture
def raw():
    return copy.deepcopy(BASE)


@pytest.fixture
def cfg(raw):
    return parse_config(raw)


@pytest.fixture
def analyzer(cfg):
    m = cfg.measure
    return Analyzer(cfg.center_hz, cfg.rate, m.nfft, m.frames, m.channel_width_hz)


def make_backend(carriers, **kw) -> SyntheticBackend:
    model_kw = {k: kw.pop(k) for k in ("noise_rms", "ref_gain", "knee_gain", "seed") if k in kw}
    model = SignalModel(CENTER, RATE, carriers, block=NFFT, **model_kw)
    return SyntheticBackend(model, **kw)


def all_on(levels=(20.0, 14.0, 9.0)):
    """Each site's usual control channel, continuous."""
    return [Carrier(mhz(99.8), levels[0]), Carrier(mhz(100.2), levels[1]), Carrier(mhz(100.35), levels[2])]

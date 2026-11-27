"""The live loop with scripted keys and the synthetic radio (no terminal, no hardware)."""
import pytest

from sdr_aim.app import assign_keys, run_live
from sdr_aim.backends import Stalled
from sdr_aim.dsp import Analyzer
from sdr_aim.gains import Stage, airspy_presets
from sdr_aim.synth import AIRSPY_STAGES, Carrier
from sdr_aim.ui import strip_ansi

from conftest import all_on, make_backend, mhz


class Keys:
    """poll(): one scripted entry per live-view frame (None = no key). wait(): the next real key."""

    def __init__(self, script):
        self.script = list(script)

    def poll(self):
        return self.script.pop(0) if self.script else "q"

    def wait(self):
        while self.script:
            k = self.script.pop(0)
            if k is not None:
                return k
        return "q"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 0.25
        return self.t


PICK = ("linearity 21", "linearity 17", "linearity 10", "sensitivity 10", "linearity 3")


def presets_named(names=PICK):
    allp = dict(airspy_presets(AIRSPY_STAGES))
    return [(n, allp[n]) for n in names]


def live(cfg, backend, script, presets=None, gains=None, pins=None):
    m = cfg.measure
    an = Analyzer(cfg.center_hz, cfg.rate, m.nfft, m.frames, m.channel_width_hz)
    gains = dict(gains or {"LNA": 12, "MIX": 8, "VGA": 11})
    screens = []
    run_live(cfg, backend, an, AIRSPY_STAGES, presets or presets_named(), gains, pins or {},
             Keys(script), screens.append, clock=Clock(), stamp=lambda: "12:00:00")
    return gains, [strip_ansi(s).lstrip() for s in screens]


def test_quit(cfg):
    b = make_backend(all_on(), knee_gain=0)
    gains, screens = live(cfg, b, [None, None, "q"])
    assert gains == {"LNA": 12, "MIX": 8, "VGA": 11}
    assert screens[0].startswith("Checking which control channel")
    text = screens[-1]
    assert "Test aiming" in text and "Weakest: Charlie" in text and text.count("(carrier-checked)") == 3
    assert "Gain: LNA 12  MIX 8  VGA 11" in text and "no near-full-scale samples seen" in text


def test_gain_keys_step_and_clamp(cfg):
    b = make_backend(all_on(), knee_gain=0)
    gains, screens = live(cfg, b, ["V"] * 6 + ["l", "m", "M", None, "q"])
    assert gains == {"LNA": 11, "MIX": 8, "VGA": 15}
    assert b.gain_history[-1] == gains                           # the radio got the last setting
    assert "Gain: LNA 11  MIX 8  VGA 15" in screens[-1]


def test_sweep_then_use_best(cfg):
    b = make_backend(all_on((15.0, 12.0, 9.0)), knee_gain=30)
    gains, screens = live(cfg, b, [None, "a", "u", None, "q"])
    assert gains == {"LNA": 14, "MIX": 12, "VGA": 13}           # more gain is better and nothing clips here
    res = next(s for s in screens if s.startswith("Gain sweep results"))
    assert "BEST linearity 21" in res
    assert any(s.startswith("Gain sweep  1/5  testing linearity 21") for s in screens)
    assert "Using the sweep's best: LNA 14  MIX 12  VGA 13" in screens[-1]
    assert b.gain_history[-1] == gains


def test_sweep_other_key_keeps_gains(cfg):
    b = make_backend(all_on(), knee_gain=30)
    gains, screens = live(cfg, b, ["a", "x", None, "q"])
    assert gains == {"LNA": 12, "MIX": 8, "VGA": 11}
    assert b.gain_history[-1] == gains and "Using the sweep" not in screens[-1]


def test_unverified_site_blocks_winner(cfg):
    carriers = [Carrier(mhz(99.8), 15.0), Carrier(mhz(100.2), 12.0)]       # Charlie silent
    b = make_backend(carriers, knee_gain=30)
    gains, screens = live(cfg, b, [None, "a", "u", None, "q"])
    assert gains == {"LNA": 12, "MIX": 8, "VGA": 11}               # `u` did nothing: no winner
    assert "Charlie" in screens[2] and "UNVERIFIED" in screens[2]
    assert "the sweep will not name a winner" in screens[2]
    res = next(s for s in screens if s.startswith("Gain sweep results"))
    assert "No winner named: Charlie" in res and "BEST" not in res


def test_alternate_channel_shown(cfg):
    carriers = [Carrier(mhz(99.9), 15.0), Carrier(mhz(100.2), 12.0), Carrier(mhz(100.35), 10.0)]
    b = make_backend(carriers, knee_gain=0)
    _, screens = live(cfg, b, [None, "q"])
    alpha = next(line for line in screens[-1].splitlines() if line.strip().startswith("Alpha"))
    assert "ALTERNATE channel" in alpha and "CC 99.90000 MHz" in alpha


def test_no_verified_site_nothing_to_sweep(cfg):
    b = make_backend([], knee_gain=0)
    gains, screens = live(cfg, b, [None, "a", None, "q"])
    assert "No site has a verified control channel: nothing to sweep." in screens[-2] + screens[-1]


def test_recheck_and_reset(cfg):
    b = make_backend(all_on(), knee_gain=0)
    _, screens = live(cfg, b, [None, "c", None, "r", None, "q"])
    assert any(s.startswith("Re-checking control channels") for s in screens)


def test_stall_propagates(cfg):
    b = make_backend(all_on(), knee_gain=0, stall_after_reads=150)
    with pytest.raises(Stalled):
        live(cfg, b, [None] * 1000)


def test_assign_keys():
    assert assign_keys(AIRSPY_STAGES) == {"LNA": "l", "MIX": "m", "VGA": "v"}
    hack = [Stage("AMP", 0, 14, 14), Stage("LNA", 0, 40, 8), Stage("VGA", 0, 62, 2)]
    assert assign_keys(hack) == {"AMP": "m", "LNA": "l", "VGA": "v"}     # a/c/q/r/u are command keys
    assert assign_keys([Stage("TUNER", 0, 49.6, 0.1)]) == {"TUNER": "t"}

"""Synthetic IQ through the real analyzer, meter and carrier check."""
import numpy as np
import pytest

from sdr_aim.ccpick import is_alternate, verify_cc
from sdr_aim.meter import LiveMeter, quality, trend_word
from sdr_aim.synth import Carrier

from conftest import all_on, make_backend, mhz

GAINS = {"LNA": 12, "MIX": 8, "VGA": 11}


def test_levels_track_known_snr(cfg, analyzer):
    b = make_backend(all_on((25.0, 15.0, 8.0)), knee_gain=0)        # knee 0: no receiver-noise penalty
    b.start(GAINS)
    psd, clip = analyzer.spectrum(b)
    lv = analyzer.levels(psd, {"Alpha": mhz(99.8), "Bravo": mhz(100.2), "Charlie": mhz(100.35), "Empty": mhz(100.0)})
    assert lv["Alpha"] > lv["Bravo"] > lv["Charlie"] > lv["Empty"]
    # Hann window spreads the carrier edges a little; the reading is within a few dB of the injected SNR.
    assert lv["Alpha"] == pytest.approx(25.0 - 10 * np.log10(12 / 9), abs=2.5)
    assert abs(lv["Empty"]) < 1.5
    assert clip == 0


def test_clip_detection(analyzer):
    b = make_backend(all_on(), noise_rms=0.5)
    b.start({"LNA": 14, "MIX": 15, "VGA": 15})                       # +13 dB over ref: samples hit full scale
    _, clip = analyzer.spectrum(b)
    assert clip > 0.001


def test_more_gain_helps_until_the_knee(analyzer):
    b = make_backend(all_on((15.0, 15.0, 15.0)), knee_gain=30)
    b.start({"LNA": 0, "MIX": 0, "VGA": 4})
    low = analyzer.levels(analyzer.spectrum(b)[0], {"A": mhz(99.8)})["A"]
    b.set_gains({"LNA": 14, "MIX": 12, "VGA": 13})
    high = analyzer.levels(analyzer.spectrum(b)[0], {"A": mhz(99.8)})["A"]
    assert high > low + 10


def test_meter_trend_and_best():
    m = LiveMeter(["S"])
    t = 1000.0
    for i in range(10):                     # 10 dB for 2.5 s
        m.update(t + i * 0.25, {"S": 10.0})
    rows = m.update(t + 2.5, {"S": 10.0})
    assert rows[0][2] == pytest.approx(0.0) and trend_word(rows[0][2]) == "steady"
    for i in range(1, 5):                   # then 14 dB for 1 s
        rows = m.update(t + 2.5 + i * 0.25, {"S": 14.0})
    cur, trend = rows[0][1], rows[0][2]
    assert cur > 12 and trend >= 1.0 and trend_word(trend) == "better"
    assert m.best["S"] == pytest.approx(cur)
    for i in range(1, 25):                  # drop to 5 dB: trend worse, best kept
        rows = m.update(t + 3.5 + i * 0.25, {"S": 5.0})
        if i == 6:
            assert trend_word(rows[0][2]) == "worse"
    assert m.best["S"] > 12 and rows[0][1] == pytest.approx(5.0)


def test_quality_words():
    assert [quality(x)[0] for x in (25, 15, 9, 6, 2)] == ["Excellent", "Good", "OK", "Weak", "Poor"]


def test_verify_with_bursty_voice(cfg, analyzer):
    carriers = [
        Carrier(mhz(99.8), 10.0),                                   # Alpha usual: continuous
        Carrier(mhz(99.9), 30.0, on_blocks=15, off_blocks=15),      # Alpha: strong bursty voice
        Carrier(mhz(100.3), 12.0),                                  # Bravo: usual (100.2) absent, alternate on
        Carrier(mhz(100.2), 25.0, on_blocks=10, off_blocks=20),     # Bravo usual only bursty: not continuous
        Carrier(mhz(100.35), 30.0, on_blocks=12, off_blocks=12),    # Charlie: voice only -> UNVERIFIED
    ]
    b = make_backend(carriers, knee_gain=0)
    b.start(GAINS)
    ver = verify_cc(b, analyzer, cfg.sites, {}, cfg.verify)
    assert ver["Alpha"] == (mhz(99.8), "carrier-checked, usual channel")
    f, st = ver["Bravo"]
    assert f == mhz(100.3) and is_alternate(st)
    f, st = ver["Charlie"]
    assert f is None and st.startswith("no continuous carrier")


def test_verify_long_voice_does_not_displace_usual(cfg, analyzer):
    carriers = [Carrier(mhz(99.8), 8.0), Carrier(mhz(100.1), 30.0, on_blocks=100000, off_blocks=1),
                Carrier(mhz(100.2), 12.0), Carrier(mhz(100.35), 12.0)]
    b = make_backend(carriers, knee_gain=0)
    b.start(GAINS)
    ver = verify_cc(b, analyzer, cfg.sites, {}, cfg.verify)
    assert ver["Alpha"][0] == mhz(99.8)


def test_verify_ambiguous_and_pinned(cfg, analyzer):
    carriers = [Carrier(mhz(99.9), 15.0), Carrier(mhz(100.1), 14.0),      # Alpha usual absent; two lookalikes
                Carrier(mhz(100.2), 12.0), Carrier(mhz(100.35), 12.0)]
    b = make_backend(carriers, knee_gain=0)
    b.start(GAINS)
    ver = verify_cc(b, analyzer, cfg.sites, {}, cfg.verify)
    assert ver["Alpha"][0] is None and ver["Alpha"][1].startswith("ambiguous")
    ver = verify_cc(b, analyzer, cfg.sites, {"Alpha": mhz(100.1)}, cfg.verify)
    assert ver["Alpha"] == (mhz(100.1), "carrier-checked, pinned")

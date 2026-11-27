"""Regenerate docs/screenshots/*.txt from synthetic data (no radio): python3 tools/make_screenshots.py

The scene is sdr_aim.synth.demo_model over examples/lcra-700.yaml with a fixed seed, plus one site forced to
UNVERIFIED for the no-winner screen. Colours are stripped; the text is what the terminal shows.
"""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sdr_aim.app import assign_keys  # noqa: E402
from sdr_aim.ccpick import split, verify_cc  # noqa: E402
from sdr_aim.config import load_config  # noqa: E402
from sdr_aim.dsp import Analyzer  # noqa: E402
from sdr_aim.gains import airspy_presets  # noqa: E402
from sdr_aim.meter import LiveMeter  # noqa: E402
from sdr_aim.sweep import show_sweep, sweep  # noqa: E402
from sdr_aim.synth import SyntheticBackend, demo_model  # noqa: E402
from sdr_aim.ui import render, strip_ansi  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
STAMP = "14:05:12"


def main() -> None:
    cfg = load_config(ROOT / "examples" / "lcra-700.yaml")
    # Smaller FFT than the example's 65536 so the script runs in seconds; the screens look the same.
    cfg = dataclasses.replace(cfg, measure=dataclasses.replace(cfg.measure, nfft=8192, frames=4),
                              verify=dataclasses.replace(cfg.verify, seconds=0.5),
                              sweep=dataclasses.replace(cfg.sweep, frames=2))
    an = Analyzer(cfg.center_hz, cfg.rate, cfg.measure.nfft, cfg.measure.frames, cfg.measure.channel_width_hz)
    model = demo_model(cfg.center_hz, cfg.rate, cfg.sites, block=cfg.measure.nfft, seed=11)
    b = SyntheticBackend(model)
    stages = b.stages
    gains = {"LNA": 12.0, "MIX": 8.0, "VGA": 11.0}
    b.connect()
    b.start(gains)
    cc, unverified, labels = split(verify_cc(b, an, cfg.sites, {}, cfg.verify))
    meter = LiveMeter(cc)
    t = 0.0
    for _ in range(20):
        psd, clip = an.spectrum(b)
        t += 0.25
        rows = meter.update(t, an.levels(psd, cc))
    keys = assign_keys(stages)
    live = render(cfg.title, rows, meter.best, stages, gains, clip, cfg.measure.clip_limit, cc, unverified, keys,
                  "", labels, clock=STAMP)
    ranked = sweep(b, an, airspy_presets(stages), cc, cfg.sweep, cfg.measure.clip_limit)
    screen, _ = show_sweep(ranked, gains, stages, unverified, cfg.sweep, cfg.measure.clip_limit, clock=STAMP)
    blocked, _ = show_sweep(ranked, gains, stages, {"Smithson Valley": "no continuous carrier"}, cfg.sweep,
                            cfg.measure.clip_limit, clock=STAMP)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in (("live.txt", live), ("sweep.txt", screen), ("sweep-unverified.txt", blocked)):
        clean = "\n".join(line.rstrip() for line in strip_ansi(text).strip("\n").splitlines()) + "\n"
        (OUT / name).write_text(clean, encoding="utf-8")
        print(f"wrote {OUT / name}")


if __name__ == "__main__":
    main()

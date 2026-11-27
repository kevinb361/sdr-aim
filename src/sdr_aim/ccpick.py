"""Which control channel each site is on, judged by carrier continuity (power only, never decoded).

A control channel transmits continuously; a voice channel comes and goes. Each candidate is measured for
`verify.seconds`; one present (>= on_db over the floor) in >= on_fraction of frames is "continuous".

- A pinned channel (--cc) is used only if continuous.
- The site's usual channel wins whenever it is continuous, so a strong, long voice call elsewhere cannot displace it.
- Otherwise a single continuous candidate (or one leading the next by clear_db) is used as an ALTERNATE channel.
- None continuous, or two lookalikes: UNVERIFIED. An unverified site is excluded and the sweep names no winner.
"""
from __future__ import annotations

import numpy as np

from .backends.base import Backend
from .config import Site, VerifyConfig, fmt_mhz
from .dsp import Analyzer

Stats = dict[int, tuple[float, float]]        # freq Hz -> (on fraction, median dB)


def pick_cc(stats: Stats, usual: int | None, vc: VerifyConfig, pinned: int | None = None) -> tuple[int | None, str]:
    """Returns (freq or None, status)."""
    if pinned is not None:
        on, _ = stats[pinned]
        if on >= vc.on_fraction:
            return pinned, "carrier-checked, pinned"
        return None, f"pinned {fmt_mhz(pinned)} MHz not continuously present ({on * 100:.0f}% of frames)"
    if usual is not None and usual in stats and stats[usual][0] >= vc.on_fraction:
        return usual, "carrier-checked, usual channel"
    cont = sorted(((m, f) for f, (on, m) in stats.items() if on >= vc.on_fraction), reverse=True)
    if not cont:
        f, (on, _) = max(stats.items(), key=lambda kv: kv[1][0])
        return None, f"no continuous carrier (best {fmt_mhz(f)} MHz on {on * 100:.0f}% of frames)"
    if len(cont) > 1 and cont[0][0] - cont[1][0] < vc.clear_db:
        return None, f"ambiguous: {fmt_mhz(cont[0][1])} and {fmt_mhz(cont[1][1])} MHz both continuous"
    if usual is None:
        return cont[0][1], "carrier-checked"
    return cont[0][1], "carrier-checked, ALTERNATE channel (usual one absent)"


def is_alternate(status: str) -> bool:
    return "ALTERNATE" in status


def verify_frames(analyzer: Analyzer, vc: VerifyConfig) -> int:
    return max(10, int(vc.seconds / analyzer.seconds_per_spectrum))


def verify_cc(backend: Backend, analyzer: Analyzer, sites: tuple[Site, ...], pins: dict[str, int],
              vc: VerifyConfig) -> dict[str, tuple[int | None, str]]:
    """{site label: (freq or None, status)}."""
    samples = {s.label: {f: [] for f in ([pins[s.label]] if s.label in pins else s.candidates)} for s in sites}
    for _ in range(verify_frames(analyzer, vc)):
        psd, _ = analyzer.spectrum(backend)
        fl = analyzer.floor(psd)
        for cands in samples.values():
            for f, v in cands.items():
                v.append(analyzer.band_level(psd, f, fl))
    out = {}
    for s in sites:
        cands = samples[s.label]
        stats = {f: (float(np.mean(np.array(v) >= vc.on_db)), float(np.median(v))) for f, v in cands.items()}
        out[s.label] = pick_cc(stats, s.usual, vc, pins.get(s.label))
    return out


def split(ver: dict[str, tuple[int | None, str]]) -> tuple[dict[str, int], dict[str, str], dict[str, str]]:
    """(verified {site: freq}, unverified {site: why}, verified statuses {site: status})."""
    cc = {s: f for s, (f, st) in ver.items() if f is not None}
    unverified = {s: st for s, (f, st) in ver.items() if f is None}
    labels = {s: st for s, (f, st) in ver.items() if f is not None}
    return cc, unverified, labels

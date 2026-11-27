"""Gain sweep: measure every preset, re-check the top few, rank on the weakest site, never name an unsafe winner."""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .backends.base import Backend
from .config import SweepConfig, fmt_mhz
from .dsp import Analyzer
from .gains import Gains, Preset, Stage, fmt_gain, total_gain
from .meter import BOLD, DIM, GREEN, RED, RESET, quality


@dataclass
class Row:
    label: str
    gains: Gains
    avg: dict[str, float]
    clip: float
    runs: int

    @property
    def weakest(self) -> float:
        return min(self.avg.values())


def score(snrs: dict[str, float]) -> tuple[float, float]:
    return (min(snrs.values()), sum(snrs.values()))


def measure(backend: Backend, analyzer: Analyzer, gains: Gains, cc: dict[str, int], frames: int) -> tuple[dict[str, float], float]:
    backend.set_gains(gains)
    acc: dict[str, list[float]] = {s: [] for s in cc}
    clips = []
    for _ in range(frames):
        psd, clip = analyzer.spectrum(backend)
        clips.append(clip)
        for s, v in analyzer.levels(psd, cc).items():
            acc[s].append(v)
    return {s: float(np.mean(v)) for s, v in acc.items()}, max(clips)


def sweep(backend: Backend, analyzer: Analyzer, presets: list[Preset], cc: dict[str, int], sc: SweepConfig,
          clip_limit: float, progress: Callable[[str], None] = lambda s: None) -> list[Row]:
    results: dict[str, dict] = {}
    for n, (label, gains) in enumerate(presets, 1):
        progress(f"{n}/{len(presets)}  testing {label}")
        snrs, clip = measure(backend, analyzer, gains, cc, sc.frames)
        results[label] = {"gains": gains, "runs": [snrs], "clip": clip}
    ok = [k for k, v in results.items() if v["clip"] <= clip_limit]
    top = sorted(ok, key=lambda k: score(results[k]["runs"][0]), reverse=True)[:sc.recheck_top]
    for rnd in range(sc.recheck_rounds):
        for label in top:
            progress(f"re-checking the top {len(top)} (round {rnd + 1}/{sc.recheck_rounds}): {label}")
            snrs, clip = measure(backend, analyzer, results[label]["gains"], cc, sc.frames)
            results[label]["runs"].append(snrs)
            results[label]["clip"] = max(results[label]["clip"], clip)
    ranked = []
    for label, v in results.items():
        avg = {s: float(np.mean([r[s] for r in v["runs"]])) for s in cc}
        ranked.append(Row(label, v["gains"], avg, v["clip"], len(v["runs"])))
    ranked.sort(key=lambda r: (r.clip <= clip_limit, score(r.avg)), reverse=True)
    return ranked


def ties(eligible: list[Row], tie_db: float) -> list[Row]:
    """Rows whose weakest site is within tie_db of the best row's (the best row included)."""
    if not eligible:
        return []
    top = eligible[0].weakest
    return [r for r in eligible if top - r.weakest <= tie_db]


def show_sweep(ranked: list[Row], current: Gains, stages: list[Stage], unverified: dict[str, str],
               sc: SweepConfig, clip_limit: float, clock: str | None = None) -> tuple[str, Gains | None]:
    """The results screen, and the gains `u` may apply (None when no winner may be named)."""
    sites = list(ranked[0].avg) if ranked else []
    eligible = [r for r in ranked if r.clip <= clip_limit] if not unverified else []
    stamp = clock if clock is not None else time.strftime("%H:%M:%S")
    heads = " ".join(f"{s.name[:5]:>5}" for s in stages)
    lines = ["\x1b[H\x1b[2J", f"{BOLD}Gain sweep results{RESET}  {DIM}{stamp}  (scored on the weakest site; top "
             f"{sc.recheck_top} measured {sc.recheck_rounds + 1}x){RESET}", "",
             f"     {'preset':<16} {heads}   " + "  ".join(f"{s[:10]:>10}" for s in sites) + "    weakest"]
    cur_key = tuple(current.get(s.name) for s in stages)
    for i, r in enumerate(ranked[:10]):
        cur = tuple(r.gains.get(s.name) for s in stages) == cur_key
        mark = f"{GREEN}{BOLD}BEST{RESET}" if (eligible and i == 0) else ("now " if cur else "    ")
        hot = f" {RED}near full scale{RESET}" if r.clip > clip_limit else ""
        _, col = quality(r.weakest)
        vals = " ".join(f"{fmt_gain(r.gains[s.name]):>5}" for s in stages)
        lines.append(f"{mark} {r.label:<16} {vals}   " + "  ".join(f"{r.avg[s]:>7.1f} dB" for s in sites)
                     + f"   {col}{r.weakest:5.1f} dB{RESET}{hot}" + (f" {DIM}(x{r.runs}){RESET}" if r.runs > 1 else ""))
    cur_row = next((r for r in ranked if tuple(r.gains.get(s.name) for s in stages) == cur_key), None)
    if cur_row is not None and cur_row not in ranked[:10]:
        lines.append(f"now  {cur_row.label:<16} ... weakest {cur_row.weakest:.1f} dB (rank {ranked.index(cur_row) + 1})")
    if eligible:
        b = eligible[0]
        gains_txt = ", ".join(f"{s.name} {fmt_gain(b.gains[s.name])}" for s in stages)
        lines += ["", f"  Best: {BOLD}{b.label}{RESET} = {gains_txt}   (weakest site {b.weakest:.1f} dB)"]
        tied = ties(eligible, sc.tie_db)
        if len(tied) > 1:
            calm = min(tied, key=lambda r: (total_gain(r.gains), -r.weakest))
            lines.append(f"  {DIM}Tie: {len(tied)} settings are within {sc.tie_db:g} dB of the best on the weakest "
                         f"site. Least gain among them (more headroom): {calm.label}.{RESET}")
        else:
            lines.append(f"  {DIM}Rows within ~{sc.tie_db:g} dB of each other are a tie: prefer the one with less gain "
                         f"(more headroom).{RESET}")
        lines += ["", f"  {DIM}keys: u use best and go back to the live view   any other key: back to the live view{RESET}"]
    elif unverified:
        lines += ["", f"  {RED}{BOLD}No winner named: {', '.join(unverified)} had no carrier-checked control channel.{RESET}",
                  f"  {DIM}(Scores above cover only the verified sites.){RESET}",
                  "", f"  {DIM}any key: back to the live view{RESET}"]
    else:
        lines += ["", f"  {RED}{BOLD}No eligible result: every setting had near-full-scale samples.{RESET}",
                  "", f"  {DIM}any key: back to the live view{RESET}"]
    return "\n".join(lines) + "\n", (dict(eligible[0].gains) if eligible else None)


def save_sweep(path: str | None, ranked: list[Row], cc: dict[str, int], stages: list[Stage]) -> str | None:
    """Append the ranked table to the sweep log; returns the path written, or None when logging is off."""
    if not path:
        return None
    p = os.path.expanduser(path)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(f"# {time.strftime('%F %T')}  cc " + " ".join(f"{s}={fmt_mhz(f)}" for s, f in cc.items()) + "\n")
        for r in ranked:
            g = " ".join(f"{s.name} {fmt_gain(r.gains[s.name])}" for s in stages)
            fh.write(f"{r.label}\t{g}\tclip {r.clip:.4f}\truns {r.runs}\t"
                     + "\t".join(f"{s} {r.avg[s]:.1f}" for s in cc) + "\n")
    return p

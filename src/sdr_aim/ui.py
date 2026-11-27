"""The live screen."""
from __future__ import annotations

import re
import time

from .ccpick import is_alternate
from .config import fmt_mhz
from .gains import Gains, Stage, fmt_gains
from .meter import AMBER, BOLD, DIM, GREEN, RED, RESET, quality

BAR = 30
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def strip_ansi(s: str) -> str:
    return ANSI.sub("", s)


def arrow(trend: float) -> str:
    if trend >= 1.0:
        return f"{GREEN}▲ better{RESET}"
    if trend <= -1.0:
        return f"{RED}▼ worse {RESET}"
    return f"{DIM}• steady{RESET}"


def key_help(stage_keys: dict[str, str]) -> str:
    gk = "   ".join(f"{k}/{k.upper()} {name} -/+" for name, k in stage_keys.items())
    return (f"  {DIM}keys: {RESET}{BOLD}a{RESET}{DIM} gain sweep   c re-check channels   {gk}   r reset best   "
            f"q quit{RESET}")


def render(title: str, rows, best: dict[str, float], stages: list[Stage], gains: Gains, clip: float,
           clip_limit: float, cc: dict[str, int], unverified: dict[str, str], stage_keys: dict[str, str],
           note: str = "", labels: dict[str, str] | None = None, clock: str | None = None) -> str:
    stamp = clock if clock is not None else time.strftime("%H:%M:%S")
    width = max([len(s) for s in list(cc) + list(unverified)] + [16])
    lines = ["\x1b[H\x1b[2J", f"{BOLD}{title}{RESET}  {DIM}{stamp}{RESET}", ""]
    for site, snr, trend in rows:
        word, col = quality(snr)
        n = max(0, min(BAR, int(round(snr))))
        bar = col + "█" * n + RESET + DIM + "·" * (BAR - n) + RESET
        alt = bool(labels) and is_alternate(labels.get(site, ""))
        tag = f"{AMBER}{BOLD}ALTERNATE channel{RESET}" if alt else f"{DIM}(carrier-checked){RESET}"
        lines.append(f"  {site:<{width}} {bar} {col}{snr:4.0f} dB  {word:<9}{RESET} {arrow(trend)}   "
                     f"{DIM}best {best[site]:.0f} dB   CC {fmt_mhz(cc[site])} MHz{RESET} {tag}")
    for site, why in unverified.items():
        lines.append(f"  {site:<{width}} {RED}UNVERIFIED{RESET} {DIM}- {why}; press c to re-check{RESET}")
    if rows:
        worst_site, worst, _ = min(rows, key=lambda r: r[1])
        word, col = quality(worst)
        lines += ["", f"  Weakest: {col}{BOLD}{worst_site} {worst:.0f} dB ({word}){RESET}"
                      f"   - turn slowly, pause a few seconds, keep it rising without dropping the others."]
    if unverified:
        lines.append(f"  {AMBER}Not every site has a carrier-checked control channel: the sweep will not name a "
                     f"winner until it does.{RESET}")
    lines.append("")
    hot = clip > clip_limit
    lines.append(f"  Gain: {fmt_gains(stages, gains)}     "
                 + (f"{RED}{BOLD}near full scale: lower the gain{RESET}" if hot
                    else f"{GREEN}no near-full-scale samples seen{RESET}"))
    if note:
        lines += ["", f"  {AMBER}{note}{RESET}"]
    lines += ["", f"  {DIM}Power reading only: a decoder's control-channel SNR is the final word.{RESET}"]
    lines += ["", key_help(stage_keys), ""]
    return "\n".join(lines) + "\n"


def status_screen(text: str) -> str:
    return f"\x1b[H\x1b[2J{BOLD}{text}{RESET}\n"

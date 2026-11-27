"""Live per-site reading: a 1 s average, a trend against 2-4 s ago, and the best seen."""
from __future__ import annotations

from collections import deque

import numpy as np

GREEN, AMBER, RED, DIM, BOLD, RESET = "\x1b[32m", "\x1b[33m", "\x1b[31m", "\x1b[2m", "\x1b[1m", "\x1b[0m"


def quality(snr: float) -> tuple[str, str]:
    if snr >= 20:
        return "Excellent", GREEN
    if snr >= 12:
        return "Good", GREEN
    if snr >= 8:
        return "OK", AMBER
    if snr >= 5:
        return "Weak", AMBER
    return "Poor", RED


def trend_word(trend: float) -> str:
    if trend >= 1.0:
        return "better"
    if trend <= -1.0:
        return "worse"
    return "steady"


class SiteMeter:
    WINDOW_S = 4.0
    NOW_S = 1.0
    PREV_FROM_S, PREV_TO_S = 2.0, 4.0

    def __init__(self):
        self.hist: deque[tuple[float, float]] = deque()
        self.best = -99.0

    def update(self, now: float, snr: float) -> tuple[float, float]:
        h = self.hist
        h.append((now, snr))
        while h and now - h[0][0] > self.WINDOW_S:
            h.popleft()
        cur = float(np.mean([v for t, v in h if now - t <= self.NOW_S]))
        prev = [v for t, v in h if self.PREV_FROM_S < now - t <= self.PREV_TO_S]
        trend = cur - float(np.mean(prev)) if prev else 0.0
        self.best = max(self.best, cur)
        return cur, trend


class LiveMeter:
    def __init__(self, sites):
        self.sites = {s: SiteMeter() for s in sites}

    def update(self, now: float, levels: dict[str, float]) -> list[tuple[str, float, float]]:
        rows = []
        for site, snr in levels.items():
            cur, trend = self.sites[site].update(now, snr)
            rows.append((site, cur, trend))
        return rows

    @property
    def best(self) -> dict[str, float]:
        return {s: m.best for s, m in self.sites.items()}

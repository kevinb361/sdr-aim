"""Gain stages and the presets a sweep tries.

An Airspy R2/Mini gets libairspy's own linearity and sensitivity tables; any other device gets a per-stage grid built
from the gain ranges the device reports.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product

# libairspy's simplified-gain tables (airspy.c), indexed 21 - preset: preset 21 = most gain.
# These tables are third-party data under libairspy's BSD-style license; see THIRD-PARTY-NOTICES.md.
# Check: linearity 17 -> LNA 12, MIX 8, VGA 11.
LIN_VGA = [13, 12, 11, 11, 11, 11, 11, 10, 10, 10, 10, 10, 10, 10, 10, 10, 9, 8, 7, 6, 5, 4]
LIN_MIX = [12, 12, 11, 9, 8, 7, 6, 6, 5, 0, 0, 1, 0, 0, 2, 2, 1, 1, 1, 1, 0, 0]
LIN_LNA = [14, 14, 14, 13, 12, 10, 9, 9, 8, 9, 8, 6, 5, 3, 1, 0, 0, 0, 0, 0, 0, 0]
SEN_VGA = [13, 12, 11, 10, 9, 8, 7, 6, 5, 5, 5, 5, 5, 4, 4, 4, 4, 4, 4, 4, 4, 4]
SEN_MIX = [12, 12, 12, 12, 11, 10, 10, 9, 9, 8, 7, 4, 4, 4, 3, 2, 2, 1, 0, 0, 0, 0]
SEN_LNA = [14, 14, 14, 14, 14, 14, 14, 14, 14, 13, 12, 12, 9, 9, 8, 7, 6, 5, 3, 2, 1, 0]
AIRSPY_ALIASES = {"lna": ("LNA",), "mix": ("MIX", "MIXER"), "vga": ("VGA",)}

Gains = dict[str, float]
Preset = tuple[str, Gains]


class GainError(ValueError):
    """A requested gain does not fit the radio's stages."""


@dataclass(frozen=True)
class Stage:
    name: str
    lo: float
    hi: float
    step: float = 1.0

    def __post_init__(self):
        if not (math.isfinite(self.lo) and math.isfinite(self.hi)) or self.hi < self.lo:
            raise GainError(f"gain stage {self.name}: bad range {self.lo}..{self.hi}")
        if not math.isfinite(self.step) or self.step <= 0:
            object.__setattr__(self, "step", 1.0 if self.hi - self.lo >= 1 else max(self.hi - self.lo, 0.1))

    def snap(self, v: float) -> float:
        """Nearest settable value, clamped into range."""
        v = min(max(v, self.lo), self.hi)
        n = round((v - self.lo) / self.step)
        return round(min(self.lo + n * self.step, self.hi), 6)

    def middle(self) -> float:
        return self.snap((self.lo + self.hi) / 2)

    def values(self) -> list[float]:
        n = int(math.floor((self.hi - self.lo) / self.step + 1e-9)) + 1
        out = [round(self.lo + i * self.step, 6) for i in range(n)]
        if out[-1] < self.hi - 1e-9:
            out.append(round(self.hi, 6))
        return out


def fmt_gain(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def fmt_gains(stages: list[Stage], gains: Gains, sep: str = "  ") -> str:
    return sep.join(f"{s.name} {fmt_gain(gains[s.name])}" for s in stages)


def total_gain(gains: Gains) -> float:
    return float(sum(gains.values()))


# ---------------------------------------------------------------- Airspy

def airspy_stage_map(stages: list[Stage]) -> dict[str, Stage] | None:
    """{'lna'|'mix'|'vga': Stage} when the device has Airspy R2/Mini stages that hold every table value, else None.

    An Airspy HF+ (different stages) is not matched, so it gets a grid instead of the wrong tables."""
    by_upper = {s.name.upper(): s for s in stages}
    out: dict[str, Stage] = {}
    for key, aliases in AIRSPY_ALIASES.items():
        st = next((by_upper[a] for a in aliases if a in by_upper), None)
        if st is None:
            return None
        out[key] = st
    tables = {"lna": LIN_LNA + SEN_LNA, "mix": LIN_MIX + SEN_MIX, "vga": LIN_VGA + SEN_VGA}
    for key, vals in tables.items():
        st = out[key]
        if any(not (st.lo <= v <= st.hi) or st.snap(v) != v for v in vals):
            return None
    return out


def airspy_presets(stages: list[Stage]) -> list[Preset]:
    """libairspy linearity 0..21 then sensitivity 0..21, skipping repeats: 41 distinct settings."""
    smap = airspy_stage_map(stages)
    if smap is None:
        raise GainError("this radio's gain stages are not Airspy LNA/MIX/VGA stages")
    out: list[Preset] = []
    seen = set()
    for name, (lna, mix, vga) in (("linearity", (LIN_LNA, LIN_MIX, LIN_VGA)),
                                  ("sensitivity", (SEN_LNA, SEN_MIX, SEN_VGA))):
        for g in range(22):
            i = 21 - g
            key = (lna[i], mix[i], vga[i])
            if key in seen:                     # some presets share stage values
                continue
            seen.add(key)
            out.append((f"{name} {g}", {smap["lna"].name: float(lna[i]), smap["mix"].name: float(mix[i]),
                                        smap["vga"].name: float(vga[i])}))
    return out


# ---------------------------------------------------------------- generic grid

def _stage_points(stage: Stage, points: int) -> list[float]:
    vals = stage.values()
    if len(vals) <= points:
        return vals
    picks = sorted({stage.snap(stage.lo + (stage.hi - stage.lo) * k / (points - 1)) for k in range(points)})
    return picks


def grid_presets(stages: list[Stage], points: int = 5, max_points: int = 60) -> list[Preset]:
    """Every combination of `points` evenly spaced values per stage, thinned until it fits `max_points`."""
    if not stages:
        raise GainError("this radio reports no adjustable gain stages: nothing to sweep")
    p = points
    while True:
        axes = [_stage_points(s, p) for s in stages]
        count = math.prod(len(a) for a in axes)
        if count <= max_points or p <= 2:
            break
        p -= 1
    out: list[Preset] = []
    for combo in product(*axes):
        g = {s.name: v for s, v in zip(stages, combo, strict=True)}
        out.append(("grid " + " ".join(fmt_gain(v) for v in combo), g))
    if len(out) > max_points:
        # Still too many at two values per stage: keep evenly spaced points of the product (first = all minimum,
        # last = all maximum) instead of its first max_points, which would never move the leading stages.
        idx = sorted({round(i * (len(out) - 1) / (max_points - 1)) for i in range(max_points)})
        out = [out[i] for i in idx]
    return out


def choose_presets(model: str, stages: list[Stage], is_airspy: bool, points: int, max_points: int) -> tuple[str, list[Preset]]:
    """Returns (kind, presets) where kind is 'airspy' or 'grid'."""
    if model == "airspy" or (model == "auto" and is_airspy and airspy_stage_map(stages) is not None):
        return "airspy", airspy_presets(stages)
    return "grid", grid_presets(stages, points, max_points)


def initial_gains(stages: list[Stage], configured: Gains, overrides: Gains) -> Gains:
    """Config values, then --gain overrides; a stage given neither starts mid-range. Unknown or out-of-range values
    are errors, never silently clamped."""
    names = {s.name: s for s in stages}
    lower = {s.name.lower(): s.name for s in stages}
    merged: Gains = {}
    for src, vals in (("config radio.gains.initial", configured), ("--gain", overrides)):
        for k, v in vals.items():
            name = k if k in names else lower.get(k.lower())
            if name is None:
                raise GainError(f"{src}: no gain stage {k!r}; this radio has {', '.join(names) or 'none'}")
            st = names[name]
            if not (st.lo - 1e-9 <= v <= st.hi + 1e-9):
                raise GainError(f"{src}: {name} {fmt_gain(v)} is outside {fmt_gain(st.lo)}..{fmt_gain(st.hi)}")
            merged[name] = st.snap(v)
    return {s.name: merged.get(s.name, s.middle()) for s in stages}

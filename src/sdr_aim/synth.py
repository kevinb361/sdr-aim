"""Synthetic IQ: carriers at known SNR over a noise floor, bursty voice carriers, and a simple gain response.

Used by the tests, the fake airspy_rx, `--demo` and the README screenshots. No hardware involved.

Each block is built in the frequency domain (complex Gaussian bins, carrier bins raised by the carrier's SNR) and
transformed to time samples, so a carrier at S dB reads about S dB over the floor in the analyzer.

Gain response: total gain G (sum of stage values) scales the samples by 10^((G - ref_gain)/20). Receiver noise adds a
penalty of 10*log10(1 + 10^((knee_gain - G)/10)) dB to every carrier, so more gain helps until the samples clip at
full scale, where clip-detection disqualifies the setting.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from .backends.base import Backend, RadioBusy, Stalled
from .gains import Gains, Stage

AIRSPY_STAGES = [Stage("LNA", 0, 14, 1), Stage("MIX", 0, 15, 1), Stage("VGA", 0, 15, 1)]


@dataclass
class Carrier:
    freq_hz: int
    snr_db: float
    on_blocks: int = 0          # bursty: on for on_blocks, then off for off_blocks; 0 = continuous
    off_blocks: int = 0
    width_hz: float = 9_000.0

    def on(self, block: int) -> bool:
        if self.on_blocks <= 0:
            return True
        return (block % (self.on_blocks + self.off_blocks)) < self.on_blocks


@dataclass
class SignalModel:
    center_hz: int
    rate: int
    carriers: list[Carrier] = field(default_factory=list)
    block: int = 4096
    noise_rms: float = 0.01      # per-component noise at ref_gain
    ref_gain: float = 31.0       # LNA 12 + MIX 8 + VGA 11
    knee_gain: float = 30.0
    seed: int = 1

    def __post_init__(self):
        self.rng = np.random.default_rng(self.seed)
        self.freqs = np.fft.fftfreq(self.block, 1 / self.rate)
        self.n = 0

    def penalty_db(self, gain: float) -> float:
        return float(10 * np.log10(1 + 10 ** ((self.knee_gain - gain) / 10)))

    def next_block(self, gain: float) -> np.ndarray:
        b = self.block
        spec = (self.rng.standard_normal(b) + 1j * self.rng.standard_normal(b))
        pen = self.penalty_db(gain)
        for c in self.carriers:
            if not c.on(self.n):
                continue
            sel = np.abs(self.freqs - (c.freq_hz - self.center_hz)) <= c.width_hz / 2
            boost = 10 ** (max(c.snr_db - pen, -60) / 10)
            spec[sel] *= np.sqrt(1 + boost)
        self.n += 1
        x = np.fft.ifft(spec) * np.sqrt(b)                   # noise: unit variance per component
        x *= self.noise_rms * 10 ** ((gain - self.ref_gain) / 20)
        re = np.clip(x.real, -1.0, 1.0)                       # an ADC saturates at full scale
        im = np.clip(x.imag, -1.0, 1.0)
        return (re + 1j * im).astype(np.complex64)

    def samples(self, n: int, gain: float, buf: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        """n samples, carrying any remainder across calls; returns (samples, new remainder)."""
        parts = [] if buf is None or len(buf) == 0 else [buf]
        have = 0 if buf is None else len(buf)
        while have < n:
            blk = self.next_block(gain)
            parts.append(blk)
            have += len(blk)
        allx = np.concatenate(parts)
        return allx[:n], allx[n:]


class SyntheticBackend(Backend):
    """An in-process fake radio with failure injection for tests (busy, stall, read counts)."""

    name = "synthetic"

    def __init__(self, model: SignalModel, stages: list[Stage] | None = None, airspy: bool = True,
                 busy_tries: int = 0, stall_after_reads: int | None = None, gain_fn=None, realtime: bool = False):
        self.model = model
        self.realtime = realtime
        self._stages = list(AIRSPY_STAGES if stages is None else stages)
        self._airspy = airspy
        self.busy_tries = busy_tries
        self.stall_after_reads = stall_after_reads
        self.gain_fn = gain_fn or (lambda g: float(sum(g.values())))
        self.connected = False
        self.running = False
        self.gains: Gains | None = None
        self.reads = 0
        self.starts = 0
        self.closes = 0
        self.gain_history: list[Gains] = []
        self._buf = np.empty(0, dtype=np.complex64)

    def connect(self) -> None:
        if self.busy_tries > 0:
            self.busy_tries -= 1
            raise RadioBusy("synthetic radio is busy")
        self.connected = True

    @property
    def stages(self) -> list[Stage]:
        return list(self._stages)

    @property
    def is_airspy(self) -> bool:
        return self._airspy

    def start(self, gains: Gains) -> None:
        if not self.connected:
            self.connect()
        self.gains = dict(gains)
        self.gain_history.append(dict(gains))
        self.running = True
        self.starts += 1

    def set_gains(self, gains: Gains) -> None:
        self.start(gains)

    def read(self, n: int) -> np.ndarray:
        if not self.running or self.gains is None:
            raise Stalled("the receiver is not running")
        if self.stall_after_reads is not None and self.reads >= self.stall_after_reads:
            raise Stalled("no data from synthetic radio for 3 s")
        self.reads += 1
        x, self._buf = self.model.samples(n, self.gain_fn(self.gains), self._buf)
        if self.realtime:
            time.sleep(n / self.model.rate)
        return x

    def stop(self) -> None:
        self.running = False

    def close(self) -> None:
        self.stop()
        if self.connected:
            self.closes += 1
        self.connected = False


def demo_model(center_hz: int, rate: int, sites, block: int, seed: int = 7) -> SignalModel:
    """A plausible scene for --demo and the screenshots: each site's usual (or first) control channel at a spread of
    strengths, plus a strong bursty voice carrier on a second candidate of the first site that has one."""
    carriers = []
    levels = [24.0, 15.0, 9.0, 6.5, 18.0, 12.0]
    voice_done = False
    for i, s in enumerate(sites):
        cc = s.usual if s.usual is not None else s.candidates[0]
        carriers.append(Carrier(cc, levels[i % len(levels)]))
        others = [f for f in s.candidates if f != cc]
        if others and not voice_done:
            carriers.append(Carrier(others[0], 30.0, on_blocks=40, off_blocks=60))
            voice_done = True
    return SignalModel(center_hz, rate, carriers, block=block, seed=seed)

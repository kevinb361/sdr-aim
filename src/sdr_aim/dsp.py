"""Spectrum and per-channel level: channel power over the band's median noise floor."""
from __future__ import annotations

import numpy as np

from .backends.base import Backend

CLIP_FRACTION_OF_FULL_SCALE = 0.95


class Analyzer:
    def __init__(self, center_hz: int, rate: int, nfft: int, frames: int, channel_width_hz: float):
        self.center_hz = center_hz
        self.rate = rate
        self.nfft = nfft
        self.frames = frames
        self.half_bw = channel_width_hz / 2
        self.win = np.hanning(nfft).astype(np.float32)
        self.freqs = np.fft.fftshift(np.fft.fftfreq(nfft, 1 / rate))
        self._masks: dict[int, np.ndarray] = {}

    @property
    def seconds_per_spectrum(self) -> float:
        return self.frames * self.nfft / self.rate

    def spectrum(self, backend: Backend) -> tuple[np.ndarray, float]:
        """Averaged power spectrum and the fraction of I/Q components at >= 95 % of full scale."""
        acc = np.zeros(self.nfft, dtype=np.float64)
        clip = 0
        for _ in range(self.frames):
            iq = backend.read(self.nfft)
            clip += int(np.count_nonzero(np.abs(iq.real) > CLIP_FRACTION_OF_FULL_SCALE))
            clip += int(np.count_nonzero(np.abs(iq.imag) > CLIP_FRACTION_OF_FULL_SCALE))
            acc += np.abs(np.fft.fftshift(np.fft.fft(iq * self.win))) ** 2
        return acc / self.frames, clip / (self.frames * self.nfft * 2)

    def mask(self, f_hz: int) -> np.ndarray:
        m = self._masks.get(f_hz)
        if m is None:
            m = np.abs(self.freqs - (f_hz - self.center_hz)) <= self.half_bw
            if not m.any():                    # config validation prevents this; never average an empty window
                raise ValueError(f"no FFT bin within the channel at {f_hz} Hz: raise measure.nfft")
            self._masks[f_hz] = m
        return m

    @staticmethod
    def floor(psd: np.ndarray) -> float:
        return max(float(np.median(psd)), 1e-30)

    def band_level(self, psd: np.ndarray, f_hz: int, floor: float) -> float:
        """Channel power over the noise floor, dB (signal+noise over noise)."""
        return float(10 * np.log10(max(float(psd[self.mask(f_hz)].mean()), 1e-30) / floor))

    def levels(self, psd: np.ndarray, cc: dict[str, int]) -> dict[str, float]:
        fl = self.floor(psd)
        return {s: self.band_level(psd, f, fl) for s, f in cc.items()}

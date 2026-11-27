"""Radio backends: airspy_rx (subprocess), soapy (SoapySDR Python bindings) and synthetic (no hardware)."""
from __future__ import annotations

from ..config import Config
from .base import Backend, RadioBusy, RadioError, Stalled

__all__ = ["Backend", "RadioBusy", "RadioError", "Stalled", "build_backend"]


def build_backend(cfg: Config) -> Backend:
    if cfg.backend == "airspy_rx":
        from .airspy_rx import AirspyRxBackend
        return AirspyRxBackend(cfg.airspy_rx, cfg.center_hz, cfg.rate, cfg.measure)
    if cfg.backend == "soapy":
        from .soapy import SoapyBackend
        return SoapyBackend(cfg.soapy, cfg.center_hz, cfg.rate, cfg.measure)
    if cfg.backend == "synthetic":
        from ..synth import SyntheticBackend, demo_model
        return SyntheticBackend(demo_model(cfg.center_hz, cfg.rate, cfg.sites, block=cfg.measure.nfft), realtime=True)
    raise ValueError(f"unknown backend {cfg.backend!r}")

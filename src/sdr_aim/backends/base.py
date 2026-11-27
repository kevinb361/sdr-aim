"""The radio interface every backend implements."""
from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np

from ..gains import Gains, Stage


class RadioError(Exception):
    """The radio cannot be used right now; the message says why in plain words."""


class Stalled(RadioError):
    """The radio stopped delivering samples."""


class RadioBusy(RadioError):
    """The radio could not be opened or started (in use, unplugged, or refused)."""


class Backend(ABC):
    """Lifecycle: connect() -> start(gains) -> read()/set_gains() ... -> stop() -> close().

    close() must be safe to call at any point, more than once, and must release the device."""

    name = "backend"

    @abstractmethod
    def connect(self) -> None:
        """Acquire the device and learn its gain stages."""

    @property
    @abstractmethod
    def stages(self) -> list[Stage]:
        """Adjustable gain stages, valid after connect()."""

    @property
    def is_airspy(self) -> bool:
        """True for an Airspy R2/Mini, whose simplified-gain tables apply."""
        return False

    @abstractmethod
    def start(self, gains: Gains) -> None:
        """Begin streaming at these gains and let them settle."""

    def set_gains(self, gains: Gains) -> None:
        """Apply new gains to a running stream (default: restart it)."""
        self.stop()
        self.start(gains)

    @abstractmethod
    def read(self, n: int) -> np.ndarray:
        """Exactly n complex64 samples scaled so full scale is +/-1.0 per component. Raises Stalled."""

    @abstractmethod
    def stop(self) -> None:
        """Stop streaming; keep the device. Idempotent."""

    @abstractmethod
    def close(self) -> None:
        """Stop streaming and release the device. Idempotent."""

    def describe(self) -> str:
        return self.name

"""Any SoapySDR device through the Python bindings (python3-soapysdr), including driver=remote.

The device is held from connect() to close(); gain changes are applied to the running stream. A SoapyRemote server
serves one client per device, so this cannot run while another client (for example a recorder) is streaming.
"""
from __future__ import annotations

import time
from typing import Any

import numpy as np

from ..config import MeasureConfig, SoapyConfig
from ..gains import Gains, Stage, airspy_stage_map
from .base import Backend, RadioBusy, RadioError, Stalled

TIMEOUT, OVERFLOW = -1, -4           # SOAPY_SDR_TIMEOUT / SOAPY_SDR_OVERFLOW, if the module lacks them
RATE_TOLERANCE = 1e-4                # relative; 1 kS/s at 10 MS/s
CENTER_TOLERANCE_HZ = 100.0


def import_soapy() -> Any:
    try:
        import SoapySDR  # type: ignore[import-not-found]
    except ImportError:
        raise RadioError("the Python SoapySDR bindings are not installed (Debian/Ubuntu: python3-soapysdr)") from None
    return SoapySDR


class SoapyBackend(Backend):
    name = "soapy"

    def __init__(self, sc: SoapyConfig, center_hz: int, rate: int, measure: MeasureConfig, module: Any = None,
                 clock=time.monotonic, sleep=time.sleep):
        self.sc = sc
        self.center_hz = center_hz
        self.rate = rate
        self.m = measure
        self._module = module
        self.clock = clock
        self.sleep = sleep
        self.dev: Any = None
        self.stream: Any = None
        self.active = False
        self._stages: list[Stage] = []
        self.keys = ""
        self.overflows = 0

    # ------------------------------------------------------------ helpers

    @property
    def mod(self) -> Any:
        if self._module is None:
            self._module = import_soapy()
        return self._module

    def _const(self, name: str, default: int) -> int:
        return getattr(self.mod, name, default)

    @property
    def RX(self) -> int:
        return self._const("SOAPY_SDR_RX", 1)

    # ------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        if self.dev is not None:
            return
        mod = self.mod
        last: Exception | None = None
        for attempt in range(self.m.start_tries):
            try:
                self.dev = mod.Device(self.sc.args)
                break
            except Exception as e:      # the bindings raise RuntimeError/ValueError for "no match" and "in use"
                last = e
                if attempt + 1 < self.m.start_tries:
                    self.sleep(self.m.retry_delay_s)
        if self.dev is None:
            raise RadioBusy(f"could not open the SoapySDR device ({self.sc.args or 'first device'}) after "
                            f"{self.m.start_tries} tries: {last}. One client per device: is another program "
                            "(or another SoapyRemote client) using it?")
        try:
            self._configure()
        except Exception as e:
            self.close()
            raise RadioError(f"could not configure the SoapySDR device: {e}") from None

    def _configure(self) -> None:
        d, rx, ch = self.dev, self.RX, self.sc.channel
        d.setSampleRate(rx, ch, float(self.rate))
        d.setFrequency(rx, ch, float(self.center_hz))
        # The analyzer maps channels to FFT bins from the configured rate and center: refuse a device that quietly
        # tuned somewhere else.
        actual_rate, actual_center = float(d.getSampleRate(rx, ch)), float(d.getFrequency(rx, ch))
        if abs(actual_rate - self.rate) > RATE_TOLERANCE * self.rate:
            raise RadioError(f"the device runs at {actual_rate:.0f} S/s, not the configured {self.rate}; set "
                             "radio.rate to a rate it supports")
        if abs(actual_center - self.center_hz) > CENTER_TOLERANCE_HZ:
            raise RadioError(f"the device tuned to {actual_center / 1e6:.6f} MHz, not the configured "
                             f"{self.center_hz / 1e6:.6f} MHz; adjust radio.center_mhz")
        if self.sc.antenna:
            d.setAntenna(rx, ch, self.sc.antenna)
        if self.sc.bandwidth_hz:
            d.setBandwidth(rx, ch, float(self.sc.bandwidth_hz))
        for k, v in self.sc.settings.items():
            d.writeSetting(k, v)
        if d.hasGainMode(rx, ch):
            d.setGainMode(rx, ch, False)     # no AGC: the sweep must control the gain
        stages = []
        for name in d.listGains(rx, ch):
            r = d.getGainRange(rx, ch, name)
            stages.append(Stage(str(name), float(r.minimum()), float(r.maximum()), float(r.step())))
        self._stages = stages
        keys = []
        for getter in ("getDriverKey", "getHardwareKey"):
            try:
                keys.append(str(getattr(d, getter)()))
            except Exception:
                pass
        self.keys = " ".join(keys + [self.sc.args]).lower()

    @property
    def stages(self) -> list[Stage]:
        return list(self._stages)

    @property
    def is_airspy(self) -> bool:
        """An Airspy R2/Mini (direct or behind driver=remote); the HF+ ('airspyhf') is excluded by its stages."""
        return "airspy" in self.keys.replace("airspyhf", "") and airspy_stage_map(self._stages) is not None

    def _apply(self, gains: Gains) -> None:
        for name, v in gains.items():
            self.dev.setGain(self.RX, self.sc.channel, name, float(v))

    def start(self, gains: Gains) -> None:
        if self.dev is None:
            self.connect()
        self._apply(gains)
        if self.stream is None:
            self.stream = self.dev.setupStream(self.RX, self._const("SOAPY_SDR_CF32", "CF32"), [self.sc.channel])
        if not self.active:
            self.dev.activateStream(self.stream)
            self.active = True
        self._settle()

    def set_gains(self, gains: Gains) -> None:
        if not self.active:
            self.start(gains)
            return
        self._apply(gains)
        self._settle()

    def _settle(self) -> None:
        n = int(self.rate * self.m.settle_s)
        if n > 0:
            self.read(n)

    def stop(self) -> None:
        if self.stream is None or self.dev is None:
            self.stream, self.active = None, False
            return
        stream, self.stream = self.stream, None
        try:
            if self.active:
                self.dev.deactivateStream(stream)
        except Exception:
            pass
        finally:
            self.active = False
        try:
            self.dev.closeStream(stream)
        except Exception:
            pass

    def close(self) -> None:
        self.stop()
        dev, self.dev = self.dev, None
        if dev is None:
            return
        # Release exactly once. python3-soapysdr's Device.close() unmakes the device and sets a closed flag that its
        # __del__ checks; a direct Device.unmake(dev) does not set it, so dropping the object would unmake a second
        # time inside __del__ ("unknown device"), where nothing can catch it. Only a binding without close() (older
        # releases) falls back to unmake.
        try:
            close = getattr(dev, "close", None)
            if close is not None:
                close()
            else:
                unmake = getattr(getattr(self.mod, "Device", None), "unmake", None)
                if unmake is not None:
                    unmake(dev)
        except Exception:
            pass

    # ------------------------------------------------------------ data

    def read(self, n: int) -> np.ndarray:
        if not self.active:
            raise Stalled("the receiver is not running")
        out = np.empty(n, dtype=np.complex64)
        try:
            mtu = int(self.dev.getStreamMTU(self.stream)) or 65536
        except Exception:
            mtu = 65536
        chunk = np.empty(min(max(mtu, 1024), n), dtype=np.complex64)
        timeout, overflow = self._const("SOAPY_SDR_TIMEOUT", TIMEOUT), self._const("SOAPY_SDR_OVERFLOW", OVERFLOW)
        pos, last_data = 0, self.clock()
        poll_us = int(min(self.m.read_timeout_s, 0.1) * 1e6)
        while pos < n:
            want = min(len(chunk), n - pos)
            ret = self.dev.readStream(self.stream, [chunk], want, timeoutUs=poll_us).ret
            if ret > 0:
                out[pos:pos + ret] = chunk[:ret]
                pos += ret
                last_data = self.clock()
                continue
            if ret == overflow:
                self.overflows += 1
            elif ret not in (0, timeout):
                why = self.mod.errToStr(ret) if hasattr(self.mod, "errToStr") else str(ret)
                raise Stalled(f"SoapySDR read failed: {why}")
            if self.clock() - last_data > self.m.read_timeout_s:
                raise Stalled(f"no data from the SoapySDR device for {self.m.read_timeout_s:.0f} s")
        return out

    def describe(self) -> str:
        return f"SoapySDR {self.sc.args or '(first device)'}"

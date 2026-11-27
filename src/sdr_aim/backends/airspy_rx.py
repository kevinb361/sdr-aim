"""Airspy R2/Mini through the `airspy_rx` command-line tool (raw int16 IQ on its stdout).

airspy_rx holds the USB device exclusively: stop any other user of the radio (for example a SoapyRemote server
feeding a recorder) first. Changing gain restarts airspy_rx, as aim700 did.
"""
from __future__ import annotations

import os
import select
import subprocess
import time

import numpy as np

from ..config import AirspyRxConfig, MeasureConfig
from ..gains import Gains, Stage
from .base import Backend, RadioBusy, Stalled

STAGES = [Stage("LNA", 0, 14, 1), Stage("MIX", 0, 15, 1), Stage("VGA", 0, 15, 1)]
INT16_FULL_SCALE = 32767.0       # airspy_rx -t 2 scales the 12-bit ADC to full int16


def stop_process(p: subprocess.Popen | None, grace: float = 2.0) -> None:
    """Stop the receiver without deadlocking (close our end of its pipe first); safe to call twice."""
    if p is None:
        return
    try:
        if p.stdout and not p.stdout.closed:
            p.stdout.close()
    except Exception:
        pass
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


class AirspyRxBackend(Backend):
    name = "airspy_rx"

    def __init__(self, rx: AirspyRxConfig, center_hz: int, rate: int, measure: MeasureConfig):
        self.rx = rx
        self.center_hz = center_hz
        self.rate = rate
        self.m = measure
        self.proc: subprocess.Popen | None = None

    # ------------------------------------------------------------ lifecycle

    def connect(self) -> None:
        pass                                  # airspy_rx opens the device itself on start()

    @property
    def stages(self) -> list[Stage]:
        return list(STAGES)

    @property
    def is_airspy(self) -> bool:
        return True

    def command(self, gains: Gains) -> list[str]:
        cmd = list(self.rx.command)
        if self.rx.serial:
            cmd += ["-s", self.rx.serial]
        cmd += ["-r", "/dev/stdout", "-f", str(self.center_hz / 1e6), "-a", str(self.rate), "-t", "2",
                "-l", str(int(gains["LNA"])), "-m", str(int(gains["MIX"])), "-v", str(int(gains["VGA"]))]
        return cmd

    def start(self, gains: Gains) -> None:
        """Start airspy_rx and let it settle; retry while the device is still being released."""
        self.stop()
        cmd = self.command(gains)
        settle = max(1, int(self.rate * self.m.settle_s)) * 4
        last: Exception | None = None
        for _ in range(self.m.start_tries):
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            except OSError as e:
                raise RadioBusy(f"cannot run {cmd[0]}: {e.strerror or e}") from None
            self.proc = p
            try:
                self._read_bytes(settle)      # let the tuner and gains settle before measuring
                return
            except Stalled as e:
                last = e
                self.stop()
                time.sleep(self.m.retry_delay_s)
            except BaseException:
                self.stop()
                raise
        raise RadioBusy(f"could not start the radio after {self.m.start_tries} tries: {last}")

    def stop(self) -> None:
        # Forget the process only after it is gone, so an interrupted stop is finished by the next stop()/close().
        stop_process(self.proc)
        self.proc = None

    def close(self) -> None:
        self.stop()

    # ------------------------------------------------------------ data

    def _read_bytes(self, n: int) -> bytes:
        p = self.proc
        if p is None or p.stdout is None:
            raise Stalled("the receiver is not running")
        buf = bytearray()
        fd = p.stdout.fileno()
        timeout = self.m.read_timeout_s
        while len(buf) < n:
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                raise Stalled(f"no data from airspy_rx for {timeout:.0f} s")
            chunk = os.read(fd, min(n - len(buf), 1 << 20))
            if not chunk:
                raise Stalled("airspy_rx exited (radio busy, unplugged, or another program such as a SoapyRemote "
                              "server still holds it?)")
            buf += chunk
        return bytes(buf)

    def read(self, n: int) -> np.ndarray:
        raw = np.frombuffer(self._read_bytes(n * 4), dtype=np.int16).astype(np.float32) / INT16_FULL_SCALE
        return (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)

    def describe(self) -> str:
        return f"airspy_rx {self.rx.serial or '(first Airspy)'}"

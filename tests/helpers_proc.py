"""Process helpers for the fake-receiver tests. Only processes these tests started are ever looked at."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE_RX = ROOT / "tests" / "fakes" / "fake_airspy_rx.py"
SRC = ROOT / "src"


def fake_env(piddir: Path, mode: str = "normal", tones: str = "", stall_bytes: int = 0) -> dict[str, str]:
    env = {"FAKE_RX_PIDDIR": str(piddir), "FAKE_RX_MODE": mode, "FAKE_RX_TONES": tones,
           "FAKE_RX_STALL_BYTES": str(stall_bytes)}
    old = os.environ.get("PYTHONPATH")
    env["PYTHONPATH"] = str(SRC) + (os.pathsep + old if old else "")
    return env


def fake_command() -> list[str]:
    return [sys.executable, str(FAKE_RX)]


def started_pids(piddir: Path) -> list[int]:
    return sorted(int(p.name) for p in piddir.iterdir() if p.name.isdigit())


def is_our_fake_alive(pid: int) -> bool:
    """True only if `pid` is still a fake_airspy_rx process (guards against pid reuse); zombies count as gone."""
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    state = stat.rsplit(")", 1)[1].split()[0]
    return b"fake_airspy_rx" in cmd and state != "Z"


def wait_all_gone(piddir: Path, timeout: float = 5.0) -> list[int]:
    deadline = time.monotonic() + timeout
    while True:
        alive = [p for p in started_pids(piddir) if is_our_fake_alive(p)]
        if not alive or time.monotonic() > deadline:
            return alive
        time.sleep(0.05)

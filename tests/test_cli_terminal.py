"""The real program under a pseudo-terminal with a fake airspy_rx: every exit path restores the terminal and leaves
no receiver process behind. Signals go only to the child this test started."""
from __future__ import annotations

import fcntl
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest
import yaml

from sdr_aim.app import main

from helpers_proc import SRC, fake_command, fake_env, started_pids, wait_all_gone

TONES = "99.8:20,100.2:14,100.35:10"


def write_config(tmp_path: Path, **measure) -> Path:
    m = {"nfft": 2048, "frames": 2, "read_timeout_s": 1, "settle_s": 0.002, "start_tries": 2, "retry_delay_s": 0}
    m.update(measure)
    cfg = {
        "title": "PTY test",
        "radio": {"backend": "airspy_rx", "center_mhz": 100.0, "rate": 1_000_000,
                  "airspy_rx": {"command": fake_command(), "serial": "0xFAKE"},
                  "gains": {"initial": {"LNA": 12, "MIX": 8, "VGA": 11}}},
        "measure": m,
        "verify": {"seconds": 0.2},
        "sweep": {"frames": 1, "log": None},
        "systems": [{"name": "T", "sites": [
            {"name": "Alpha", "control_channels_mhz": [99.8, 99.9], "usual_cc_mhz": 99.8},
            {"name": "Bravo", "control_channels_mhz": [100.2], "usual_cc_mhz": 100.2},
            {"name": "Charlie", "control_channels_mhz": [100.35], "usual_cc_mhz": 100.35}]}],
    }
    p = tmp_path / "cfg.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return p


class Session:
    def __init__(self, tmp_path: Path, cfg: Path, extra: tuple[str, ...] = (), **fake):
        self.piddir = tmp_path / "pids"
        self.piddir.mkdir()
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "TERM": "xterm",
               "LANG": "C.UTF-8", **fake_env(self.piddir, **fake)}
        self.master, self.slave = pty.openpty()
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.stop = False

        def child_setup():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)           # the pty is the controlling terminal: Ctrl-C works

        self.p = subprocess.Popen([sys.executable, "-m", "sdr_aim", "--config", str(cfg), *extra], stdin=self.slave,
                                  stdout=self.slave, stderr=self.slave, env=env, cwd=str(tmp_path),
                                  preexec_fn=child_setup, close_fds=True)
        self.t = threading.Thread(target=self._pump, daemon=True)
        self.t.start()

    def _pump(self):
        while not self.stop:
            try:
                r, _, _ = select.select([self.master], [], [], 0.05)
                if r:
                    data = os.read(self.master, 65536)
                    if not data:
                        return
                    with self.lock:
                        self.buf += data
            except OSError:
                return

    def text(self) -> str:
        with self.lock:
            return self.buf.decode("utf-8", "replace")

    def wait_for(self, s: str, timeout: float = 30) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if s in self.text():
                return True
            if self.p.poll() is not None:
                time.sleep(0.2)
                return s in self.text()
            time.sleep(0.05)
        return False

    def send(self, b: bytes):
        os.write(self.master, b)

    def finish(self, timeout: float = 20) -> int:
        try:
            return self.p.wait(timeout=timeout)
        finally:
            time.sleep(0.2)
            self.stop = True
            self.t.join(2)

    def tty_restored(self) -> bool:
        lflag = termios.tcgetattr(self.slave)[3]
        return bool(lflag & termios.ICANON) and bool(lflag & termios.ECHO)

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()
        for fd in (self.master, self.slave):
            try:
                os.close(fd)
            except OSError:
                pass


@pytest.fixture
def session(tmp_path):
    made = []

    def start(cfg=None, extra=(), **fake):
        s = Session(tmp_path, cfg or write_config(tmp_path), extra, **fake)
        made.append(s)
        return s

    yield start
    for s in made:
        s.close()


def live(s) -> None:
    assert s.wait_for("Weakest:"), s.text()[-2000:]


def test_q_quits_cleanly(session):
    s = session(tones=TONES)
    live(s)
    assert s.text().count("(carrier-checked)") >= 3
    s.send(b"q")
    assert s.finish() == 0
    assert s.wait_for("last gains: LNA 12 MIX 8 VGA 11")
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_ctrl_c_quits_cleanly(session):
    s = session(tones=TONES)
    live(s)
    s.send(b"\x03")                                        # SIGINT to the foreground group (app + receiver)
    assert s.finish() == 0
    assert "stopped: interrupted" in s.text()
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_signal_exits_1(session, sig):
    s = session(tones=TONES)
    live(s)
    s.p.send_signal(sig)
    assert s.finish() == 1
    assert f"stopped: terminated by {sig.name}" in s.text()
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_sigterm_during_sweep(session):
    s = session(tones=TONES)
    live(s)
    s.send(b"a")
    assert s.wait_for("Gain sweep  3/41"), s.text()[-1000:]
    s.p.send_signal(signal.SIGTERM)
    assert s.finish() == 1
    assert "stopped: terminated by SIGTERM" in s.text()
    assert len(started_pids(s.piddir)) >= 3
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_terminal_hangup_like_ssh_drop(session):
    s = session(tones=TONES)
    live(s)
    s.stop = True
    s.t.join(2)
    os.close(s.master)                                     # the pty goes away: the kernel sends SIGHUP
    s.master = -1
    assert s.p.wait(timeout=20) == 1
    assert wait_all_gone(s.piddir) == []


def test_ctrl_c_during_startup(session):
    s = session(tones=TONES)
    assert s.wait_for("Checking which control channel")
    s.send(b"\x03")
    assert s.finish() == 0
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_stalled_receiver_exits_1(session):
    s = session(tones=TONES, stall_bytes=3_000_000)
    assert s.finish(timeout=30) == 1
    assert "stopped: no data from airspy_rx for 1 s" in s.text()
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_busy_radio_exits_1(session):
    s = session(mode="busy")
    assert s.finish() == 1
    assert "stopped: could not start the radio after 2 tries" in s.text()
    assert len(started_pids(s.piddir)) == 2
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_receiver_ignoring_sigterm_is_still_released(session):
    s = session(tones=TONES, mode="ignore_term")
    live(s)
    s.send(b"q")
    assert s.finish() == 0
    assert s.tty_restored() and wait_all_gone(s.piddir) == []


def test_demo_mode_runs_without_a_receiver(session):
    s = session(extra=("--demo",))
    live(s)
    assert "(demo: synthetic radio)" in s.text()
    s.send(b"q")
    assert s.finish() == 0
    assert s.tty_restored() and started_pids(s.piddir) == []


def test_usage_errors_exit_2(tmp_path):
    cfg = write_config(tmp_path)
    assert main(["--config", str(cfg), "--check-config"]) == 0
    assert main(["--config", str(tmp_path / "missing.yaml")]) == 2
    assert main(["--config", str(cfg), "--cc", "Nowhere=100"]) == 2


def test_non_terminal_stdin_refused(tmp_path):
    cfg = write_config(tmp_path)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "PYTHONPATH": str(SRC)}
    r = subprocess.run([sys.executable, "-m", "sdr_aim", "--config", str(cfg)], stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode == 2 and "needs an interactive terminal" in r.stderr


def test_gain_out_of_range_under_terminal(session, tmp_path):
    cfg = write_config(tmp_path)
    data = yaml.safe_load(cfg.read_text())
    data["radio"]["gains"]["initial"]["LNA"] = 15             # airspy_rx LNA is 0..14
    cfg.write_text(yaml.safe_dump(data))
    s = session(cfg=cfg, tones=TONES)
    assert s.finish() == 2
    assert "LNA 15 is outside 0..14" in s.text()
    assert s.tty_restored() and started_pids(s.piddir) == []  # refused before the radio was started

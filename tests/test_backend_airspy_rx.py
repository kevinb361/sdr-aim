"""airspy_rx backend against a fake airspy_rx process (tests/fakes): start, read, busy, stall, stubborn child."""
import time

import numpy as np
import pytest

from sdr_aim.backends import RadioBusy, Stalled
from sdr_aim.backends.airspy_rx import AirspyRxBackend
from sdr_aim.config import AirspyRxConfig, MeasureConfig

from helpers_proc import fake_command, fake_env, started_pids, wait_all_gone

GAINS = {"LNA": 12, "MIX": 8, "VGA": 11}
M = MeasureConfig(nfft=4096, frames=2, read_timeout_s=0.5, settle_s=0.001, start_tries=2, retry_delay_s=0)


@pytest.fixture
def piddir(tmp_path, monkeypatch):
    d = tmp_path / "pids"
    d.mkdir()
    return d


def backend(serial="0x0123456789ABCDEF", m=M):
    return AirspyRxBackend(AirspyRxConfig(command=tuple(fake_command()), serial=serial), 100_000_000, 1_000_000, m)


def use(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_command_line_matches_aim700_shape():
    b = AirspyRxBackend(AirspyRxConfig(serial="0x0123456789ABCDEF"), 771_500_000, 10_000_000, M)
    assert b.command(GAINS) == ["airspy_rx", "-s", "0x0123456789ABCDEF", "-r", "/dev/stdout", "-f", "771.5", "-a",
                                "10000000", "-t", "2", "-l", "12", "-m", "8", "-v", "11"]
    b2 = AirspyRxBackend(AirspyRxConfig(), 769_268_750, 10_000_000, M)
    assert b2.command(GAINS)[:5] == ["airspy_rx", "-r", "/dev/stdout", "-f", "769.26875"]


def test_start_read_stop(piddir, monkeypatch):
    use(monkeypatch, fake_env(piddir, tones="100.1:20"))
    b = backend()
    b.connect()
    assert [s.name for s in b.stages] == ["LNA", "MIX", "VGA"] and b.is_airspy
    b.start(GAINS)
    x = b.read(4096)
    assert x.dtype == np.complex64 and x.shape == (4096,)
    assert np.max(np.abs(x.real)) <= 1.0 and np.std(x.real) > 0
    b.set_gains({"LNA": 14, "MIX": 8, "VGA": 11})               # restart with new gains
    pids = started_pids(piddir)
    assert len(pids) == 2
    assert "-l 14" in (piddir / str(pids[-1])).read_text()
    b.close()
    b.close()                                                   # idempotent
    assert wait_all_gone(piddir) == []


def test_busy_radio_gives_up_cleanly(piddir, monkeypatch):
    use(monkeypatch, fake_env(piddir, mode="busy"))
    b = backend()
    with pytest.raises(RadioBusy, match="could not start the radio after 2 tries: airspy_rx exited"):
        b.start(GAINS)
    assert len(started_pids(piddir)) == 2
    assert b.proc is None and wait_all_gone(piddir) == []


def test_stalled_receiver(piddir, monkeypatch):
    use(monkeypatch, fake_env(piddir, stall_bytes=200_000))
    b = backend()
    b.start(GAINS)
    t0 = time.monotonic()
    with pytest.raises(Stalled, match="no data from airspy_rx"):
        for _ in range(100):
            b.read(4096)
    assert time.monotonic() - t0 < 5
    b.close()
    assert wait_all_gone(piddir) == []


def test_receiver_ignoring_sigterm_is_killed(piddir, monkeypatch):
    use(monkeypatch, fake_env(piddir, mode="ignore_term"))
    b = backend()
    b.start(GAINS)
    b.read(1024)
    t0 = time.monotonic()
    b.close()
    assert 1.5 < time.monotonic() - t0 < 6                     # waited the grace period, then SIGKILL
    assert wait_all_gone(piddir) == []


def test_missing_program():
    b = AirspyRxBackend(AirspyRxConfig(command=("/nonexistent/airspy_rx",)), 100_000_000, 1_000_000, M)
    with pytest.raises(RadioBusy, match="cannot run /nonexistent/airspy_rx"):
        b.start(GAINS)

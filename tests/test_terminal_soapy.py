"""Review 01 B1 end to end: a termination raised inside SoapySDR calls reaches run_terminal, which returns 1, releases
the device and restores the terminal. In-process pty; no signal is actually sent and no device exists."""
import io
import os
import pty
import termios

import pytest

from sdr_aim.app import Terminated, run_terminal
from sdr_aim.backends.soapy import SoapyBackend
from sdr_aim.config import parse_config
from test_backend_soapy import make_module


@pytest.fixture
def tty_pair():
    master, slave = pty.openpty()
    yield master, slave
    os.close(master)
    os.close(slave)


def soapy_cfg(raw):
    raw["radio"]["backend"] = "soapy"
    raw["radio"]["soapy"] = {"args": "driver=airspy"}
    return parse_config(raw)


def restored(fd):
    lflag = termios.tcgetattr(fd)[3]
    return bool(lflag & termios.ICANON) and bool(lflag & termios.ECHO)


@pytest.mark.parametrize("where", ["open", "read"])
def test_termination_inside_soapy_exits_1_and_releases(raw, tty_pair, where):
    cfg = soapy_cfg(raw)
    kw = {"open_exc": Terminated("SIGTERM")} if where == "open" else {"mtu_exc": Terminated("SIGTERM")}
    mod = make_module(**kw)
    b = SoapyBackend(cfg.soapy, cfg.center_hz, cfg.rate, cfg.measure, module=mod)
    out = io.StringIO()
    rc = run_terminal(cfg, b, {}, {}, tty_pair[1], out)
    assert rc == 1 and "stopped: terminated by SIGTERM" in out.getvalue()
    assert mod.opens[0] == 1                                   # never retried into normal operation
    assert b.dev is None and len(mod.unmade) == (0 if where == "open" else 1)
    assert restored(tty_pair[1])

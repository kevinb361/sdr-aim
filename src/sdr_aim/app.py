"""Command line, live loop and the exit path.

Every way out (q, Ctrl-C, SIGTERM, SIGHUP, a stalled or busy radio, a lost terminal) restores the terminal and
releases the radio. Exit status: 0 for q and Ctrl-C, 1 for a signal or radio/terminal failure, 2 for a usage or
configuration error.
"""
from __future__ import annotations

import argparse
import dataclasses
import os
import select
import signal
import sys
import termios
import time
import tty
from collections.abc import Callable

from . import __version__
from .backends import Backend, RadioError, build_backend
from .ccpick import split, verify_cc
from .config import Config, ConfigError, fmt_mhz, load_config, parse_gain_overrides, parse_pins, remote_args
from .dsp import Analyzer
from .gains import GainError, Gains, Preset, Stage, choose_presets, fmt_gain, fmt_gains, initial_gains
from .meter import LiveMeter
from .sweep import save_sweep, show_sweep, sweep
from .ui import render, status_screen

RESERVED_KEYS = set("acqru")
DEFAULT_CONFIG = "~/.config/sdr-aim/config.yaml"


class Terminated(BaseException):
    """Raised by the SIGTERM/SIGHUP handler. A BaseException (like KeyboardInterrupt) so that no `except Exception`
    in a backend can swallow it and carry on holding the radio."""


# ---------------------------------------------------------------- keys

class TtyKeys:
    """Single keystrokes from a terminal in cbreak mode."""

    def __init__(self, fd: int):
        self.fd = fd

    def _read(self) -> str:
        b = os.read(self.fd, 1)
        if not b:
            raise EOFError("the terminal closed")
        return b.decode("latin-1")

    def poll(self) -> str | None:
        if select.select([self.fd], [], [], 0)[0]:
            return self._read()
        return None

    def flush(self) -> None:
        try:
            termios.tcflush(self.fd, termios.TCIFLUSH)
        except termios.error:
            pass

    def wait(self) -> str:
        while True:
            if select.select([self.fd], [], [], None)[0]:
                return self._read()


def assign_keys(stages: list[Stage]) -> dict[str, str]:
    """{stage name: lowercase key}; lowercase steps down, uppercase steps up. LNA/MIX/VGA -> l/m/v."""
    used = set(RESERVED_KEYS)
    out = {}
    for st in stages:
        for ch in st.name.lower():
            if ch.isascii() and ch.isalpha() and ch not in used:
                out[st.name] = ch
                used.add(ch)
                break
    return out


# ---------------------------------------------------------------- live loop

def run_live(cfg: Config, backend: Backend, analyzer: Analyzer, stages: list[Stage], presets: list[Preset],
             gains: Gains, pins: dict[str, int], keys, out: Callable[[str], None], clock=time.time,
             stamp: Callable[[], str] | None = None) -> None:
    """The live view. `gains` is updated in place so the caller always knows the gains in use."""
    stage_keys = assign_keys(stages)
    keymap: dict[str, tuple[Stage, int]] = {}
    for st in stages:
        k = stage_keys.get(st.name)
        if k:
            keymap[k], keymap[k.upper()] = (st, -1), (st, 1)
    sites = cfg.sites
    note = ""
    backend.start(gains)
    out(status_screen(f"Checking which control channel each site is using (~{cfg.verify.seconds:g} s) ..."))
    ver = verify_cc(backend, analyzer, sites, pins, cfg.verify)
    while True:
        cc, unverified, labels = split(ver)
        meter = LiveMeter(cc)
        action = None
        while action is None:
            psd, clip = analyzer.spectrum(backend)
            rows = meter.update(clock(), analyzer.levels(psd, cc)) if cc else []
            out(render(cfg.title, rows, meter.best, stages, gains, clip, cfg.measure.clip_limit, cc, unverified,
                       stage_keys, note, labels, clock=stamp() if stamp else None))
            action = keys.poll()
        note = ""
        if action == "q":
            return
        if action == "r":
            continue                                   # fresh meter: best-seen starts again
        if action == "c":
            out(status_screen(f"Re-checking control channels (~{cfg.verify.seconds:g} s) ..."))
            ver = verify_cc(backend, analyzer, sites, pins, cfg.verify)
            continue
        if action in keymap:
            st, d = keymap[action]
            gains[st.name] = st.snap(gains[st.name] + d * st.step)
            backend.set_gains(gains)
            continue
        if action == "a":
            ver = verify_cc(backend, analyzer, sites, pins, cfg.verify)   # fresh check right before scoring
            cc, unverified, _ = split(ver)
            if not cc:
                note = "No site has a verified control channel: nothing to sweep."
                continue
            ranked = sweep(backend, analyzer, presets, cc, cfg.sweep, cfg.measure.clip_limit,
                           progress=lambda s: out(status_screen(f"Gain sweep  {s}   (Ctrl-C to abort)")))
            backend.stop()                             # radio idle while the results are read
            try:
                save_sweep(cfg.sweep.log, ranked, cc, stages)
            except OSError as e:
                note = f"Could not write the sweep log: {e.strerror or e}. "
            screen, best = show_sweep(ranked, gains, stages, unverified, cfg.sweep, cfg.measure.clip_limit,
                                      clock=stamp() if stamp else None)
            out(screen)
            if hasattr(keys, "flush"):
                keys.flush()                           # keys typed during the sweep do not answer this screen
            if keys.wait() == "u" and best:
                gains.update(best)
                note += f"Using the sweep's best: {fmt_gains(stages, gains)}"
            backend.start(gains)


# ---------------------------------------------------------------- terminal session

def _silence(*streams) -> None:
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        for s in streams:
            try:
                os.dup2(devnull, s.fileno())
            except (OSError, ValueError, AttributeError):
                pass
    finally:
        os.close(devnull)


def run_terminal(cfg: Config, backend: Backend, pins: dict[str, int], overrides: Gains, fd: int,
                 out_stream=None) -> int:
    out_stream = out_stream or sys.stdout

    def out(s: str) -> None:
        out_stream.write(s)
        out_stream.flush()

    def on_signal(signum, frame):
        raise Terminated(signal.Signals(signum).name)

    watched = (signal.SIGTERM, signal.SIGHUP)
    old_handlers = {sig: signal.signal(sig, on_signal) for sig in watched}
    old_int = signal.getsignal(signal.SIGINT)
    gains: Gains = {}
    err: str | None = None
    code: int | None = None
    try:
        old_tty = termios.tcgetattr(fd)
    except termios.error:
        for sig, h in old_handlers.items():
            signal.signal(sig, h)
        print("sdr-aim: needs an interactive terminal", file=sys.stderr)
        return 2
    try:
        tty.setcbreak(fd)
        backend.connect()
        stages = backend.stages
        gains.update(initial_gains(stages, cfg.gains.initial, overrides))
        _, presets = choose_presets(cfg.gains.model, stages, backend.is_airspy, cfg.gains.grid_points,
                                    cfg.gains.max_points)
        analyzer = Analyzer(cfg.center_hz, cfg.rate, cfg.measure.nfft, cfg.measure.frames, cfg.measure.channel_width_hz)
        run_live(cfg, backend, analyzer, stages, presets, gains, pins, TtyKeys(fd), out)
    except KeyboardInterrupt:
        err = "interrupted"
    except Terminated as e:
        err = f"terminated by {e}"
    except RadioError as e:
        err = str(e)
    except GainError as e:
        err, code = str(e), 2
    except EOFError as e:
        err = str(e) or "the terminal closed"
    except OSError as e:
        err = f"terminal or I/O error: {e.strerror or e}"
    finally:
        # A second signal must not cut the clean-up short.
        for sig in (*watched, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        try:
            backend.close()
        except Exception as e:                          # report, never skip the terminal restore
            err = (err + "; " if err else "") + f"closing the radio failed: {e}"
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_tty)
        except termios.error:
            pass                                        # the terminal is already gone (ssh dropped)
        for sig, h in old_handlers.items():
            signal.signal(sig, h)
        signal.signal(signal.SIGINT, old_int)
        try:
            out_stream.write("\x1b[0m\n")
            if err:
                out_stream.write(f"stopped: {err}\n")
            if gains:
                out_stream.write("last gains: " + " ".join(f"{k} {fmt_gain(v)}" for k, v in gains.items()) + "\n")
            out_stream.flush()
        except OSError:
            # The terminal is gone. Point stdout/stderr at /dev/null so the interpreter's own flush at exit cannot
            # fail and replace our exit status with 120.
            _silence(out_stream, sys.stderr)
    if code is not None:
        return code
    return 0 if err in (None, "interrupted") else 1


# ---------------------------------------------------------------- command line

def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="sdr-aim",
        description="Live per-site control-channel meter, gain sweep and carrier check for an SDR. "
                    "Keys: a gain sweep, c re-check channels, lowercase/uppercase stage key = gain -/+, "
                    "r reset best, q quit.")
    ap.add_argument("-c", "--config", default=os.environ.get("SDR_AIM_CONFIG", DEFAULT_CONFIG),
                    help=f"YAML config (default: $SDR_AIM_CONFIG or {DEFAULT_CONFIG})")
    ap.add_argument("-s", "--system", action="append", help="only this system's sites (repeatable)")
    ap.add_argument("-g", "--gain", action="append", metavar="STAGE=VALUE",
                    help="starting gain for one stage, e.g. LNA=12 (repeatable)")
    ap.add_argument("--cc", action="append", metavar="SITE=MHz",
                    help="check only this control channel for SITE (still carrier-checked; repeatable)")
    ap.add_argument("--remote", metavar="HOST[:PORT]",
                    help="use a SoapyRemote server instead of the configured radio. One client per device: "
                         "only while nothing else (such as a recorder) is streaming from it")
    ap.add_argument("--demo", action="store_true", help="synthetic radio, no hardware: try the screens")
    ap.add_argument("--check-config", action="store_true", help="validate the config, print a summary, exit")
    ap.add_argument("--version", action="version", version=f"sdr-aim {__version__}")
    return ap


def summary(cfg: Config) -> str:
    lines = [f"{cfg.title}: backend {cfg.backend}, center {cfg.center_hz / 1e6:g} MHz, rate {cfg.rate} S/s"]
    if cfg.backend == "soapy":
        lines.append(f"  soapy args: {cfg.soapy.args or '(first device)'}")
    for s in cfg.sites:
        usual = f", usual {fmt_mhz(s.usual)}" if s.usual is not None else ""
        lines.append(f"  {s.label} [{s.system}]: {len(s.candidates)} control channel(s){usual}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        cfg = load_config(a.config, a.system)
        if a.remote:
            cfg = dataclasses.replace(cfg, backend="soapy", soapy=dataclasses.replace(
                cfg.soapy, args=remote_args(a.remote, cfg.soapy.remote_driver)))
        if a.demo:
            cfg = dataclasses.replace(cfg, backend="synthetic", title=cfg.title + " (demo: synthetic radio)")
        pins = parse_pins(a.cc, cfg)
        overrides = parse_gain_overrides(a.gain)
    except ConfigError as e:
        print(f"sdr-aim: {e}", file=sys.stderr)
        return 2
    if a.check_config:
        print(summary(cfg))
        return 0
    if not os.isatty(sys.stdin.fileno()):
        print("sdr-aim: needs an interactive terminal", file=sys.stderr)
        return 2
    return run_terminal(cfg, build_backend(cfg), pins, overrides, sys.stdin.fileno())

"""Load and validate the YAML configuration.

Frequencies are written in MHz in the file and held as integer Hz in memory, so the usual control channel, a pinned
channel and a candidate can be compared exactly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

EDGE_MARGIN_HZ = 50_000          # keep channels this far inside the capture edge (anti-alias roll-off)
MIN_BINS_PER_CHANNEL = 4         # every channel window must hold at least this many FFT bins
BACKENDS = ("airspy_rx", "soapy", "synthetic")
GAIN_MODELS = ("auto", "airspy", "grid")
DEFAULT_REMOTE_PORT = 55132


class ConfigError(ValueError):
    """The configuration (or a command-line override) is unusable; the message says why."""


@dataclass(frozen=True)
class Site:
    label: str                   # unique display name ("Site", or "System/Site" when the name repeats)
    system: str
    name: str
    candidates: tuple[int, ...]  # known control-channel frequencies, Hz
    usual: int | None            # the usual control channel, Hz (one of candidates)


@dataclass(frozen=True)
class AirspyRxConfig:
    command: tuple[str, ...] = ("airspy_rx",)
    serial: str | None = None


@dataclass(frozen=True)
class SoapyConfig:
    args: str = ""
    channel: int = 0
    antenna: str | None = None
    bandwidth_hz: float | None = None
    settings: dict[str, str] = field(default_factory=dict)
    remote_driver: str = "airspy"


@dataclass(frozen=True)
class GainConfig:
    model: str = "auto"
    initial: dict[str, float] = field(default_factory=dict)
    grid_points: int = 5
    max_points: int = 60


@dataclass(frozen=True)
class MeasureConfig:
    nfft: int = 65536
    frames: int = 8
    channel_width_hz: float = 12_000.0
    read_timeout_s: float = 3.0
    clip_limit: float = 0.001
    settle_s: float = 0.2
    start_tries: int = 6
    retry_delay_s: float = 0.5


@dataclass(frozen=True)
class VerifyConfig:
    seconds: float = 6.0
    on_db: float = 3.0
    on_fraction: float = 0.95
    clear_db: float = 3.0


@dataclass(frozen=True)
class SweepConfig:
    frames: int = 3
    recheck_top: int = 3
    recheck_rounds: int = 2
    tie_db: float = 1.0
    log: str | None = "~/sdr-aim-sweep.txt"


@dataclass(frozen=True)
class Config:
    title: str
    backend: str
    center_hz: int
    rate: int
    sites: tuple[Site, ...]
    airspy_rx: AirspyRxConfig = AirspyRxConfig()
    soapy: SoapyConfig = SoapyConfig()
    gains: GainConfig = GainConfig()
    measure: MeasureConfig = MeasureConfig()
    verify: VerifyConfig = VerifyConfig()
    sweep: SweepConfig = SweepConfig()

    def in_window(self, f_hz: int) -> bool:
        return abs(f_hz - self.center_hz) <= self.rate / 2 - EDGE_MARGIN_HZ

    def site(self, label: str) -> Site:
        for s in self.sites:
            if s.label == label:
                return s
        raise KeyError(label)


# ---------------------------------------------------------------- helpers

def _mapping(value: Any, ctx: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{ctx}: expected a mapping, got {type(value).__name__}")
    return value


def _only(d: dict, allowed: set[str], ctx: str) -> None:
    extra = sorted(set(d) - allowed)
    if extra:
        raise ConfigError(f"{ctx}: unknown key(s) {', '.join(map(str, extra))}; allowed: {', '.join(sorted(allowed))}")


def _num(value: Any, ctx: str, lo: float | None = None, hi: float | None = None, integer: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{ctx}: expected a number, got {value!r}")
    if not math.isfinite(value):
        raise ConfigError(f"{ctx}: must be finite, got {value!r}")
    if integer and int(value) != value:
        raise ConfigError(f"{ctx}: must be a whole number, got {value!r}")
    if lo is not None and value < lo:
        raise ConfigError(f"{ctx}: must be >= {lo}, got {value!r}")
    if hi is not None and value > hi:
        raise ConfigError(f"{ctx}: must be <= {hi}, got {value!r}")
    return int(value) if integer else float(value)


def _str(value: Any, ctx: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{ctx}: expected a non-empty string, got {value!r}")
    return value


def mhz_to_hz(value: Any, ctx: str) -> int:
    return int(round(_num(value, ctx, lo=0.001) * 1e6))


def fmt_mhz(f_hz: float) -> str:
    return f"{f_hz / 1e6:.5f}"


# ---------------------------------------------------------------- sections

def _airspy_rx(d: dict) -> AirspyRxConfig:
    _only(d, {"command", "serial"}, "radio.airspy_rx")
    cmd = d.get("command", "airspy_rx")
    if isinstance(cmd, str):
        cmd = [cmd]
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and c for c in cmd):
        raise ConfigError("radio.airspy_rx.command: expected a program name or a list of strings")
    serial = d.get("serial")
    if serial is not None:
        serial = _str(str(serial), "radio.airspy_rx.serial")
    return AirspyRxConfig(command=tuple(cmd), serial=serial)


def _soapy(d: dict) -> SoapyConfig:
    _only(d, {"args", "channel", "antenna", "bandwidth_mhz", "settings", "remote_driver"}, "radio.soapy")
    args = d.get("args", "")
    if not isinstance(args, str):
        raise ConfigError("radio.soapy.args: expected a string such as 'driver=airspy,serial=...'")
    bw = d.get("bandwidth_mhz")
    settings = _mapping(d.get("settings"), "radio.soapy.settings")
    return SoapyConfig(
        args=args,
        channel=int(_num(d.get("channel", 0), "radio.soapy.channel", lo=0, integer=True)),
        antenna=_str(d["antenna"], "radio.soapy.antenna") if d.get("antenna") is not None else None,
        bandwidth_hz=None if bw is None else _num(bw, "radio.soapy.bandwidth_mhz", lo=0.001) * 1e6,
        settings={str(k): str(v) for k, v in settings.items()},
        remote_driver=_str(d.get("remote_driver", "airspy"), "radio.soapy.remote_driver"),
    )


def _gains(d: dict) -> GainConfig:
    _only(d, {"model", "initial", "grid_points", "max_points"}, "radio.gains")
    model = d.get("model", "auto")
    if model not in GAIN_MODELS:
        raise ConfigError(f"radio.gains.model: expected one of {', '.join(GAIN_MODELS)}, got {model!r}")
    initial = {str(k): _num(v, f"radio.gains.initial.{k}") for k, v in _mapping(d.get("initial"), "radio.gains.initial").items()}
    return GainConfig(
        model=model,
        initial=initial,
        grid_points=int(_num(d.get("grid_points", 5), "radio.gains.grid_points", lo=2, hi=64, integer=True)),
        max_points=int(_num(d.get("max_points", 60), "radio.gains.max_points", lo=2, hi=1000, integer=True)),
    )


def _measure(d: dict) -> MeasureConfig:
    _only(d, {"nfft", "frames", "channel_width_khz", "read_timeout_s", "clip_limit", "settle_s", "start_tries",
              "retry_delay_s"}, "measure")
    nfft = int(_num(d.get("nfft", 65536), "measure.nfft", lo=256, hi=1 << 22, integer=True))
    if nfft & (nfft - 1):
        raise ConfigError(f"measure.nfft: must be a power of two, got {nfft}")
    return MeasureConfig(
        nfft=nfft,
        frames=int(_num(d.get("frames", 8), "measure.frames", lo=1, hi=1024, integer=True)),
        channel_width_hz=_num(d.get("channel_width_khz", 12.0), "measure.channel_width_khz", lo=0.1, hi=10_000) * 1e3,
        read_timeout_s=_num(d.get("read_timeout_s", 3.0), "measure.read_timeout_s", lo=0.05, hi=600),
        clip_limit=_num(d.get("clip_limit", 0.001), "measure.clip_limit", lo=0, hi=1),
        settle_s=_num(d.get("settle_s", 0.2), "measure.settle_s", lo=0, hi=60),
        start_tries=int(_num(d.get("start_tries", 6), "measure.start_tries", lo=1, hi=100, integer=True)),
        retry_delay_s=_num(d.get("retry_delay_s", 0.5), "measure.retry_delay_s", lo=0, hi=60),
    )


def _verify(d: dict) -> VerifyConfig:
    _only(d, {"seconds", "on_db", "on_fraction", "clear_db"}, "verify")
    return VerifyConfig(
        seconds=_num(d.get("seconds", 6.0), "verify.seconds", lo=0, hi=600),
        on_db=_num(d.get("on_db", 3.0), "verify.on_db"),
        on_fraction=_num(d.get("on_fraction", 0.95), "verify.on_fraction", lo=0, hi=1),
        clear_db=_num(d.get("clear_db", 3.0), "verify.clear_db", lo=0),
    )


def _sweep(d: dict) -> SweepConfig:
    _only(d, {"frames", "recheck_top", "recheck_rounds", "tie_db", "log"}, "sweep")
    log = d.get("log", "~/sdr-aim-sweep.txt")
    if log is not None and (not isinstance(log, str) or not log):
        raise ConfigError("sweep.log: expected a file path, or null to keep no log")
    return SweepConfig(
        frames=int(_num(d.get("frames", 3), "sweep.frames", lo=1, hi=1000, integer=True)),
        recheck_top=int(_num(d.get("recheck_top", 3), "sweep.recheck_top", lo=0, hi=100, integer=True)),
        recheck_rounds=int(_num(d.get("recheck_rounds", 2), "sweep.recheck_rounds", lo=0, hi=100, integer=True)),
        tie_db=_num(d.get("tie_db", 1.0), "sweep.tie_db", lo=0),
        log=log,
    )


def _sites(systems: Any, wanted: list[str] | None) -> tuple[Site, ...]:
    if not isinstance(systems, list) or not systems:
        raise ConfigError("systems: expected a non-empty list of systems")
    raw: list[tuple[str, str, tuple[int, ...], int | None]] = []
    names = []
    for i, sysd in enumerate(systems):
        ctx = f"systems[{i}]"
        sysd = _mapping(sysd, ctx)
        _only(sysd, {"name", "sites"}, ctx)
        sname = _str(sysd.get("name"), f"{ctx}.name")
        if sname in names:
            raise ConfigError(f"{ctx}.name: system {sname!r} is listed twice")
        names.append(sname)
        if wanted and sname not in wanted:
            continue
        sites = sysd.get("sites")
        if not isinstance(sites, list) or not sites:
            raise ConfigError(f"{ctx}.sites: expected a non-empty list of sites")
        seen_here = set()
        for j, sd in enumerate(sites):
            sctx = f"{ctx}.sites[{j}]"
            sd = _mapping(sd, sctx)
            _only(sd, {"name", "control_channels_mhz", "usual_cc_mhz"}, sctx)
            name = _str(sd.get("name"), f"{sctx}.name")
            if name in seen_here:
                raise ConfigError(f"{sctx}.name: site {name!r} is listed twice in system {sname!r}")
            seen_here.add(name)
            ccs = sd.get("control_channels_mhz")
            if not isinstance(ccs, list) or not ccs:
                raise ConfigError(f"{sctx}.control_channels_mhz: expected a non-empty list of MHz values")
            cands = []
            for k, v in enumerate(ccs):
                f = mhz_to_hz(v, f"{sctx}.control_channels_mhz[{k}]")
                if f in cands:
                    raise ConfigError(f"{sctx}: control channel {fmt_mhz(f)} MHz is listed twice")
                cands.append(f)
            usual = None
            if sd.get("usual_cc_mhz") is not None:
                usual = mhz_to_hz(sd["usual_cc_mhz"], f"{sctx}.usual_cc_mhz")
                if usual not in cands:
                    raise ConfigError(f"{sctx}.usual_cc_mhz: {fmt_mhz(usual)} MHz is not in control_channels_mhz")
            raw.append((sname, name, tuple(cands), usual))
    if wanted:
        missing = [w for w in wanted if w not in names]
        if missing:
            raise ConfigError(f"--system: unknown system(s) {', '.join(missing)}; known: {', '.join(names)}")
    if not raw:
        raise ConfigError("no sites selected")
    counts: dict[str, int] = {}
    for _, name, _, _ in raw:
        counts[name] = counts.get(name, 0) + 1
    sites = tuple(Site(label=name if counts[name] == 1 else f"{sname}/{name}", system=sname, name=name,
                       candidates=c, usual=u) for sname, name, c, u in raw)
    # Labels key every per-site map; a collision would silently drop a site from the check and the sweep.
    seen: dict[str, Site] = {}
    for s in sites:
        if s.label in seen:
            o = seen[s.label]
            raise ConfigError(f"sites {o.name!r} (system {o.system!r}) and {s.name!r} (system {s.system!r}) would "
                              f"both be shown as {s.label!r}; rename one")
        seen[s.label] = s
    return sites


def parse_config(data: Any, systems: list[str] | None = None) -> Config:
    data = _mapping(data, "config")
    _only(data, {"title", "radio", "measure", "verify", "sweep", "systems"}, "config")
    radio = _mapping(data.get("radio"), "radio")
    _only(radio, {"backend", "center_mhz", "rate", "airspy_rx", "soapy", "gains"}, "radio")
    backend = radio.get("backend", "airspy_rx")
    if backend not in BACKENDS:
        raise ConfigError(f"radio.backend: expected one of {', '.join(BACKENDS)}, got {backend!r}")
    if "center_mhz" not in radio:
        raise ConfigError("radio.center_mhz: required")
    if "rate" not in radio:
        raise ConfigError("radio.rate: required (samples per second)")
    cfg = Config(
        title=_str(data.get("title", "Antenna aiming"), "title"),
        backend=backend,
        center_hz=mhz_to_hz(radio["center_mhz"], "radio.center_mhz"),
        rate=int(_num(radio["rate"], "radio.rate", lo=200_000, hi=200_000_000, integer=True)),
        sites=_sites(data.get("systems"), systems),
        airspy_rx=_airspy_rx(_mapping(radio.get("airspy_rx"), "radio.airspy_rx")),
        soapy=_soapy(_mapping(radio.get("soapy"), "radio.soapy")),
        gains=_gains(_mapping(radio.get("gains"), "radio.gains")),
        measure=_measure(_mapping(data.get("measure"), "measure")),
        verify=_verify(_mapping(data.get("verify"), "verify")),
        sweep=_sweep(_mapping(data.get("sweep"), "sweep")),
    )
    if cfg.measure.channel_width_hz / 2 >= cfg.rate / 2 - EDGE_MARGIN_HZ:
        raise ConfigError("measure.channel_width_khz: wider than the capture window")
    bin_hz = cfg.rate / cfg.measure.nfft
    if cfg.measure.channel_width_hz < MIN_BINS_PER_CHANNEL * bin_hz:
        need = 1 << math.ceil(math.log2(MIN_BINS_PER_CHANNEL * cfg.rate / cfg.measure.channel_width_hz))
        raise ConfigError(f"measure.nfft: {cfg.measure.nfft} gives {bin_hz:.0f} Hz bins, too coarse for a "
                          f"{cfg.measure.channel_width_hz / 1e3:g} kHz channel (need at least {MIN_BINS_PER_CHANNEL} "
                          f"bins per channel); use nfft {need} or more")
    outside = [f"{s.label} {fmt_mhz(f)}" for s in cfg.sites for f in s.candidates if not cfg.in_window(f)]
    if outside:
        lo = (cfg.center_hz - cfg.rate / 2 + EDGE_MARGIN_HZ) / 1e6
        hi = (cfg.center_hz + cfg.rate / 2 - EDGE_MARGIN_HZ) / 1e6
        raise ConfigError(f"control channel(s) outside the capture window {lo:.5f}-{hi:.5f} MHz: {', '.join(outside)}; "
                          "change radio.center_mhz/rate or select fewer systems with --system")
    return cfg


def load_config(path: str | Path, systems: list[str] | None = None) -> Config:
    p = Path(path).expanduser()
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read config {p}: {e.strerror or e}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"{p}: not valid YAML: {e}") from None
    return parse_config(data, systems)


def parse_pins(items: list[str] | None, cfg: Config) -> dict[str, int]:
    """--cc SITE=MHz -> {site label: Hz}. The pinned channel is still carrier-checked."""
    pins: dict[str, int] = {}
    labels = [s.label for s in cfg.sites]
    for it in items or []:
        if "=" not in it:
            raise ConfigError(f"--cc {it!r}: expected SITE=MHz")
        site, mhz = it.split("=", 1)
        if site not in labels:
            raise ConfigError(f"--cc: unknown site {site!r}; known: {', '.join(labels)}")
        try:
            value = float(mhz)
        except ValueError:
            raise ConfigError(f"--cc {site}: {mhz!r} is not a number") from None
        if not math.isfinite(value) or value <= 0:
            raise ConfigError(f"--cc {site}: {mhz!r} is not a usable frequency")
        f = int(round(value * 1e6))
        if not cfg.in_window(f):
            raise ConfigError(f"--cc {site}: {mhz} MHz is outside the {cfg.center_hz / 1e6} MHz +/- "
                              f"{(cfg.rate / 2 - EDGE_MARGIN_HZ) / 1e6:.2f} MHz window")
        pins[site] = f
    return pins


def parse_gain_overrides(items: list[str] | None) -> dict[str, float]:
    """--gain NAME=VALUE -> {name: value}; checked against the radio's stages once it is open."""
    out: dict[str, float] = {}
    for it in items or []:
        if "=" not in it:
            raise ConfigError(f"--gain {it!r}: expected STAGE=VALUE, for example LNA=12")
        name, v = it.split("=", 1)
        try:
            value = float(v)
        except ValueError:
            raise ConfigError(f"--gain {name}: {v!r} is not a number") from None
        if not math.isfinite(value):
            raise ConfigError(f"--gain {name}: {v!r} is not a usable value")
        out[name] = value
    return out


def remote_args(host: str, driver: str) -> str:
    """SoapyRemote device args for --remote HOST[:PORT]."""
    if not host or any(c in host for c in ",= "):
        raise ConfigError(f"--remote: {host!r} is not a host name or address")
    if host.count(":") == 1:
        h, port = host.split(":")
        if not port.isdigit():
            raise ConfigError(f"--remote: bad port in {host!r}")
    else:
        h, port = host, str(DEFAULT_REMOTE_PORT)
    if not h:
        raise ConfigError(f"--remote: {host!r} has no host")
    return f"driver=remote,remote=tcp://{h}:{port},remote:driver={driver}"

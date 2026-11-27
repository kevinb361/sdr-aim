"""SoapySDR backend against an injected fake SoapySDR module (the real bindings are never imported here)."""
import gc
import sys
import types

import numpy as np
import pytest

from sdr_aim.app import Terminated
from sdr_aim.backends import RadioBusy, RadioError, Stalled, build_backend
from sdr_aim.backends.soapy import SoapyBackend
from sdr_aim.config import MeasureConfig, SoapyConfig, parse_config

M = MeasureConfig(nfft=1024, frames=1, read_timeout_s=0.5, settle_s=0, start_tries=3, retry_delay_s=0)


class Range:
    def __init__(self, lo, hi, step):
        self.v = (lo, hi, step)

    def minimum(self):
        return self.v[0]

    def maximum(self):
        return self.v[1]

    def step(self):
        return self.v[2]


class SR:
    def __init__(self, ret):
        self.ret = ret


def make_module(driver="airspy", hardware="AIRSPY", gains=None, fail_opens=0, script=None, open_exc=None,
                mtu_exc=None, rate_factor=1.0, center_offset=0.0, has_close=True):
    """A minimal stand-in for the SoapySDR module. `script`: list of readStream results (int ret or 'data').
    open_exc / mtu_exc: an exception instance raised once from Device() / getStreamMTU (signal injection).
    rate_factor / center_offset: what the 'device' actually tunes to, relative to the request.

    Device models the real python3-soapysdr 0.8 lifecycle: unmake() of a device that is not live raises RuntimeError;
    close() unmakes once and sets a closed flag (a direct unmake() does not set it); __del__ calls close(), and an
    exception raised there cannot be caught by the caller (the real interpreter prints it and goes on), so it is
    recorded in mod.del_errors. `live` lists the devices still held (the single-open hardware); `unmade` records
    every successful release. has_close=False models an older binding without Device.close()."""
    mod = types.SimpleNamespace(SOAPY_SDR_RX=1, SOAPY_SDR_CF32="CF32", SOAPY_SDR_TIMEOUT=-1, SOAPY_SDR_OVERFLOW=-4,
                                errToStr=lambda r: f"error {r}", log=[], unmade=[], live=[], del_errors=[], opens=[0])
    gains = gains if gains is not None else {"LNA": (0, 15, 1), "MIX": (0, 15, 1), "VGA": (0, 15, 1)}

    pending = {"open": open_exc, "mtu": mtu_exc}

    class Device:
        _made = False
        _closed = False

        def __init__(self, args):
            mod.opens[0] += 1
            if pending["open"] is not None:
                exc, pending["open"] = pending["open"], None
                raise exc
            if mod.opens[0] <= fail_opens:
                raise RuntimeError("Device::make() no match / device busy")
            self.args = args
            self.script = list(script or [])
            self.calls = mod.log
            self.rate = self.freq = 0.0
            self._made = True
            mod.live.append(self)

        def __del__(self):
            if not self._made:
                return
            try:
                self.close()
            except Exception as e:             # real Python: printed as "Exception ignored in __del__", not raised
                mod.del_errors.append(e)

        if has_close:
            def close(self):
                if not self._closed:
                    Device.unmake(self)
                self._closed = True

        def setSampleRate(self, d, ch, rate):
            self.calls.append(("setSampleRate", (d, ch, rate)))
            self.rate = rate * rate_factor

        def setFrequency(self, d, ch, f):
            self.calls.append(("setFrequency", (d, ch, f)))
            self.freq = f + center_offset

        def getSampleRate(self, d, ch):
            return self.rate

        def getFrequency(self, d, ch):
            return self.freq

        @staticmethod
        def unmake(dev):
            if dev not in mod.live:
                raise RuntimeError("SoapySDR::Device::unmake() unknown device")
            mod.live.remove(dev)
            mod.unmade.append(dev)

        def __getattr__(self, name):           # record simple setters
            if name.startswith("_") or (name == "close" and not has_close):
                raise AttributeError(name)

            def rec(*a):
                self.calls.append((name, a))
            return rec

        def getDriverKey(self):
            return driver

        def getHardwareKey(self):
            return hardware

        def hasGainMode(self, d, ch):
            return True

        def listGains(self, d, ch):
            return list(gains)

        def getGainRange(self, d, ch, name):
            return Range(*gains[name])

        def setupStream(self, d, fmt, chans):
            self.calls.append(("setupStream", (fmt, tuple(chans))))
            return "stream"

        def getStreamMTU(self, st):
            if pending["mtu"] is not None:
                exc, pending["mtu"] = pending["mtu"], None
                raise exc
            return 512

        def readStream(self, st, buffs, n, timeoutUs=100000):
            item = self.script.pop(0) if self.script else "data"
            if item == "data":
                buffs[0][:n] = (0.1 + 0.05j)
                return SR(n)
            return SR(item)

    mod.Device = Device
    return mod


def backend(mod, args="driver=airspy"):
    return SoapyBackend(SoapyConfig(args=args, antenna="RX", settings={"biastee": "false"}), 771_500_000,
                        10_000_000, M, module=mod)


def names(mod):
    return [c[0] for c in mod.log]


def test_connect_configures_and_reports_stages():
    mod = make_module()
    b = backend(mod)
    b.connect()
    assert [(s.name, s.lo, s.hi, s.step) for s in b.stages] == [("LNA", 0, 15, 1), ("MIX", 0, 15, 1), ("VGA", 0, 15, 1)]
    assert b.is_airspy
    log = dict((c[0], c[1]) for c in mod.log)
    assert log["setSampleRate"] == (1, 0, 10_000_000.0) and log["setFrequency"] == (1, 0, 771_500_000.0)
    assert log["setAntenna"] == (1, 0, "RX") and log["writeSetting"] == ("biastee", "false")
    assert log["setGainMode"] == (1, 0, False)                     # AGC off


def test_start_read_set_gains_close():
    mod = make_module()
    b = backend(mod)
    b.start({"LNA": 12, "MIX": 8, "VGA": 11})
    assert ("setGain", (1, 0, "LNA", 12.0)) in mod.log and "activateStream" in names(mod)
    x = b.read(2000)                                               # several MTU-sized chunks
    assert x.shape == (2000,) and x.dtype == np.complex64 and np.allclose(x, 0.1 + 0.05j)
    b.set_gains({"LNA": 5, "MIX": 8, "VGA": 11})
    assert ("setGain", (1, 0, "LNA", 5.0)) in mod.log
    assert names(mod).count("activateStream") == 1                 # gains change on the running stream
    b.close()
    b.close()
    assert "deactivateStream" in names(mod) and "closeStream" in names(mod) and len(mod.unmade) == 1


def test_close_releases_the_device_exactly_once_and_the_destructor_adds_nothing():
    """Hardware 2026-11-27: an explicit Device.unmake() bypasses the binding's closed flag, so dropping the object
    unmade it a second time inside __del__ ('unknown device'), where nothing can catch it."""
    mod = make_module()
    b = backend(mod)
    b.start({"LNA": 12, "MIX": 8, "VGA": 11})
    assert len(mod.live) == 1
    b.close()
    assert mod.live == [] and len(mod.unmade) == 1                 # released by close(), before the object is dropped
    mod.unmade.clear()
    gc.collect()
    assert mod.del_errors == [] and mod.unmade == []               # the destructor found nothing left to release
    b.close()
    assert mod.del_errors == [] and mod.live == []


def test_close_after_a_failed_configure_releases_once():
    mod = make_module(rate_factor=2.0)                             # _configure refuses: connect() closes the device
    b = backend(mod)
    with pytest.raises(RadioError, match="not the configured") as excinfo:
        b.connect()
    assert mod.live == [] and b.dev is None
    del excinfo                                                    # the traceback frames still reference the device
    gc.collect()
    assert mod.del_errors == []


def test_close_on_a_binding_without_device_close_falls_back_to_unmake():
    mod = make_module(has_close=False)
    b = backend(mod)
    b.start({"LNA": 12, "MIX": 8, "VGA": 11})
    b.close()
    assert mod.live == [] and len(mod.unmade) == 1                 # an older binding: only unmake exists
    with pytest.raises(Stalled):
        b.read(10)


def test_timeouts_and_overflows_are_tolerated_until_the_limit():
    mod = make_module(script=["data", -1, -4, -1, "data"])
    b = backend(mod)
    b.start({"LNA": 1, "MIX": 1, "VGA": 1})
    x = b.read(4096)                                               # chunks of 1024: data, -1, -4, -1, data, ...
    assert b.overflows == 1 and x.shape == (4096,)


def test_stall_raises():
    clock = [0.0]

    def tick():
        clock[0] += 0.2
        return clock[0]

    mod = make_module(script=["data"] * 10 + [-1] * 100)
    b = SoapyBackend(SoapyConfig(args="driver=rtlsdr"), 100_000_000, 1_000_000, M, module=mod, clock=tick)
    b.start({"LNA": 1, "MIX": 1, "VGA": 1})
    with pytest.raises(Stalled, match="no data from the SoapySDR device"):
        b.read(100_000)
    b.close()
    assert len(mod.unmade) == 1


def test_read_error_raises():
    mod = make_module(script=["data"] * 10 + [-7])
    b = backend(mod)
    b.start({"LNA": 1, "MIX": 1, "VGA": 1})
    with pytest.raises(Stalled, match="SoapySDR read failed: error -7"):
        b.read(100_000)


def test_busy_device_retries_then_reports_one_client_rule():
    mod = make_module(fail_opens=99)
    b = backend(mod, args="driver=remote,remote=tcp://h:55132,remote:driver=airspy")
    with pytest.raises(RadioBusy, match="after 3 tries.*One client per device"):
        b.connect()
    assert mod.opens[0] == 3
    b.close()                                                      # nothing to release; still safe


def test_busy_then_free():
    mod = make_module(fail_opens=2)
    b = backend(mod)
    b.connect()
    assert mod.opens[0] == 3 and b.dev is not None
    b.close()


def test_airspy_detection():
    hf = make_module(driver="airspyhf", hardware="AIRSPYHF", gains={"LNA": (0, 6, 6), "RF": (-48, 0, 6)})
    b = backend(hf, args="driver=airspyhf")
    b.connect()
    assert not b.is_airspy                                         # HF+ must not get the R2/Mini tables
    rtl = make_module(driver="rtlsdr", hardware="R820T", gains={"TUNER": (0, 49.6, 0)})
    b = backend(rtl, args="driver=rtlsdr")
    b.connect()
    assert not b.is_airspy and b.stages[0].step > 0
    remote = make_module(driver="remote", hardware="remote")
    b = backend(remote, args="driver=remote,remote=tcp://h:55132,remote:driver=airspy")
    b.connect()
    assert b.is_airspy                                             # an Airspy behind SoapyRemote


def test_configure_failure_releases_device():
    mod = make_module()

    def boom(*a):
        raise RuntimeError("bad rate")

    b = backend(mod)
    orig = mod.Device

    class Bad(orig):
        def setSampleRate(self, *a):
            boom()

    mod.Device = Bad
    with pytest.raises(RadioError, match="could not configure"):
        b.connect()
    assert b.dev is None and len(mod.unmade) == 1


def test_termination_during_open_is_not_retried():
    # Review 01 B1: a SIGTERM/SIGHUP arriving inside Device() must not be taken for a busy device and retried.
    mod = make_module(open_exc=Terminated("SIGTERM"))
    b = backend(mod)
    with pytest.raises(Terminated):
        b.connect()
    assert mod.opens[0] == 1 and b.dev is None


def test_termination_during_read_propagates():
    mod = make_module(mtu_exc=Terminated("SIGHUP"))
    b = backend(mod)
    b.start({"LNA": 1, "MIX": 1, "VGA": 1})
    with pytest.raises(Terminated):
        b.read(1024)
    b.close()
    assert len(mod.unmade) == 1


@pytest.mark.parametrize("kw,msg", [({"rate_factor": 0.8}, "runs at 8000000 S/s"),
                                    ({"center_offset": 25_000.0}, "tuned to 771.525000 MHz")])
def test_device_tuning_elsewhere_is_refused(kw, msg):
    # Review 01 N1: the analyzer assumes the configured rate and center; a coerced device must not be measured.
    mod = make_module(**kw)
    b = backend(mod)
    with pytest.raises(RadioError, match=msg):
        b.connect()
    assert b.dev is None and len(mod.unmade) == 1


def test_small_rate_rounding_is_accepted():
    b = backend(make_module(rate_factor=1.00001, center_offset=10.0))
    b.connect()
    b.close()


def test_missing_bindings_message(monkeypatch):
    monkeypatch.setitem(sys.modules, "SoapySDR", None)            # import fails
    b = SoapyBackend(SoapyConfig(), 100_000_000, 1_000_000, M)
    with pytest.raises(RadioError, match="python3-soapysdr"):
        b.connect()


def test_factory_builds_soapy(raw):
    raw["radio"]["backend"] = "soapy"
    raw["radio"]["soapy"] = {"args": "driver=airspy"}
    assert isinstance(build_backend(parse_config(raw)), SoapyBackend)

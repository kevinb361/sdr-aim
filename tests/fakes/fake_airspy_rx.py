"""Stands in for airspy_rx in tests: same arguments, synthetic int16 IQ on stdout. No hardware.

Environment:
  FAKE_RX_MODE         normal | busy (exit at once, no data) | ignore_term (ignore SIGTERM and a closed pipe)
  FAKE_RX_TONES        "MHz:dB,MHz:dB" continuous carriers
  FAKE_RX_STALL_BYTES  after this many bytes, stay alive but send nothing (a stalled receiver)
  FAKE_RX_PIDDIR       write <pid> there with our argv, so the test can check we were stopped
"""
import argparse
import os
import signal
import sys
import time

import numpy as np

from sdr_aim.synth import Carrier, SignalModel


def main() -> None:
    ap = argparse.ArgumentParser()
    for opt in ("-s", "-r", "-f", "-a", "-t", "-l", "-m", "-v"):
        ap.add_argument(opt)
    a = ap.parse_args()
    piddir = os.environ.get("FAKE_RX_PIDDIR")
    if piddir:
        with open(os.path.join(piddir, str(os.getpid())), "w") as fh:
            fh.write(" ".join(sys.argv[1:]) + "\n")
    mode = os.environ.get("FAKE_RX_MODE", "normal")
    if mode == "busy":
        os._exit(1)
    if mode == "ignore_term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    center = int(round(float(a.f) * 1e6))
    rate = int(a.a)
    carriers = []
    for item in filter(None, os.environ.get("FAKE_RX_TONES", "").split(",")):
        f, db = item.split(":")
        carriers.append(Carrier(int(round(float(f) * 1e6)), float(db)))
    model = SignalModel(center, rate, carriers, block=4096, knee_gain=0)
    gain = float(a.l) + float(a.m) + float(a.v)
    stall = int(os.environ.get("FAKE_RX_STALL_BYTES", "0"))
    out = sys.stdout.buffer
    sent = 0
    try:
        while True:
            x = model.next_block(gain)
            iq = np.empty(2 * len(x), dtype=np.int16)
            iq[0::2] = np.round(x.real * 32767)
            iq[1::2] = np.round(x.imag * 32767)
            out.write(iq.tobytes())
            out.flush()
            sent += iq.nbytes
            if stall and sent >= stall:
                while True:
                    time.sleep(1)
    except (BrokenPipeError, ValueError, OSError):
        if mode == "ignore_term":          # a wedged receiver: ignores both the closed pipe and SIGTERM
            while True:
                time.sleep(1)
        os._exit(0)


if __name__ == "__main__":
    main()

# sdr-aim

A terminal tool for aiming an antenna and setting SDR gain for trunked-radio control channels. For every site you
list, it shows a live meter of the site's control-channel level over the noise floor, runs a gain sweep scored on the
weakest site, and checks that it is measuring the right channel by carrier continuity.

It grew out of `aim700`, a one-off for four LCRA 700 MHz sites on an Airspy. The radio, sites and gains now come from
a YAML file. It has two real backends: `airspy_rx` (the Airspy command-line tools) and `soapy` (SoapySDR, so other
devices should work). **Hardware-tested only on an Airspy R2**, and SoapyRemote only over loopback on one host (see
[Tested on hardware](#tested-on-hardware)). Other SoapySDR devices are untested: expect to adjust the gain and
bandwidth settings, and please report what you find.

Linux/POSIX only. It needs a real terminal (raw mode, ANSI colour); there is no Windows support.

> **It takes the radio.** While sdr-aim runs, nothing else can use the device: a recorder, decoder or SoapyRemote
> server using the same SDR stops getting samples (or sdr-aim fails to open the radio). Stop the other user first,
> and restart it when you are done. sdr-aim releases the device when it exits, but it does not restart anything for
> you.
>
> **It measures power, not content.** The meter shows signal level over the noise floor on the channel you give it.
> It does not decode anything, so a strong reading is not proof you are on the right channel or that a decoder will
> lock. Use it to aim and set gain, then confirm with your decoder.

## Screens

Live view (`docs/screenshots/live.txt`, generated from synthetic data by `tools/make_screenshots.py`):

```
700 MHz antenna aiming  14:05:12

  Cibolo           █████████████████████·········   21 dB  Excellent • steady   best 22 dB   CC 770.06875 MHz (carrier-checked)
  New Braunfels    ███████████···················   11 dB  OK        • steady   best 12 dB   CC 769.66875 MHz (carrier-checked)
  Seguin           █████·························    5 dB  Poor      ▼ worse    best 9 dB   CC 769.26875 MHz (carrier-checked)
  Smithson Valley  █████·························    5 dB  Weak      • steady   best 6 dB   CC 774.08125 MHz (carrier-checked)

  Weakest: Seguin 5 dB (Poor)   - turn slowly, pause a few seconds, keep it rising without dropping the others.

  Gain: LNA 12  MIX 8  VGA 11     no near-full-scale samples seen

  Power reading only: a decoder's control-channel SNR is the final word.

  keys: a gain sweep   c re-check channels   l/L LNA -/+   m/M MIX -/+   v/V VGA -/+   r reset best   q quit
```

Gain sweep results (`docs/screenshots/sweep.txt`):

```
Gain sweep results  14:05:12  (scored on the weakest site; top 3 measured 3x)

     preset             LNA   MIX   VGA       Cibolo  New Braunf      Seguin  Smithson V    weakest
BEST sensitivity 18      14    12    10      22.6 dB     13.2 dB      7.4 dB      6.3 dB     6.3 dB (x3)
     linearity 21        14    12    13      21.6 dB     13.7 dB      6.2 dB      6.7 dB     6.2 dB
     sensitivity 17      14    11     9      22.0 dB     12.5 dB      6.9 dB      6.2 dB     6.2 dB (x3)
     ...
now  linearity 17        12     8    11      20.9 dB     11.7 dB      6.5 dB      5.2 dB     5.2 dB
     ...

  Best: sensitivity 18 = LNA 14, MIX 12, VGA 10   (weakest site 6.3 dB)
  Tie: 6 settings are within 1 dB of the best on the weakest site. Least gain among them (more headroom): sensitivity 15.

  keys: u use best and go back to the live view   any other key: back to the live view
```

When any site is UNVERIFIED, the sweep names no winner and `u` does nothing (`docs/screenshots/sweep-unverified.txt`).

## Install

Needs Python 3.10 or newer. Package names below are Debian/Ubuntu; other distributions have equivalents.

1. Install what the backend you want needs from the distribution (not from pip):
   - `airspy_rx` backend: the Airspy tools (`airspy`).
   - `soapy` backend: the SoapySDR Python bindings and a device module (`python3-soapysdr`, `soapysdr-tools`,
     and the module for your radio, for example `soapysdr-module-airspy`). Add `soapysdr-module-remote` for
     `--remote`.
2. Clone, make a virtual environment, install:

   ```sh
   git clone https://github.com/kevinb361/sdr-aim.git && cd sdr-aim
   python3 -m venv --system-site-packages .venv
   . .venv/bin/activate
   python3 -m pip install .              # numpy and PyYAML
   ```

   `--system-site-packages` is what lets the venv see the distribution's `python3-soapysdr`: the SoapySDR bindings are
   not on PyPI, and a distro-managed Python refuses a system-wide `pip install`. Without that flag the `soapy` backend
   cannot import `SoapySDR`. The `airspy_rx` and `synthetic` backends do not need it.
3. Copy the example and edit it for your radio and sites (see [Configuration](#configuration)):

   ```sh
   mkdir -p ~/.config/sdr-aim && cp examples/lcra-700.yaml ~/.config/sdr-aim/config.yaml
   sdr-aim --check-config                # validate and summarise, then exit
   sdr-aim --demo                        # synthetic radio, no hardware: try the screens first
   ```

## Use

```sh
sdr-aim --config examples/lcra-700.yaml            # or put it at ~/.config/sdr-aim/config.yaml
sdr-aim -c my.yaml --system "LCRA 700" -g LNA=10   # one system's sites, a starting gain
sdr-aim -c my.yaml --cc "Seguin=771.34375"         # measure Seguin on this channel only (still carrier-checked)
sdr-aim -c my.yaml --demo                          # synthetic radio, no hardware: try the screens
sdr-aim -c my.yaml --check-config                  # validate and summarise, then exit
```

| Key | Action |
|---|---|
| `a` | gain sweep: re-check the channels, measure every preset, re-check the top 3 twice, show the ranking |
| `u` | (on the results) use the best setting and return to the live view |
| `c` | re-check which control channel each site is on |
| stage key, lower/upper case | that gain stage down/up one step (`l/L`, `m/M`, `v/V` on an Airspy) |
| `r` | reset best-seen |
| `q` | quit |

Each gain stage gets the first letter of its name that is free (`a c q r u` are taken), so a HackRF's `AMP` stage
becomes `m/M`.

**Exit status:** 0 after `q` or Ctrl-C; 1 after SIGTERM, SIGHUP (including a dropped ssh session), a stalled or busy
radio, or a lost terminal; 2 for a usage or configuration error. Every one of these restores the terminal and releases
the radio. The last gains in use are printed on exit.

## Configuration

See `examples/lcra-700.yaml`. Frequencies are in MHz.

- `radio.backend`:
  - `airspy_rx` runs the `airspy_rx` program (`radio.airspy_rx.command`, `serial`) and reads int16 IQ from it.
    Changing gain restarts it.
  - `soapy` opens any SoapySDR device (`radio.soapy.args`, `channel`, `antenna`, `bandwidth_mhz`, `settings`).
    It turns AGC off and changes gains on the running stream. It reads the rate and center back from the device and
    refuses to run if the device settled more than 0.01 % or 100 Hz away from the configured values.
  - `synthetic` is a fake radio, for demos.
- `radio.gains.model`:
  - `auto` (default) uses libairspy's linearity and sensitivity presets (41 distinct settings) when the device is an
    Airspy R2/Mini with LNA/MIX/VGA stages. An Airspy HF+ does not match. Any other device gets a grid.
  - `grid` tries `grid_points` evenly spaced values per stage from the ranges the device reports, capped at
    `max_points` combinations.
  - `airspy` forces the Airspy tables and fails if the stages do not fit them.
  - `initial` sets starting gains per stage name; a stage left out starts mid-range.
- `measure`: FFT size, frames per update, channel width, read timeout (seconds without data before the radio counts
  as stalled), and `clip_limit`, the fraction of near-full-scale samples that disqualifies a gain. `nfft` must give
  at least 4 FFT bins per channel at the configured rate; the config check says which `nfft` would.
- `verify`: how long the carrier check listens and what counts as continuous.
- `sweep.log`: the file each sweep's ranking is appended to (`null` for none).
- `systems[].sites[]`: `name`, `control_channels_mhz` (every frequency the site's control channel uses), and optional
  `usual_cc_mhz`. Each one must fall inside `center ± rate/2`, less 50 kHz at each edge. A site name used in two
  systems is shown as `System/Site`; two sites that would end up with the same label are a config error.

## How the carrier check works

A control channel transmits continuously; a voice channel comes and goes. Each candidate frequency is measured for
`verify.seconds`, and one that is at least `on_db` over the floor in `on_fraction` of frames counts as continuous.

1. A channel pinned with `--cc` is used only if it is continuous.
2. The site's usual channel wins whenever it is continuous, so a long, strong voice call on another of the site's
   frequencies cannot displace it.
3. Otherwise a single continuous candidate, or one leading the next by `clear_db`, is used. The live view marks it
   **ALTERNATE**.
4. If no candidate is continuous, or two look alike, the site is **UNVERIFIED**: it is left out of the meter and the
   sweep names no winner.

This is a power reading, not a decode. The decoder's control-channel SNR is the final word.

## Optional: `--remote HOST[:PORT]` (SoapyRemote)

Tested only over loopback on one host (see [Tested on hardware](#tested-on-hardware)).
`--remote sdr-host` uses `driver=remote,remote=tcp://sdr-host:55132,remote:driver=airspy`. The remote driver comes from
`radio.soapy.remote_driver`. Use `radio.soapy.args` for anything more specific. The host can be a name or an IPv4
address; IPv6 literals are not handled.

**A SoapyRemote server serves one client per device.** This works only while nothing else (for example a recorder
using the same server) is streaming from that device. Otherwise the open fails with a "One client per device"
message. When the open fails, sdr-aim tries `measure.start_tries` times, then exits with status 1.

To use the radio, stop the competing client (or the SoapyRemote service) first, and start it again afterwards.
sdr-aim never stops or restarts another program for you.

## Tests

```sh
python3 -m pip install -e '.[test]'
python3 -m pytest
```

The tests need no hardware. They cover:

- the `pick_cc` cases;
- synthetic IQ (carriers at known SNR, bursty voice carriers, gain and clipping response) driving the analyzer, the
  meter, the carrier check, the sweep and the live loop;
- the SoapySDR backend against an injected fake module;
- the airspy_rx backend and the whole program under a pseudo-terminal against a fake `airspy_rx`
  (`tests/fakes/fake_airspy_rx.py`), for each exit path: q, Ctrl-C (at start and live), SIGTERM (live and mid-sweep),
  SIGHUP, terminal hang-up, a stalled receiver, a busy radio, and a receiver that ignores SIGTERM. Each checks the exit
  status, that the terminal is restored, and that no receiver process is left.

They prove the logic and the clean-up, not RF behaviour on a real device. `tools/make_screenshots.py` regenerates
`docs/screenshots/`.

## Tested on hardware

| Date | Backend | Device | What ran | Result |
|---|---|---|---|---|
| 2026-11-27 | `airspy_rx` | Airspy R2, 771.5 MHz, 10 MS/s, `examples/lcra-700.yaml` | live view, carrier check, `L`/`l` gain keys, full sweep, `q` | all four sites carrier-checked on their usual control channels; the sweep finished and named a best setting plus a 1 dB tie note; `q` exited 0 with no receiver process left |
| 2026-11-27 | `soapy` (local, `driver=airspy`) | Airspy R2, `examples/lcra-700.yaml` with `backend: soapy`, python3-soapysdr 0.8.1 (Debian 13) | live view, carrier check, `V`/`v` gain keys, full sweep, `q` | all four sites carrier-checked; the sweep finished with a best setting plus a tie note; `q` exited 0 and the device was released (another client could open it afterwards). Before the fix below, `q` also printed `RuntimeError: SoapySDR::Device::unmake() unknown device`: `close()` called `Device.unmake()` directly, so the binding's destructor released the device a second time. `close()` now calls the binding's own `Device.close()`, which releases once. That fix was then re-run on the same hardware: `q` exited 0 with no `unmake` lines in the 200-line scrollback |
| 2026-11-27 | `soapy` with `--remote 127.0.0.1:55133` | Airspy R2 behind a SoapyRemote server (`SoapySDRServer`) on the same host, loopback | live view, carrier check, `L`/`l` gain keys, full sweep, `q` | all four sites carrier-checked; the sweep finished with a best setting plus a tie note; `q` exited 0 with no `unmake` lines in the 200-line scrollback; after the temporary server stopped, the host's regular SoapyRemote service was restarted and a client reconnected to it, showing the device had been released |

The `--remote` run used loopback on one host. It exercises the SoapyRemote client and server, not a network path between two hosts.
Nothing else has been tested on hardware: other radios, other SoapySDR driver modules and remote runs over a real network are untested.

## License

MIT, see `LICENSE`. The Airspy gain tables in `src/sdr_aim/gains.py` come from libairspy under its own BSD-style
license; see `THIRD-PARTY-NOTICES.md`.

## Contributing

Issues and pull requests are welcome. Please redact serial numbers, private hostnames and addresses from anything you
paste. Run `ruff check src tests tools` and `python3 -m pytest` first; neither needs hardware.

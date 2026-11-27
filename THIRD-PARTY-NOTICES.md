# Third-party notices

sdr-aim itself is MIT-licensed (see `LICENSE`). It includes the third-party material below, which stays under its own
license.

## libairspy (gain tables in `src/sdr_aim/gains.py`)

`src/sdr_aim/gains.py` reproduces the simplified-gain linearity and sensitivity tables (the `LIN_*` and `SEN_*`
arrays) from libairspy's `libairspy/src/airspy.c`, part of the Airspy host software:
<https://github.com/airspy/airspyone_host>. At the time sdr-aim was prepared, that repository's master was commit
`fc61ab6be57ed61f0e2bdd9c6dfae74cacef57d0` (committed 2026-07-19). libairspy is distributed under the BSD
3-clause-style license below.

Provenance of the license text: it is quoted verbatim from the Debian package `libairspy0` 1.0.10-3+b3, file
`/usr/share/doc/libairspy0/copyright`, stanza `Files: libairspy/*`, license name `AirSpy-BSD`. The license text was
not downloaded from the upstream repository for this notice, and `airspy.c` at the commit above was not re-read.
Debian's blank-line markers are shown as blank lines.

### Copyright

```
Copyright: 2013, Michael Ossmann <mike@ossmann.com>
           2012, Jared Boone <jared@sharebrained.com>
           2013-2014, Youssef Touil <youssef@airspy.com>
           2013-2014, Benjamin Vernoux <bvernoux@airspy.com>
```

### License (AirSpy-BSD)

```
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions
are met:

 Redistributions of source code must retain the above
 copyright notice, this list of conditions and the following
 disclaimer.

 Redistributions in binary form must reproduce the above copyright
 notice, this list of conditions and the following
 disclaimer in the documentation and/or other materials
 provided with the distribution.

 Neither the name of AirSpy nor the names of its
 contributors may be used to endorse or promote products derived from
 this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED.  IN NO EVENT SHALL THE COPYRIGHT
HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT,
INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING,
BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS
OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED
AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY
WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```

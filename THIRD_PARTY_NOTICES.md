# Third-party notices

PhoneCam's own source code is released under the [MIT License](LICENSE). This file lists the
third-party components that the release artifacts redistribute.

## Windows zip: the binary is distributed under GPL-2.0

The Windows PyInstaller build bundles **pyvirtualcam, which is GPL-2.0-only**. The Windows binary
as a whole (`PhoneCam.exe`, `phonecam-cli.exe` and the bundled libraries) is therefore distributed
under the terms of the GNU GPL version 2. PhoneCam's own source stays MIT. The full GPL text is
shipped as `LICENSE-GPL-2.0.txt` in the zip. The corresponding source is this repository (the tag
the release was built from) plus the upstream sources listed below, at the versions pinned or
resolved by `.github/workflows/release.yml` and `packaging/versions.env`.

The Linux packages and the tarball do not bundle pyvirtualcam, PyAV or numpy. They use the
system's Python packages.

## Components

| Component | Where | Version source | License | URL |
|---|---|---|---|---|
| pyvirtualcam | Windows zip | latest from PyPI at build time (checked: 0.15.0) | GPL-2.0-only | https://github.com/letmaik/pyvirtualcam |
| PyAV (`av`) | Windows zip | latest from PyPI at build time (checked: 19.0.2) | BSD-3-Clause | https://github.com/PyAV-Org/PyAV |
| FFmpeg libraries inside the PyAV wheel | Windows zip | bundled by the PyAV wheel | LGPL-3.0-or-later (`--enable-version3`); the wheel also ships libx264 and libx265, which are GPL-2.0-or-later | https://ffmpeg.org, https://www.videolan.org/developers/x264.html, https://www.x265.org |
| numpy | Windows zip | pulled in by pyvirtualcam | BSD-3-Clause (wheels also bundle OpenBLAS, BSD-3-Clause, and libgfortran under GPL-3.0 with the GCC runtime exception) | https://numpy.org |
| Python (CPython 3.13) | Windows zip | `actions/setup-python` in release.yml | PSF-2.0 | https://docs.python.org/3/license.html |
| PyInstaller bootloader | Windows zip | latest from PyPI at build time | GPL-2.0-or-later with a special exception that allows bundling into any program | https://pyinstaller.org |
| Unity Capture (DirectShow filter) | Windows zip | `UNITYCAPTURE_COMMIT` in `packaging/versions.env` | MIT (`packaging/windows/LICENSE-UnityCapture.txt`) | https://github.com/schellingb/UnityCapture |
| scrcpy-server and adb | Windows zip, `.deb`, `.rpm`; fetched by `install.sh` | `SCRCPY_VERSION` in `packaging/versions.env`, fetched and SHA256-checked by `packaging/fetch-server.sh` | Apache-2.0 | https://github.com/Genymobile/scrcpy |
| Pillow | Not bundled (excluded in `PhoneCam.spec`) | n/a | HPND | https://python-pillow.org |

scrcpy-server is also pushed to the phone at runtime. The Windows zip includes scrcpy's license as
`scrcpy/LICENSE-scrcpy.txt`.

The Android app has no third-party libraries beyond the Android platform SDK.

<div align="center">

<img src="assets/phonecam.svg" alt="PhoneCam logo" width="96" height="96">

# PhoneCam

**Use your Android phone as a webcam over USB or Wi-Fi.**

[![CI](https://github.com/epawan/phonecam/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/epawan/phonecam/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platforms](https://img.shields.io/badge/platforms-Linux%20%7C%20Windows%20%7C%20Android-lightgrey.svg)](#requirements)
[![Release](https://img.shields.io/github/v/release/epawan/phonecam?include_prereleases&sort=semver)](https://github.com/epawan/phonecam/releases)

[Features](#features) ·
[How it works](#how-it-works) ·
[Download](#download) ·
[Installation](#installation) ·
[Quick start](#quick-start) ·
[Usage](#usage) ·
[Configuration](#configuration) ·
[Troubleshooting](#troubleshooting) ·
[Contributing](#contributing)

</div>

---

PhoneCam streams your Android phone's camera to a virtual camera on your computer, so you can
select it in Meet, Zoom, Teams, or any other app that accepts a webcam. It runs `scrcpy-server`
on the phone over ADB, decodes the H.264 stream on the computer, and keeps the virtual camera
open while it switches between USB and Wi-Fi, changes quality, or recovers from a dropped link.
Linux is the primary, tested platform. Windows support is new in 0.2.0 and has yet to be tested
on real hardware.

> **Status:** [0.2.0-rc.1](https://github.com/epawan/phonecam/releases) is available as a pre-release. See
> [Project status](#project-status).

## Download

Latest pre-release: **[0.2.0-rc.1](https://github.com/epawan/phonecam/releases/tag/v0.2.0-rc.1)**
([all releases](https://github.com/epawan/phonecam/releases)).

| Platform | Download |
| --- | --- |
| Debian / Ubuntu | [`phonecam_0.2.0.rc.1_all.deb`](https://github.com/epawan/phonecam/releases/download/v0.2.0-rc.1/phonecam_0.2.0.rc.1_all.deb) |
| Fedora | [`phonecam-0.2.0.rc.1-1.fc45.noarch.rpm`](https://github.com/epawan/phonecam/releases/download/v0.2.0-rc.1/phonecam-0.2.0.rc.1-1.fc45.noarch.rpm) |
| Windows 10/11 (x64) | [`PhoneCam-0.2.0-rc.1-windows-x64.zip`](https://github.com/epawan/phonecam/releases/download/v0.2.0-rc.1/PhoneCam-0.2.0-rc.1-windows-x64.zip) |
| Android remote | [`PhoneCamRemote-v0.2.0-rc.1.apk`](https://github.com/epawan/phonecam/releases/download/v0.2.0-rc.1/PhoneCamRemote-v0.2.0-rc.1.apk) |
| Linux, any distro (source) | [`phonecam-v0.2.0-rc.1-linux.tar.gz`](https://github.com/epawan/phonecam/releases/download/v0.2.0-rc.1/phonecam-v0.2.0-rc.1-linux.tar.gz) |

Installation steps for each platform are under [Installation](#installation).

## Features

- **USB and Wi-Fi failover.** With Wireless debugging paired, PhoneCam keeps a Wi-Fi connection
  on standby while streaming over USB. If the cable is unplugged, it continues over Wi-Fi and
  returns to USB when the cable is reconnected. The virtual camera stays available to your video
  app throughout; during a switch it shows a held frame or a reconnecting screen.
- **Adaptive quality.** PhoneCam adjusts resolution, frame rate, and bitrate based on measured
  network delay, stalls, dropped frames, and decode time.
- **Thermal and battery awareness.** PhoneCam reads the phone's thermal status and battery level
  and caps quality when the phone gets warm or runs low on battery.
- **Health monitoring.** Status reports the active connection, source and output frame rates,
  estimated network delay, and reasons such as low light, stalls, or a busy camera.
- **Hardware decoding on Linux.** PhoneCam uses VA-API decoding when available and falls back to
  software decoding automatically.
- **Three ways to control it.** A Linux desktop app with live preview, a local web UI, and an
  optional Android remote app.
- **No watermark** and no account. Everything runs locally.

## How it works

```mermaid
flowchart LR
    subgraph Phone["Android phone"]
        CAM["Camera"] --> SRV["scrcpy-server<br/>(pushed over ADB)"]
        REM["PhoneCam Remote<br/>(optional)"]
    end
    subgraph PC["Computer"]
        DMN["PhoneCam daemon<br/>decode · failover · adaptive quality"]
        VC["Virtual camera<br/>v4l2loopback (Linux)<br/>OBS Virtual Camera (Windows)"]
        API["Control API + web UI<br/>127.0.0.1:7748"]
        APP["Video app<br/>(Meet, Zoom, Teams)"]
        GUI["Desktop app (Linux)"]
    end
    SRV -- "H.264 over ADB<br/>(USB or Wi-Fi)" --> DMN
    DMN --> VC --> APP
    DMN --- API
    GUI --> API
    REM -- "adb reverse" --> API
```

PhoneCam pushes `scrcpy-server` (scrcpy 5.0.1) to the phone and reads the H.264 stream directly
from the ADB socket. Nothing needs to be installed on the phone to stream. The Android app is a
remote control only.

On Linux, decoding and output use GStreamer through PyGObject, and the output is a
`v4l2loopback` device named **Phone Camera** (`/dev/video10`). On Windows, PhoneCam decodes with
PyAV and writes to **OBS Virtual Camera** through pyvirtualcam. The output format is fixed for the
life of the process, so stream restarts behind it are invisible to the video app. See
[docs/DESIGN.md](docs/DESIGN.md) for the full design.

## Requirements

| Platform | Requirements |
| --- | --- |
| **Android** | A phone that supports scrcpy camera capture, with Developer options enabled: USB debugging for USB, Wireless debugging for Wi-Fi. The optional remote app requires Android 8.0 (API level 26) or later. |
| **Linux** | Python 3.11 or later, ADB, GStreamer with PyGObject and H.264 decoding (`gstreamer1.0-libav`), and `v4l2loopback` for your running kernel. The desktop app uses GTK 4 and libadwaita. |
| **Windows** | Windows x64 and OBS Studio 30 or later (for OBS Virtual Camera). The zip bundles the runtime, ADB, and `scrcpy-server`. The source installer requires PowerShell 5.1 or later and Python 3.12 or later with the `py` launcher. |

## Installation

> **Available now** on [GitHub Releases](https://github.com/epawan/phonecam/releases) (pre-release 0.2.0-rc.1): the `.deb`, `.rpm`,
> Windows zip, Linux tarball, and Android APK.
> **Coming with the stable 0.2.0 release:** the APT and DNF repositories (hosted on GitHub
> Pages), the AUR package, and the winget package.

### Debian and Ubuntu

*The APT repository opens with the stable 0.2.0 release.* Until then, install the `.deb` from
[GitHub Releases](https://github.com/epawan/phonecam/releases) with `sudo apt install ./phonecam_*_all.deb`. Once it is live, add the
[APT repository](https://epawan.github.io/phonecam/) and install the `phonecam` package:

```sh
sudo install -d /etc/apt/keyrings
curl -fsSL https://epawan.github.io/phonecam/key.gpg | sudo tee /etc/apt/keyrings/phonecam.gpg >/dev/null
echo "deb [signed-by=/etc/apt/keyrings/phonecam.gpg] https://epawan.github.io/phonecam/apt stable main" \
  | sudo tee /etc/apt/sources.list.d/phonecam.list
sudo apt update
sudo apt install phonecam
```

Alternatively, download the `.deb` from GitHub Releases and run
`sudo apt install ./phonecam_*_all.deb`.

### Fedora

*The DNF repository opens with the stable 0.2.0 release; the `.rpm` is on
[GitHub Releases](https://github.com/epawan/phonecam/releases) now.* Enable
[RPM Fusion Free](https://rpmfusion.org/Configuration) first; it provides
`gstreamer1-plugin-libav` and the `v4l2loopback` kernel module. Then run:

```sh
sudo curl -fsSL -o /etc/yum.repos.d/phonecam.repo https://epawan.github.io/phonecam/phonecam.repo
sudo dnf install phonecam akmod-v4l2loopback
```

### Arch Linux

*The AUR package arrives with the stable 0.2.0 release.*

```sh
yay -S phonecam
```

### Windows

> Windows support is new and untested on real hardware. Reports are welcome.

1. Install [OBS Studio](https://obsproject.com/) 30 or later. Open it, click
   **Start Virtual Camera** once to register the camera, then close OBS.
2. Install PhoneCam using one of these options:
   - **Zip**: download `PhoneCam-<version>-windows-x64.zip` from
     [GitHub Releases](https://github.com/epawan/phonecam/releases), extract it, and run `PhoneCam.exe`.
   - **winget** (*after the stable 0.2.0 release and manifest acceptance*):
     `winget install epawan.PhoneCam`, then `phonecam start --open-ui`.
   - **From source**: see below.

### From source

**Linux (Debian or Ubuntu, x86-64).** Install the prerequisites, then run the installer from the
checkout:

```sh
git clone https://github.com/epawan/phonecam.git
cd phonecam
sudo apt install python3 curl adb v4l2loopback-dkms gir1.2-gtk-4.0 gir1.2-adw-1
./install.sh
```

The installer:

- downloads scrcpy 5.0.1 into `~/.local/share/scrcpy` and verifies its SHA-256 checksum;
- installs the required GStreamer and PyGObject packages (with `sudo`);
- configures `v4l2loopback` to load on boot with `/dev/video10` (**Phone Camera**) and an
  internal `/dev/video11`;
- installs `phonecam` and `phonecam-gui` into `~/.local/bin` and adds PhoneCam to the app menu.

Add `~/.local/bin` to your `PATH` if it is not already there.

**Windows.** Install OBS Studio and Python 3.12 or later (with the `py` launcher), then run from
the checkout:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

The installer sets up a virtual environment, scrcpy 5.0.1 (ADB and `scrcpy-server`), and the app
in `%LOCALAPPDATA%\PhoneCam`, and adds a **PhoneCam** Start menu shortcut.

### Android remote (optional)

Download the `PhoneCamRemote` APK from [GitHub Releases](https://github.com/epawan/phonecam/releases) and install it with the phone
connected:

```sh
adb install -r PhoneCamRemote-v<version>.apk
```

To build it from source, see the Android remote section of [CONTRIBUTING.md](CONTRIBUTING.md).

## Quick start

1. **Enable Developer options** on the phone: open **Settings > About phone** and tap
   **Build number** seven times. The exact menu path varies by manufacturer.
2. **Connect over USB:** turn on **USB debugging**, connect the cable, and accept the debugging
   prompt on the phone. `adb devices` should list the phone as `device`.
3. **Optional, for Wi-Fi and failover:** put the phone and computer on the same network and turn
   on **Wireless debugging**. Pair once, then connect:

   ```sh
   adb pair IP:PORT      # address and code from "Pair device with pairing code"
   adb connect IP:PORT   # address shown on the main Wireless debugging screen
   ```

   The pairing and connection ports differ. In the Windows zip, ADB is at `scrcpy\adb.exe`.
4. **Start PhoneCam:**
   - Linux: open **PhoneCam** from the app menu and select **Start camera**, or run
     `phonecam start`.
   - Windows: open **PhoneCam** from the Start menu, or run `PhoneCam.exe` from the zip.
5. **Select the camera** in your video app: **Phone Camera** on Linux, **OBS Virtual Camera** on
   Windows.

## Usage

### Desktop app (Linux)

Run `phonecam-gui` or open **PhoneCam** from the app menu. It shows a live preview, the stream
settings, the active connection, and stream health. The app menu entry also provides
**Start / Stop camera** and **Stop camera** actions.

### Web UI

While PhoneCam is running, open <http://127.0.0.1:7748/> on the same computer. On Windows, the
web UI is the main interface; `phonecam start --open-ui` opens it automatically.

### Android remote

Open **PhoneCam Remote** on the phone after PhoneCam connects. It shows connection health,
battery, and thermal status, and lets you pause or resume video, switch cameras, and adjust
quality.

### Command line

```sh
phonecam start      # run in the foreground (Ctrl+C to stop)
phonecam toggle     # start in the background, or stop it
phonecam status     # connection, stream and health
```

See the [command-line reference](docs/USAGE.md) for all commands and options.

## Configuration

Settings are saved automatically when you change them in the desktop app, web UI or Android remote.
To edit the settings file or use environment variables, see [Configuration](docs/CONFIGURATION.md).

## Troubleshooting

**The phone is not detected.**
Run `adb devices`. The phone must be in the `device` state. If it shows `unauthorized`,
reconnect the cable and accept the prompt on the phone. For Wi-Fi, check pairing and reconnect
with the address on the Wireless debugging screen.

**The video app does not list the camera (Linux).**
Make sure `v4l2loopback` is installed for your running kernel, then run
`sudo modprobe v4l2loopback`. If the module was loaded before installation and `/dev/video10`
is missing, reboot to apply the configuration. `phonecam selftest` checks the output device.

**OBS Virtual Camera is missing or busy (Windows).**
Install OBS Studio 30 or later, start its virtual camera once, and close OBS before starting
PhoneCam.

**The phone camera is busy.**
Close any app on the phone that is using the camera, then try again.

**Video lags over Wi-Fi.**
Prefer USB where possible. Over Wi-Fi, keep adaptive quality on.

**The picture is dark or the frame rate is low.**
Health reports `low_light` when the camera delivers fewer frames than requested. Add light or
lower the frame rate.

**"control port 7748 unavailable".**
Another PhoneCam instance or another program is using the port. Run `phonecam stop`, or set
`PHONECAM_PORT` (see [Configuration](docs/CONFIGURATION.md)).

Background runs started with `phonecam toggle` write to `phonecam.log` in the runtime
directory.

## Security and privacy

- Video stays on your computer. The stream goes from the phone to your computer over ADB
  (USB or your local network); PhoneCam has no cloud service or account.
- The control API and web UI listen on `127.0.0.1` only. Requests whose `Host` header is not
  `127.0.0.1` or `localhost` on the control port are rejected, and `POST` requests must be JSON.
  This blocks DNS rebinding and simple cross-site requests from web pages.
- PhoneCam runs `adb reverse` so the Android remote can reach the API through the debugging
  connection. **Any app on the phone can reach the API through that tunnel**, and the API has no
  authentication. Through it, an app can change stream settings, pause or resume video, and stop
  PhoneCam.
- USB debugging and Wireless debugging grant broad access to the phone. Turn them off when you
  are not using them, and pair Wireless debugging only on networks you trust.

## Project status

PhoneCam 0.2.0-rc.1 is a pre-release for testing. The stable 0.2.0 release follows real-device testing.

| Area | Status |
| --- | --- |
| Linux | Primary platform. Automated tests run against a simulated phone; real-device testing of the 0.2 core is in progress. |
| Windows | New in 0.2.0. CI checks imports and installer syntax, and the release build smoke-tests the CLI. Real-hardware testing is pending. |
| Android remote | Optional. Built in CI. |
| Packages | `.deb`, `.rpm`, Windows zip and APK on GitHub Releases. APT, DNF, AUR, and winget arrive with the stable 0.2.0 release. |

See [CHANGELOG.md](CHANGELOG.md) for release history.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup,
checks, and pull request guidelines, and [docs/DESIGN.md](docs/DESIGN.md) before changing the
streaming core.

Run the tests from the repository root. They need no phone or internet connection:

```sh
python3 -m unittest discover -s tests -v
```

To run the pipeline without a phone, stream synthetic video:

```sh
./phonecam start --source fake --sink appsink --no-preview
```

See [tests/README.md](tests/README.md) for test coverage and
[docs/MANUAL_TEST.md](docs/MANUAL_TEST.md) for real-phone checks.

## License

PhoneCam is released under the [MIT License](LICENSE).
Copyright (c) 2026 PhoneCam (epawan).

PhoneCam uses `scrcpy-server` from [scrcpy](https://github.com/Genymobile/scrcpy) to capture the
phone camera.

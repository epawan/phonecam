<div align="center">

<img src="assets/banner.gif" alt="PhoneCam: your Android phone as a webcam, USB or Wi-Fi" width="100%">

<img src="assets/phonecam.svg" alt="PhoneCam logo" width="96" height="96">

# PhoneCam

**Use your Android phone as a webcam over USB or Wi-Fi.**

[![CI](https://github.com/epawan/phonecam/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/epawan/phonecam/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platforms](https://img.shields.io/badge/platforms-Linux%20%7C%20Windows%20%7C%20Android-lightgrey.svg)](#requirements)
[![Release](https://img.shields.io/github/v/release/epawan/phonecam?sort=semver)](https://github.com/epawan/phonecam/releases)

[Features](#features) ·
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
select it in any app that accepts a webcam. Over USB it uses `scrcpy-server` through ADB. Over
Wi-Fi the PhoneCam Android app streams the camera itself, with no Developer options and no
pairing cable: you match a number shown on the phone and the computer once, and the video is
encrypted. The virtual camera stays open while PhoneCam switches between USB and Wi-Fi, changes
quality, rotates the picture, or recovers from a dropped link. Linux is the primary, tested
platform; Windows is new and has yet to be tested on real hardware. See
[docs/DESIGN.md](docs/DESIGN.md) for the design.

> **Status:** stable release [0.3.0](https://github.com/epawan/phonecam/releases/latest).
> See [Project status](#project-status).

## Download

Get the [latest release](https://github.com/epawan/phonecam/releases/latest)
([all releases](https://github.com/epawan/phonecam/releases)).

| Platform | Download |
| --- | --- |
| Debian / Ubuntu | [`phonecam_0.3.0_all.deb`](https://github.com/epawan/phonecam/releases/download/v0.3.0/phonecam_0.3.0_all.deb) |
| Fedora | [`phonecam-0.3.0-1.fc45.noarch.rpm`](https://github.com/epawan/phonecam/releases/download/v0.3.0/phonecam-0.3.0-1.fc45.noarch.rpm) |
| Windows 10/11 (x64) | [`PhoneCam-0.3.0-windows-x64.zip`](https://github.com/epawan/phonecam/releases/download/v0.3.0/PhoneCam-0.3.0-windows-x64.zip) |
| Android app | [`PhoneCamRemote-v0.3.0.apk`](https://github.com/epawan/phonecam/releases/download/v0.3.0/PhoneCamRemote-v0.3.0.apk) |
| Linux, any distro (source) | [`phonecam-v0.3.0-linux.tar.gz`](https://github.com/epawan/phonecam/releases/download/v0.3.0/phonecam-v0.3.0-linux.tar.gz) |

Installation steps for each platform are under [Installation](#installation).

## Features

- **Wi-Fi without Developer options.** Install the PhoneCam app, tap **Start Wi-Fi camera**, and
  pair once by matching a number on the phone and the computer. Video is encrypted and only a
  paired computer can view it.
- **USB and Wi-Fi failover.** If the cable is unplugged, PhoneCam continues over Wi-Fi and
  returns to USB when it is reconnected. The virtual camera stays available to your video app;
  during a switch it shows a held frame or a reconnecting screen.
- **Rotation.** Rotate the picture 0, 90, 180 or 270 degrees, live, from the desktop app, web UI
  or phone.
- **Preview on the phone.** Optional live preview in the app while streaming over Wi-Fi, and a
  simpler phone screen with Start/Stop, Pause, Switch camera, Rotate and Preview.
- **Windows without OBS.** The MIT-licensed Unity Capture filter is bundled and registered as the
  **PhoneCam** camera; OBS Virtual Camera is optional.
- **Adaptive quality, thermal and battery awareness, and health monitoring** for stalls, dropped
  frames, low light and network delay.
- **Safe hardware decoding on Linux.** VA-API is used only after a probe in a separate process
  passes, with automatic software fallback; shutdown has a hard deadline.
- **Self-repair.** `phonecam repair` fixes missing or stuck virtual cameras without a password.
- **Desktop app, web UI and Android app.** No watermark, no account; everything runs locally.

## Requirements

| Platform | Requirements |
| --- | --- |
| **Android** | A phone that supports scrcpy camera capture, with USB debugging for USB. Wi-Fi through the PhoneCam app needs no Developer options. The PhoneCam app requires Android 8.0 (API level 26) or later. |
| **Linux** | Python 3.11 or later, ADB, GStreamer with PyGObject and H.264 decoding (`gstreamer1.0-libav`), and `v4l2loopback` for your running kernel. The desktop app uses GTK 4 and libadwaita. |
| **Windows** | Windows x64. No OBS needed: the PhoneCam virtual camera is bundled (one permission prompt on first start). The zip bundles the runtime, ADB, and `scrcpy-server`. The source installer requires PowerShell 5.1 or later and Python 3.12 or later with the `py` launcher. |

## Installation

Packages are on [GitHub Releases](https://github.com/epawan/phonecam/releases). The APT and DNF
repositories, the AUR package and winget are published as they become available.

### Debian and Ubuntu

Install the `.deb` from [GitHub Releases](https://github.com/epawan/phonecam/releases) with
`sudo apt install ./phonecam_*_all.deb`, or, when the
[APT repository](https://epawan.github.io/phonecam/) is live, add it and install the `phonecam` package:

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

*The `.rpm` is on [GitHub Releases](https://github.com/epawan/phonecam/releases); the DNF
repository follows.* Enable
[RPM Fusion Free](https://rpmfusion.org/Configuration) first; it provides
`gstreamer1-plugin-libav` and the `v4l2loopback` kernel module. Then run:

```sh
sudo curl -fsSL -o /etc/yum.repos.d/phonecam.repo https://epawan.github.io/phonecam/phonecam.repo
sudo dnf install phonecam akmod-v4l2loopback
```

### Arch Linux

*The AUR package is published when available.*

```sh
yay -S phonecam
```

### Windows

> Windows support is new and untested on real hardware. Reports are welcome. OBS is not needed.

1. Install PhoneCam using one of these options:
   - **Zip**: download `PhoneCam-<version>-windows-x64.zip` from
     [GitHub Releases](https://github.com/epawan/phonecam/releases), extract it, and run `PhoneCam.exe`.
   - **winget** (*after manifest acceptance*):
     `winget install epawan.PhoneCam`, then `phonecam start --open-ui`.
   - **From source**: see below.
2. On first start, Windows asks once for permission to install the **PhoneCam** virtual camera
   (bundled Unity Capture filter, MIT). The control panel opens in your browser at
   http://127.0.0.1:7748/; there is no console window. To remove the camera later, run
   `Uninstall-camera.cmd` from the zip folder (or `phonecam vcam unregister`); the source installer
   has `install.ps1 -Uninstall`. OBS Virtual Camera is an optional fallback.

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

**Windows.** Install Python 3.12 or later (with the `py` launcher), then run from
the checkout:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

The installer sets up a virtual environment, scrcpy 5.0.1 (ADB and `scrcpy-server`), and the app
in `%LOCALAPPDATA%\PhoneCam`, and adds a **PhoneCam** Start menu shortcut.

### Android app

Download the `PhoneCamRemote` APK (needed for Wi-Fi without Developer options) from [GitHub Releases](https://github.com/epawan/phonecam/releases) and install it with the phone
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
3. **Optional, for Wi-Fi without Developer options:** install the PhoneCam app
   ([Android remote](#android-app)), put the phone and computer on the same
   network (not a guest network), open the app, tap **Start Wi-Fi camera**, then **Pair new
   computer** and run `phonecam pair` (or press **Pair** in the app or web UI). Confirm that the number on the
   computer matches the one on the phone, then tap **Allow** (a 6-digit code is the fallback). See [Wi-Fi pairing](docs/USAGE.md#wi-fi-with-the-phonecam-app).
   The older route, **Wireless debugging** with `adb pair` / `adb connect`, still works. Turn on
   **Wi-Fi via Wireless debugging (adb) standby** (off by default) to keep it warm during USB use.
4. **Start PhoneCam:**
   - Linux: open **PhoneCam** from the app menu and select **Start camera**, or run
     `phonecam start`.
   - Windows: open **PhoneCam** from the Start menu, or run `PhoneCam.exe` from the zip.
5. **Select the camera** in your video app: **Phone Camera** on Linux, **PhoneCam** on
   Windows (or **OBS Virtual Camera** if you use OBS instead).

## Usage

### Desktop app (Linux)

Run `phonecam-gui` or open **PhoneCam** from the app menu. It shows a live preview, the stream
settings, the active connection, and stream health. The app menu entry also provides
**Start / Stop camera** and **Stop camera** actions.

### Web UI

While PhoneCam is running, open <http://127.0.0.1:7748/> on the same computer. On Windows, the
web UI is the main interface; `phonecam start --open-ui` opens it automatically.

### Android app

Open **PhoneCam** on the phone. It shows one status line and lets you start or stop the Wi-Fi
camera, pause, switch cameras, rotate, and preview. Numbers, pairing and quality are under
**Details**.

### Command line

```sh
phonecam start      # run in the foreground (Ctrl+C to stop)
phonecam toggle     # start in the background, or stop it
phonecam status     # connection, stream and health
phonecam pair       # pair with the PhoneCam app over Wi-Fi
phonecam phones     # discovered and paired phones
phonecam repair     # repair the virtual cameras (Linux)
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

**No virtual camera (Windows).**
The control panel shows **Install PhoneCam camera**; select it and allow the Windows prompt
(or run `phonecam vcam register`). `phonecam vcam status` shows what is installed. Only if that is
not possible, install OBS Studio 30+ and click Start Virtual Camera once, then close OBS.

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

PhoneCam 0.3.0 is a stable release.

| Area | Status |
| --- | --- |
| Linux | Primary platform. Automated tests run against a simulated phone. |
| Windows | CI checks imports and installer syntax, and the release build smoke-tests the CLI. Real-hardware testing is pending. |
| Android app | Built and signed in CI. |
| Packages | `.deb`, `.rpm`, Windows zip and APK on GitHub Releases. APT, DNF, AUR and winget follow when available. |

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

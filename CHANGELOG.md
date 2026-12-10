# Changelog

All notable changes to PhoneCam are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and PhoneCam
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `/v2/debug/fault` with a non-numeric `ms` answers 400 `ms must be an integer` instead of
  ending the request with a traceback and a 500.

## [0.3.0] - 2026-12-10

### Added

- **Wi-Fi without Developer options.** The PhoneCam Android app captures the camera and streams
  H.264 over Wi-Fi itself (TLS with a pinned certificate). Pair once by matching a number shown
  on the phone and the computer (6-digit code entry remains as a fallback). Failover order is
  USB, then the app, then adb Wi-Fi, behind the same persistent virtual camera.
- `phonecam pair`, `phonecam phones`, `phonecam unpair`, `phonecam repair`, `phonecam vcam
  status|register|unregister`, and `start --no-app`, `--app-addr`, `--adb-wifi-standby`,
  `--rotation`.
- Rotation (0/90/180/270), applied live on the computer; the virtual camera size never changes.
- Web UI redesigned to match the desktop app: status with the real start error, Start/Stop,
  phones list, Connect phone, pairing, health, settings, rotate and Quit.
- Windows no longer needs OBS: the MIT-licensed Unity Capture filter is bundled and registered
  once as the "PhoneCam" camera (one UAC prompt). OBS Virtual Camera remains a fallback.
  `PhoneCam.exe` opens the web UI without a console window.
- Android app 0.3.0: simpler main screen, optional live preview over Wi-Fi, Rotate, foreground
  camera service, notification Pause and Stop actions.
- `phonecam repair`: password-free repair of the Linux virtual cameras with
  `v4l2loopback-ctl`; runs at daemon start and from the desktop app.

### Changed

- The adb Wireless debugging standby is off by default (`adb_wifi_standby`).
- `phonecam start` runs app-only when scrcpy-server is missing and `app_wifi` is on.

### Fixed

- **GPU-hang safety:** `decoder=auto` uses VA-API only after a probe in a separate process
  passes; the verdict is cached per driver and kernel. Shutdown has a 5 s deadline, then
  forces exit.
- Pairing store no longer shows stale "Paired" entries or overwrites other processes' changes.
- Unreachable Wi-Fi phones back off (2, 5, 10, 30 s) instead of retrying every half second.
- `start --device` no longer rewrites the saved output device; install.sh no longer writes a
  stray quote in the camera name.

## [0.2.0]

Prepared for the first tagged release.

### Added

- Automatic USB and Wi-Fi failover with a paired Wi-Fi standby connection and automatic
  return to USB by default.
- Adaptive stream quality, with additional limits when the phone is warm or running low
  on battery.
- Stream health monitoring for stalls, dropped frames, low light, and estimated network
  delay.
- A local web UI at `http://127.0.0.1:7748/` and a v2 control API. The `/status` and
  `/set` compatibility endpoints remain available.
- Windows support using PyAV and OBS Virtual Camera, with a PowerShell installer and an
  x64 zip build. Windows support has yet to be tested on real hardware.
- A synthetic phone source, automated tests, and CI checks for Linux, Windows, and the
  Android remote.
- Tag-driven release builds for Android, Linux, and Windows. APT and DNF repositories on
  GitHub Pages, the AUR package, and winget manifests are coming with the first release.
  The winget listing requires manifest acceptance.

### Changed

- PhoneCam now reads H.264 directly from `scrcpy-server` over ADB. The Linux scrcpy-client
  route remains available with `phonecam start --source legacy`.
- The virtual camera stays open during connection switches and stream settings changes.
  It displays a held frame or a status screen while the stream recovers.
- The Android remote shows connection health, battery, and thermal status and includes
  updated controls and a new launcher icon.

### Fixed

- Live source frame rate and estimated network delay now appear while the stream is running.

## [0.1.0] - 2026-12-10

### Added

- Initial Linux CLI and GTK desktop app, with scrcpy camera capture, a `v4l2loopback`
  virtual camera, live preview, an installer, and the Android remote.

[Unreleased]: https://github.com/epawan/phonecam/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/epawan/phonecam/releases/tag/v0.3.0
[0.1.0]: https://github.com/epawan/phonecam/commits/main
[0.2.0]: https://github.com/epawan/phonecam/releases/tag/v0.2.0

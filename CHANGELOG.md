# Changelog

All notable changes to PhoneCam are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and PhoneCam
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/epawan/phonecam/commits/main
[0.1.0]: https://github.com/epawan/phonecam/commits/main
[0.2.0]: https://github.com/epawan/phonecam/releases/tag/v0.2.0

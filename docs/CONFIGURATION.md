# Configuration

Settings are stored in `config.json`:

| Platform | Location |
| --- | --- |
| Linux | `~/.config/phonecam/config.json` (or `$XDG_CONFIG_HOME/phonecam/config.json`) |
| Windows | `%LOCALAPPDATA%\PhoneCam\config.json` |

Most settings can be changed from the desktop app, web UI, Android remote, or `phonecam start`
options. If you edit the file by hand, stop PhoneCam first.

| Key | Default | Description |
| --- | --- | --- |
| `camera` | `"0"` | Phone camera ID. |
| `res` | `"1080p"` | Stream resolution, or the adaptive ceiling. |
| `fps` | `30` | Stream frame rate (`15`, `24`, `30`). |
| `bitrate` | `"8M"` | Stream bitrate. |
| `adaptive` | `true` | Adjust quality automatically. |
| `prefer_usb` | `true` | Return to USB when it becomes available. |
| `output_res` | `"720p"` | Virtual camera resolution. Takes effect on the next start. |
| `decoder` | `"auto"` | `auto`, `va`, or `sw` (Linux). |
| `device` | `"/dev/video10"` | `v4l2loopback` output device (Linux). |
| `wifi` | `""` | Wireless debugging address used for the Wi-Fi standby. |
| `wifi_tcpip_fallback` | `false` | Use `adb tcpip` when Wireless debugging is off. Restarts adbd on the phone. |
| `vcam_backend` | `"obs"` | Windows virtual camera backend (`obs` or `unitycapture`). |

Environment variables override the defaults:

| Variable | Overrides |
| --- | --- |
| `PHONECAM_CONFIG_DIR` | Directory containing `config.json`. |
| `PHONECAM_RUNTIME_DIR` | Directory for the PID file, log, and Linux preview socket. Default: `$XDG_RUNTIME_DIR/phonecam` on Linux, `%LOCALAPPDATA%\PhoneCam\run` on Windows. |
| `PHONECAM_PORT` | Control API and web UI port. Default: `7748`. |
| `PHONECAM_SERVER_JAR` | Path to a `scrcpy-server` file. It must be version 5.0.1. |
| `PHONECAM_VCAM_BACKEND` | Windows virtual camera backend. Default: `obs`. |
| `PHONECAM_VCAM_DEVICE` | Windows virtual camera device name. |

Use the same `PHONECAM_PORT` value for the daemon, desktop app, and CLI. The Android remote
always uses port 7748 on the phone; PhoneCam maps it to the configured desktop port.

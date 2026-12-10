# Command-line reference

PhoneCam's `phonecam` command controls the daemon. The desktop app, web UI and Android remote
cover everyday use; this page lists every command and option.

## Commands

| Command | Description |
| --- | --- |
| `phonecam start` | Run in the foreground. Press Ctrl+C to stop. |
| `phonecam start --open-ui` | Start and open the web UI in the browser. |
| `phonecam toggle` | Start in the background, or stop the running instance. |
| `phonecam stop` | Stop the running instance. |
| `phonecam status` | Show the connection, stream, output, health, and settings. |
| `phonecam cameras` | List the phone's cameras and their IDs. Requires the scrcpy client, which the Windows zip does not include. |
| `phonecam selftest` | Check ADB, `scrcpy-server`, the media backend, the output device, and the control port. Run it while PhoneCam is stopped. |

## Options for `phonecam start`

| Option | Values | Description |
| --- | --- | --- |
| `--camera ID` | ID from `phonecam cameras` | Phone camera to use. |
| `--res` | `720p`, `1080p` | Stream resolution (the ceiling when adaptive quality is on). |
| `--fps` | `15`, `24`, `30` | Stream frame rate. |
| `--bitrate` | `2M`, `3M`, `4M`, `6M`, `8M`, `12M`, `16M` | Stream bitrate. |
| `--output-res` | `720p`, `1080p` | Virtual camera resolution. Applies for the whole run. |
| `--decoder` | `auto`, `va`, `sw` | Linux decoder: automatic, VA-API hardware, or software. |
| `--no-adaptive` | | Turn off adaptive quality. |
| `--device PATH` | default `/dev/video10` | `v4l2loopback` output device (Linux). |
| `--wifi IP:PORT` | | Wireless debugging address to connect to. |
| `--source` | `server` (default), `legacy`, `fake` | `legacy` uses the scrcpy client route on Linux; `fake` streams synthetic video for testing. |

Settings passed to `start` are saved to the config file, except with `--source fake`. In the
Windows zip, use `phonecam-cli.exe` in place of `phonecam`; the Windows source installer provides
`%LOCALAPPDATA%\PhoneCam\app\phonecam.cmd`.

See [Configuration](CONFIGURATION.md) for the settings file and environment variables.

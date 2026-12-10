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
| `phonecam pair [--addr IP[:PORT]]` | Pair with the PhoneCam app. Finds phones whose pairing window is open (3 s), asks for the 6-digit code, then waits for **Allow** on the phone. Exit 0 paired, 1 none found or network error, 2 wrong code or denied. |
| `phonecam phones` | List discovered and paired phones and their status. |
| `phonecam unpair ID_PREFIX` / `--all` | Forget paired phones on this computer. Tap **Forget** in the app too. |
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
| `--rotation` | `0`, `90`, `180`, `270` | Rotate the picture clockwise (saved). Change it live with the Rotate button. |
| `--no-adaptive` | | Turn off adaptive quality. |
| `--device PATH` | default `/dev/video10` | `v4l2loopback` output device (Linux). |
| `--wifi IP:PORT` | | Wireless debugging address to connect to. |
| `--no-app` | | Do not use the PhoneCam app over Wi-Fi (saved as `app_wifi: false`). |
| `--app-addr IP[:PORT]` | | Also look for the phone at this address. Repeatable, saved to `app_addrs`. |
| `--adb-wifi-standby` | `on`, `off` | Keep an adb Wireless debugging link warm during USB use. Default off. |
| `--source` | `server` (default), `legacy`, `fake` | `legacy` uses the scrcpy client route on Linux; `fake` streams synthetic video for testing. |

Settings passed to `start` are saved to the config file, except with `--source fake`. In the
Windows zip, use `phonecam-cli.exe` in place of `phonecam`; the Windows source installer provides
`%LOCALAPPDATA%\PhoneCam\app\phonecam.cmd`.

## Wi-Fi with the PhoneCam app

No Developer options, USB debugging or Wireless debugging are needed.

1. Install the `PhoneCamRemote` APK, open it, and tap **Start Wi-Fi camera**. Allow the camera and
   notification prompts. The phone shows "Ready on Wi-Fi". Android requires you to start it
   from the app; after a reboot or if the system kills it, open the app and tap Start again.
2. Tap **Pair new computer** (the window stays open 2 minutes, 3 attempts).
3. On the computer run `phonecam pair`, or press **Pair** in the desktop app or web UI. Type the
   6-digit code shown on the phone. When the computer says the code is correct, tap **Allow**.
4. Run `phonecam start`. With no USB cable, PhoneCam streams over Wi-Fi. Plug USB in and it
   switches to USB after about 3 seconds, and releases the phone camera.

Discovery uses UDP port 47480 and the stream uses TCP port 47481 on the phone; the computer
only makes outgoing connections. If the phone is not found, check that both are on the same
network and it is not a guest network or one with client isolation, or give its address with
`phonecam pair --addr IP` or `phonecam start --app-addr IP`. Pairing stores a key in
`pairings.json` in the config directory (mode 0600). Reinstalling the app creates a new
identity: run `phonecam unpair` and pair again.

See [Configuration](CONFIGURATION.md) for the settings file and environment variables.

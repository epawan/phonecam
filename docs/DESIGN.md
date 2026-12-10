# PhoneCam v2 design

The Wi-Fi app mode (no Developer options) is specified in [WIFI_APP_DESIGN.md](WIFI_APP_DESIGN.md).

Status: design for implementation. Audience: CODER, UI/UX+TEST, REVIEWER agents.
Constraints: Python 3.13 and the stdlib on Linux, plus system GStreamer 1.26 through PyGObject
(`python3-gi`, `gir1.2-gst-plugins-base-1.0`). No Rust. On Windows, pip packages are allowed.
The repo lives on an NTFS drive with little free space, so put venvs and large builds under `~`.

## 1. Key decisions (TL;DR)

1. **Stop using the scrcpy client and the `gst-launch` relay.** PhoneCam starts `scrcpy-server`
   on the phone itself through adb and reads the H.264 stream straight from the adb socket.
   The jar is the one that ships with scrcpy: `~/.local/share/scrcpy/scrcpy-server` here, and
   `scrcpy-server` in the Windows zip. Why:
   - it removes one process and the `/dev/video11` hop;
   - each packet carries the device PTS, which makes real latency and jitter measurement possible;
   - Linux and Windows share one source path, since only adb.exe and the jar are needed on Windows;
   - a restart is a socket-level event that PhoneCam controls.
2. **Persistent output pipeline.** PhoneCam keeps one output that stays open from `start` to `stop`
   with a fixed format (I420, 1280x720, 30/1 by default). It never closes while the daemon runs.
   Decoders come and go behind it. A *frame pump* sends either the live frame, the last frame
   repeated (hold), or a rendered card (Reconnecting / Paused / Waiting). Meet never sees the
   camera disappear.
3. **Linux media = in-process GStreamer through PyGObject**, in two isolated pipelines:
   - decode: `appsrc(h264) -> h264parse -> decoder -> scale -> appsink`;
   - output: `appsrc(raw) -> tee -> v4l2sink /dev/video10`, plus an shm preview.

   Decoded frames cross Python only as `Gst.Buffer` references, with no pixel copies.
   An error in the decode pipeline can never take down the output.
4. **Windows media = PyAV (bundled FFmpeg) for decoding + pyvirtualcam with the OBS Virtual Camera
   backend**. Unity Capture is an alternative backend. The reasons are in §6.
5. **Adaptive quality ladder.** Changes are applied by restarting the session. They are invisible
   because of point 2. Hysteresis applies: step down after 2 bad 5-second windows; step up only
   after 60 s clean, with backoff.
   Battery and thermal limits cap the ladder; they never raise it.
6. **Control API v2** at `/v2/*`. `/status` and `/set` stay as v1 aliases, so old apps keep working.
   A built-in web UI is served at `/`; on Windows it replaces GTK.
7. **Fallback path:** `source=legacy` keeps today's scrcpy-client to `/dev/video11` route, read
   by `v4l2src` into the same decode appsink slot. Use it if the server protocol breaks on a future
   scrcpy version.

## 2. Target architecture

```
 PHONE (Android 15)                          DESKTOP (phonecam daemon, one Python process)
 ┌───────────────────────────┐   adb USB     ┌───────────────────────────────────────────────────┐
 │ scrcpy-server.jar         │──or Wi-Fi────▶│ adb.Transports  (usb + warm wifi standby)         │
 │ camera->MediaCodec H.264  │  tcp fwd      │ ServerSession: push jar, forward, launch, read    │
 │ priority=0,latency=0      │               │   packets {pts,key,config,data} -> Metrics        │
 │                           │               │          │                                         │
 │ PhoneCam Remote app ◀─────┼──adb reverse──┤ Decoder (gst: appsrc!h264parse!dec!scale!appsink) │
 │  (HTTP 127.0.0.1:7748)    │   :7748       │          │ Gst.Buffer refs (no copy)                │
 └───────────────────────────┘               │ FramePump: live | hold | card(text)  ◀─ state      │
          ▲  dumpsys battery/thermal (15 s)  │          │ fixed caps I420 1280x720 30/1           │
          └──────────────────────────────────│ Output (persistent): appsrc!tee─▶v4l2sink video10 │
                                             │                              └─▶shmsink preview   │
                                             │ Supervisor: failover, adaptive, thermal, health    │
                                             │ Control HTTP 127.0.0.1:7748 (/v2, web UI, v1)      │
                                             └───────────────────────────────────────────────────┘
                    GTK GUI (Linux) / browser UI (Windows) / phone app ── all talk to /v2
 Windows: Decoder = PyAV (av.CodecContext h264), Output = pyvirtualcam(OBS backend, NV12).
```

### 2.1 File layout

```
phonecam                     thin CLI shim: sys.path.insert(<install dir>); from phonecam_core.cli import main
phonecam-gui                 GTK GUI, Linux only; uses phonecam_core.client (HTTP) + config, not the script
phonecam_core/
  __init__.py                VERSION = "2.0.0"
  osdeps.py                  per-OS paths: config/runtime dirs, adb/scrcpy-server lookup, IS_WINDOWS
  config.py                  DEFAULTS, load/save, validate(), LADDER
  adb.py                     run adb, list devices, mdns, connect, phone identity, reverse/forward
  transports.py              USB/Wi-Fi pairing, warm standby, choose()
  server_session.py          scrcpy-server launch + stream reader; parse_header()/iter_packets() are pure
  legacy_source.py           Linux only: scrcpy client -> /dev/video11 -> v4l2src (fallback)
  media/__init__.py          get_backend(): "gst" on Linux, "av" on Windows; lazy imports
  media/gst_backend.py       GstDecoder, GstOutput, render_card(); imports gi only inside
  media/av_backend.py        AvDecoder, VcamOutput, render_card(); imports av/pyvirtualcam/numpy lazily
  pump.py                    FramePump (backend-agnostic: it only calls output.push(frame))
  metrics.py                 StreamMetrics: sliding windows, p50/p95, stalls, fps in/out (pure)
  adaptive.py                AdaptiveController (pure; clock injected)
  phoneinfo.py               parse_battery(), parse_thermal() (pure) + PhoneInfoPoller
  health.py                  HealthMonitor -> status/reasons (pure)
  supervisor.py              the state machine (§3) that wires everything
  control.py                 HTTP server: v2 + v1 aliases + static web UI + Host check
  web/index.html             single-file web UI (vanilla JS, polls /v2/status every 1 s)
  fake.py                    FakePhone: TCP server speaking the scrcpy framing from videotestsrc!x264enc
  cli.py                     argparse: start|toggle|stop|status|cameras|selftest
install.sh / install.ps1     Linux / Windows installers
tests/                       unittest; see §8
```

The GUI currently loads the `phonecam` script under the module name `phonecam_core`. Remove
that, because it would clash with the new package. `install.sh` copies `phonecam_core/` to
`~/.local/share/phonecam/` and the two shims to `~/.local/bin`.

## 3. Source session + persistent output + failover

### 3.1 scrcpy-server protocol (scrcpy 5.0.1; the server rejects a version mismatch)

The server version is read from `scrcpy --version`, falling back to the constant `5.0.1`.
On Windows the same zip ships `scrcpy-server`.

```
scid = random 31-bit int, formatted %08x
adb -s S push <jar> /data/local/tmp/phonecam-server.jar     # skip if remote size and sha match (cache in config)
adb -s S forward tcp:0 localabstract:scrcpy_<scid>          # stdout = local port
adb -s S shell CLASSPATH=/data/local/tmp/phonecam-server.jar app_process / \
    com.genymobile.scrcpy.Server 5.0.1 scid=<scid> log_level=info tunnel_forward=true \
    audio=false control=false cleanup=true send_device_meta=false \
    video_source=camera camera_id=<id> camera_size=<WxH> camera_fps=<fps> \
    video_codec=h264 video_bit_rate=<bps> video_codec_options=priority=0,latency=0
```

- Connect to `127.0.0.1:<port>`, retrying every 100 ms for up to 5 s. adb forward accepts the
  connection before the server listens, so the *dummy byte* (1 byte, value 0) is what confirms
  a live server. An EOF before it means "not ready, retry".
- Codec meta is 12 bytes: `u32 codec_id` (must be `0x68323634` = "h264"), `u32 width`, `u32 height`,
  all big-endian.
- Each packet has a 12-byte header: `u64 pts_flags` (bit 63 = config, bit 62 = key frame, low
  62 bits = PTS in µs), then `u32 size`, then an Annex-B payload. Push config packets as their own
  buffers; h264parse merges them.
- `forward --remove tcp:<port>` when the session ends. Kill the adb shell process
  (`terminate()`, then `kill()` after 1 s).
- Session start failure, such as `camera in use` while the previous server still holds the
  camera: retry at 300 ms, 600 ms and 1.2 s, up to 5 s in total, then fall to `reconnecting`.
  Write the shell's stderr to the log.

### 3.2 Persistent output (the key mechanism)

- `Output.open(w, h, fps)` runs once, at daemon start. The format comes from config
  `output_res` (`720p` default, or `1080p`) and `output_fps` (30). It is **never** renegotiated
  while running. If the user changes `output_res`, the response is
  `"applies_after": "restart"`, and the change takes effect on the next `phonecam start`.
- Linux output pipeline (`Gst.parse_launch`, set to PLAYING at once):
  ```
  appsrc name=out is-live=true format=time do-timestamp=true block=false max-buffers=2 leaky-type=downstream
      caps=video/x-raw,format=I420,width=1280,height=720,framerate=30/1,pixel-aspect-ratio=1/1
  ! tee name=t
    t. ! queue max-size-buffers=1 leaky=downstream ! v4l2sink device=/dev/video10 sync=false
    t. ! queue max-size-buffers=1 leaky=downstream ! videoconvertscale ! video/x-raw,format=I420,width=640,height=360
       ! shmsink socket-path=$XDG_RUNTIME_DIR/phonecam/preview.sock wait-for-connection=false sync=false shm-size=8000000
  ```
  - The output pipeline must exist before any decoder.
  - It must push one card frame right away, so that `exclusive_caps=1` advertises the device as
    a capture device as soon as PhoneCam starts.
  - Watch the bus from the supervisor thread with `bus.timed_pop_filtered(200ms, ERROR|EOS)`.
    On an output error, rebuild the output. This is the only case where Meet may see a blip;
    log it as `output_restarts`.
- Linux decode pipeline, rebuilt for every session:
  ```
  appsrc name=src is-live=true format=time do-timestamp=true caps=video/x-h264,stream-format=byte-stream,alignment=au
  ! h264parse ! {DEC} ! video/x-raw,format=I420,width=W,height=H,pixel-aspect-ratio=1/1
  ! appsink name=sink sync=false max-buffers=1 drop=true emit-signals=true
  ```
  `{DEC}` is chosen by `decoder=auto|va|sw`:
  - `va` = `vah264dec ! vapostproc add-borders=true`
  - `sw` = `avdec_h264 thread-type=slice max-threads=2 ! videoconvertscale add-borders=true`.
    Frame threading adds frames of delay; slice threading does not.
  - `auto` tries `va` first. If it errors or gives no frame within 3 s of the first key frame,
    `va` is marked bad for the process lifetime and `sw` is used. The GPU here is an old AMD
    HAINAN, so VA support is uncertain.
- `new-sample` callback: `buf = sample.get_buffer()`, then `pump.on_live(buf)`.
- Windows equivalent:
  - `av.CodecContext.create("h264","r")` with `ctx.flags |= LOW_DELAY` and `thread_type="SLICE"`;
  - `frame.reformat(width, height, format="nv12")` followed by `to_ndarray()`;
  - `pyvirtualcam.Camera(w, h, fps, fmt=PixelFormat.NV12, backend="obs")`, kept open for the
    whole run.

### 3.3 FramePump (pump.py, pure logic plus one thread)

The pump has these states: `LIVE`, `HOLD`, `CARD(text)`.

- `on_live(frame)`: store it as `last`, push it immediately (no pacing, lowest latency), and set
  `last_live_t`.
- A tick thread wakes every 50 ms and checks `age = now - last_push_t`:
  - `age > 250 ms` and the live source is believed up, or the source is in failover: **HOLD**.
    Repeat `last` at 10 fps; that is enough for Chrome and costs almost nothing.
  - No live frame for more than **3 s**, or the supervisor is in `waiting` or `stopped_source`:
    **CARD**. Push the pre-rendered card for the current reason at 5 fps.
  - `paused`: show the "Paused" card immediately and **never** the last frame, for privacy.
- Cards are rendered once per (text, size) and cached:
  - Linux: `videotestsrc pattern=solid-color foreground-color=0xff1f2023 num-buffers=1 !
    textoverlay text=... font-desc="Sans 28" valignment=center halignment=center !
    video/x-raw,format=I420,width=W,height=H ! appsink`.
  - Windows: a numpy fill. Text is optional, a plain colour with a centred bar is acceptable.
- Every repeated push uses `buf.copy()` (a shallow copy that shares memory) so that appsrc can
  restamp it.

### 3.4 Transports and failover (transports.py, supervisor.py)

- **Phone identity**: `adb -s S shell getprop ro.serialno`, cached for each adb serial. A USB
  serial and an `ip:port` or `adb-<serialno>-*._adb-tls-connect` serial that share the same
  serialno are the same phone.
- **Warm standby**: while streaming over USB, a background thread runs every 10 s. When it finds
  no Wi-Fi transport for the phone, it runs `adb connect <cfg.wifi>` and the mDNS candidates.
  This keeps a Wi-Fi transport already in `device` state, so failover does not have to wait for
  `adb connect` (2–5 s).
  - Wireless debugging must be on. Pairing is a one-time manual step, documented in the README.
  - Optional fallback when wireless debugging is off: `adb tcpip 5555` while on USB. This is
    config `wifi_tcpip_fallback=false` by default because it restarts adbd.
- **Failure detection** (any one of these ends the session):
  - the socket gets EOF or an error (USB unplug: under 100 ms);
  - no packet for **2.0 s** while not paused (Wi-Fi death);
  - the decoder produces no frame for 3 s while packets are arriving;
  - the adb shell process exits.
- **Failover sequence**:
  1. The pump switches to HOLD.
  2. `adb devices` is read.
  3. The best transport is chosen: USB first, else Wi-Fi.
  4. A new session starts with the **current ladder level**. For a USB to Wi-Fi move this is
     capped at L2 (§4).
  5. After 3 s the pump shows the "Reconnecting…" card. The target gap is 1.5–3 s on warm Wi-Fi,
     measured with `/v2/status.health.last_gap_ms`.
- **Switch back to USB**: when USB reappears during a Wi-Fi session and has been stable for 3 s,
  restart on USB. Config `prefer_usb=true`. The switch costs one ~1 s hold.
- **Settings changes** go through the same restart path: stop the session, HOLD, start a new
  session. The camera cannot be opened twice, so there is no make-before-break.
- Restarts are serialised by one supervisor lock and a generation counter. A packet or frame
  from an old generation is dropped.
- **Pause** does not stop the session if it was resumed within 20 s; frames are simply dropped
  at the pump. After 20 s the session is stopped to save the phone's battery and camera.
  Resuming restarts the session.

## 4. Adaptive, thermal and health policies

### 4.1 Ladder (config.LADDER, index 0 = best)

| L | size | fps | bitrate | used as |
|---|------|-----|---------|---------|
| 0 | 1920x1080 | 30 | 8M | USB default |
| 1 | 1920x1080 | 30 | 6M | |
| 2 | 1280x720 | 30 | 4M | Wi-Fi default / Wi-Fi start cap |
| 3 | 1280x720 | 24 | 3M | |
| 4 | 1280x720 | 15 | 2M | floor |

- fps is clamped by `pick_fps()` to the camera's list. For example, camera 1 has {15,24,29}, so
  30 becomes 29.
- When `adaptive=false`, the user's manual `res`/`fps`/`bitrate` are used and caps still apply
  (they only lower).
- A manual setting with `adaptive=true` sets the *ceiling* level.

### 4.2 Metrics (metrics.py; 5-second windows, ring buffer of the last 12)

Per packet, record `arrival_mono` and `pts_s`. Per decoded frame, record `out_mono`.

- `delay_i = arrival_mono - pts_s`. `baseline` = the minimum `delay_i` over the last 10 s, and
  `excess_i = delay_i - baseline`. The window value is `latency_ms_p95` = p95 of `excess`. This
  is the network and queue delay on top of the best case.
- `stalls` = arrival gaps over 250 ms, counted only when the device PTS gap of the same packet
  is under 150 ms. A camera that is slow because of low light is therefore not treated as a
  network stall.
- `fps_src` = 1 / median device-PTS delta (what the camera produces).
- `fps_in` = packets per second.
- `fps_out` = live frames pushed per second.
- `drop_ratio` = 1 - fps_out / fps_src.
- `decode_ms_p95` = time from push into appsrc to appsink, matched by PTS through a dict.
- `glass_to_glass` cannot be measured. Label it in the UIs as "network delay (est.)".

### 4.3 Adaptive controller (adaptive.py, pure, `now` injected)

- A window is **bad** if `latency_ms_p95 > 150` OR `stalls >= 3` OR `drop_ratio > 0.25` OR
  `decode_ms_p95 > 60`.
- A window is **clean** if `latency_ms_p95 < 60` AND `stalls == 0` AND `drop_ratio < 0.05`.
- **Step down** one level after 2 consecutive bad windows. Jump two levels if `latency_ms_p95 > 400`.
- **Step up** one level only when all of these hold:
  - 12 consecutive clean windows (60 s);
  - at least `up_holdoff` since the last change;
  - the level is still below the cap.

  `up_holdoff` starts at 60 s and doubles after every down step that comes within 120 s of an up
  step (flap), up to 600 s. It resets to 60 s after 10 min without a down step.
- Never more than one restart per 20 s from any automatic cause.
- The first 2 windows after a restart are ignored (warm-up).
- `decision()` returns `(new_level|None, reason)`. The supervisor performs the restart.

### 4.4 Phone battery/thermal (phoneinfo.py, polled every 15 s over the current transport; 30 s on battery < 20 %)

- `dumpsys battery`: parse `level:`, `temperature:` (tenths of °C), `status:` (2 = charging,
  5 = full), and `AC powered:` / `USB powered:`.
- `dumpsys thermalservice`: parse `Thermal Status: N` (0 NONE … 6 SHUTDOWN). Also take the max
  of `Temperature{mValue=X, mType=0|3, …}` for the CPU/skin readings if present. Parsers must
  tolerate missing lines, so that LineageOS variants do not break them.
- Caps are a **maximum quality**, applied as `level = max(adaptive_level, cap)`:

| condition | cap | UI badge |
|---|---|---|
| thermal ≥ 2 (MODERATE) or battery temp ≥ 42 °C | L2 | "Warm" |
| thermal ≥ 3 (SEVERE) or temp ≥ 45 °C | L4 | "Hot – reduced quality" |
| thermal ≥ 4 (CRITICAL) or temp ≥ 48 °C | L4 + notify "Phone overheating, consider pausing" | "Overheating" |
| level ≤ 20 % and not charging | L3 | "Battery low" |
| level ≤ 10 % and not charging | L4 + notify once | "Battery critical" |

- **Release a cap** only after the condition has been clear for 120 s, with temperature at least
  3 °C below the trigger (hysteresis).
- A cap change follows the 20 s restart limit, except a move to a *higher* cap
  (SEVERE/CRITICAL), which restarts immediately.

### 4.5 Health (health.py) → `health.status`

- `down`: no transport or no session.
- `reconnecting`: a session is starting or failing over.
- `stalled`: link up but no live frame for more than 1 s. This includes "frozen": packets keep
  arriving but the decoder output does not advance, or the device PTS does not advance.
- `degraded`: the last window was bad, or `fps_src < 0.6 x target` (reason `low_light`, a hint:
  "add light or lower fps"), or there was a thermal or battery cap.
- `ok`: none of the above.
- `reasons[]` holds machine codes: `usb_lost`, `wifi_stalls`, `high_latency`, `decoder_drops`,
  `low_light`, `thermal`, `battery_low`, `camera_busy`, `frozen`, `output_error`.
- Also keep `events[]`: the last 20 `{t, code, msg}`. The UIs show them as a log.

## 5. Control API v2 (control.py)

- The server binds `127.0.0.1:7748` only.
- **Reject** any request whose `Host` header is not `127.0.0.1:7748` or `localhost:7748` (403).
  This stops DNS rebinding from web pages.
- POST requests must have `Content-Type: application/json`. That forces a CORS preflight, and
  no CORS headers are sent.
- Request bodies are capped at 4 KiB.

| method/path | body / result |
|---|---|
| `GET /v2/status` | full status (below) |
| `POST /v2/set` | any of `camera, res, fps, bitrate, adaptive(bool), prefer_usb(bool), output_res, decoder` → `{ok, status, applies_after: "now"|"restart"}`; 400 `{error, field}` |
| `POST /v2/action` | `{"action": "pause"|"resume"|"restart"|"use_usb"|"use_wifi"|"quit"}` |
| `GET /` | web UI (`web/index.html`) |
| `GET /status`, `POST /set` | v1 aliases: same shape as today plus extra fields; keep `paused` in `/set` |
| `POST /v2/debug/fault` | **only with `--source fake`**: `{"kind": "drop_link"|"stall", "ms": 1500}` |

`/v2/status`:
```json
{"api":2,"version":"2.0.0","state":"streaming|waiting|reconnecting|paused|starting|stopping",
 "transport":{"kind":"usb|wifi|null","serial":"…","standby_wifi":"192.168.1.5:37xxx|null"},
 "settings":{"camera":"0","res":"1080p","fps":30,"bitrate":"8M","adaptive":true,"prefer_usb":true,
             "output_res":"720p","decoder":"auto"},
 "stream":{"level":0,"cap":2,"cap_reason":"thermal","size":"1920x1080","fps_target":30,
           "bitrate":"8M","decoder":"vah264dec|avdec_h264|pyav","since_s":123.4},
 "output":{"device":"/dev/video10","size":"1280x720","fps":30,"frame_source":"live|hold|card",
           "card":"Reconnecting…|null","restarts":0},
 "health":{"status":"ok|degraded|stalled|reconnecting|down","reasons":["low_light"],
           "fps_src":24.1,"fps_out":23.9,"latency_ms_p50":18,"latency_ms_p95":64,"stalls_5s":0,
           "decode_ms_p95":7,"last_gap_ms":1840,"session_restarts":3,"events":[{"t":0,"code":"usb_lost","msg":"…"}]},
 "phone":{"battery_pct":81,"charging":true,"battery_temp_c":34.2,"thermal_status":0,
          "thermal_label":"none","age_s":4},
 "cameras":[{"id":"0","facing":"back","size":"4000x3000","fps":[15,21,24,30],"label":"Back 1 (12 MP)"}],
 "via":"USB","paused":false,"preview":true}
```
`via`, `paused`, `preview` and top-level `camera`/`res`/`fps`/`bitrate` are kept for v1 clients.

## 6. Windows plan

**Virtual camera choice (updated 2026-12):** pyvirtualcam with the `unitycapture` backend and the
Unity Capture filter (MIT) bundled in the zip, registered once with
`regsvr32 /s /i:UnityCaptureName=PhoneCam` (elevated; `phonecam_core/winvcam.py`, pinned commit and
SHA256 in `packaging/versions.env`). `vcam_backend=auto` falls back to OBS Virtual Camera. The text
below is the original OBS-only design.

Original: pyvirtualcam with the `obs` backend.
- It is the only Rust-free, C++-build-free option that is pip-installable and has maintained
  Windows wheels.
- OBS Studio (30+) installs and registers the "OBS Virtual Camera" DirectShow filter, which
  Chrome/Meet, Zoom and Teams list.
- The `unitycapture` backend also works if the user registers Unity Capture. Expose it as
  `vcam_backend=obs|unitycapture`.

Rejected options:
- **softcam** needs building or registering a C++ DLL.
- **MFCreateVirtualCamera** is Windows 11 only and requires a COM media-source DLL. It cannot be
  done from ctypes alone.
- **Writing a DirectShow filter** means C++, out of scope.

Known limits:
- The OBS camera shows the OBS name.
- It goes to a placeholder image when nobody writes. That is why the pump must keep writing.

**Decoding:** PyAV (`pip install av`). It bundles FFmpeg; optionally use `hwaccel="d3d11va"`
later.

**Packages:** `av`, `pyvirtualcam`, `numpy`, in a venv at `%LOCALAPPDATA%\PhoneCam\venv`.

**adb + server:** download `scrcpy-win64-v5.0.1.zip` from the official GitHub release, verify it
against `SHA256SUMS.txt`, and extract it to `%LOCALAPPDATA%\PhoneCam\scrcpy\`. It provides
`adb.exe` and `scrcpy-server`. `osdeps.py` finds them there before `PATH`.

**Platform guards:**
- `fcntl`, v4l2 ioctls, `signal.SIGTERM` handling, `start_new_session` and `notify-send` are Linux-only.
- On Windows:
  - `stop` = `POST /v2/action quit`, then `TerminateProcess` after 5 s;
  - `toggle` uses `creationflags=DETACHED_PROCESS|CREATE_NEW_PROCESS_GROUP`;
  - notifications are logged only.
- `adb`/subprocess calls on Windows use `creationflags=CREATE_NO_WINDOW`.

**install.ps1:**
1. Check for Python 3.12+ (`py -3`).
2. Create the venv and run `pip install av pyvirtualcam numpy`.
3. Download, verify and unzip scrcpy.
4. Copy `phonecam_core\` and `phonecam` to `%LOCALAPPDATA%\PhoneCam\app`.
5. Create a Start Menu shortcut to `pythonw.exe -m phonecam_core.cli start --open-ui`, which
   opens `http://127.0.0.1:7748/`.
6. Warn if OBS is not installed (check `HKLM\SOFTWARE\Classes\CLSID\{A3FCE0F5-3493-419F-958A-ABA1250EC20B}`,
   the OBS Virtual Camera CLSID; the coder should verify it).

**Verification here (Linux):**
- `python3 -m compileall phonecam_core`.
- `tests/test_windows_guards.py`:
  - patches `osdeps.IS_WINDOWS=True` and `sys.modules` with stub `av`/`pyvirtualcam`/`numpy`;
  - imports every module;
  - runs `av_backend` against the stubs;
  - asserts that no Linux-only module is imported at import time.
- `install.ps1` syntax: `pwsh -NoProfile -Command "[ScriptBlock]::Create((Get-Content -Raw install.ps1))"`,
  if `pwsh` is available. Otherwise review it.
- **Strong optional cross-check:** pyvirtualcam has a v4l2loopback backend on Linux, so the
  Windows media path can be run end to end here:
  ```
  python3 -m venv ~/.cache/phonecam-venv
  ~/.cache/phonecam-venv/bin/pip install av pyvirtualcam numpy
  PHONECAM_MEDIA=av PHONECAM_VCAM_DEVICE=/dev/video11 .../bin/python -m phonecam_core.cli start --source fake
  ```
  Verify with `gst-launch-1.0 v4l2src device=/dev/video11 num-buffers=60 ! fakesink`.

## 7. Android app (UI + icons)

- **Build**: extend `android/build.sh`:
  ```
  aapt2 compile --dir res -o build/res.zip
  aapt2 link -o build/base.apk -I android.jar --manifest AndroidManifest.xml -R build/res.zip --auto-add-overlay --min-sdk-version 26 --target-sdk-version 34
  ```
- **Do not generate or compile `R.java`.** It contains nested classes (`R.drawable`), and d8 34
  with javac 21 crashes on those. Look resources up with
  `getResources().getIdentifier(name, "drawable", getPackageName())`, cached in a
  `HashMap<String,Integer>`. Keep the code free of inner and anonymous classes, and keep the UI
  built in code.
- **Resources** (`android/res/`):
  - `mipmap-anydpi-v26/ic_launcher.xml`: `<adaptive-icon>`, with background `@color/ic_launcher_bg`
    (#1B6EF3), foreground `@drawable/ic_launcher_fg`, monochrome `@drawable/ic_launcher_mono`
    (for Android 13+ themed icons).
  - Foreground: a 108dp viewport with art inside the 66dp safe zone. It shows a white rounded
    phone outline with a camera lens circle and a small "live" dot (#34C759) at the top right.
  - Manifest: `android:icon="@mipmap/ic_launcher"` `android:roundIcon="@mipmap/ic_launcher"`.
  - `drawable/` holds 24dp vectors (Material Symbols style, stroke-free paths, `android:tint="?android:attr/colorControlNormal"`):
    `ic_switch_camera, ic_pause, ic_play, ic_usb, ic_wifi, ic_battery, ic_thermo, ic_speed, ic_health, ic_hd, ic_tune, ic_link_off`.
  - `values/colors.xml`, `values/strings.xml`.
  - Theme: `@android:style/Theme.Material.NoActionBar`, plus a dark surface #121316. On API 31+,
    take the accent from `android.R.color.system_accent1_400` (dynamic colour).
- **Screen layout** (one scrolling column, rounded cards with 16dp radius, made with `GradientDrawable`):
  1. **Header card**: big status chip (Live / Holding / Reconnecting / Paused / Not connected)
     coloured by `health.status`; the transport icon with "USB" or "Wi-Fi"; uptime.
  2. **Primary actions**: a large round Pause/Resume button (72dp) and a Switch camera button,
     each with a vector icon and label. Minimum touch target 48dp.
  3. **Link & health card**:
     - network delay p95, fps (src→out), stalls and level (e.g. "1080p · 30 · 8 Mbps");
     - a 60-point sparkline of `latency_ms_p95`, drawn by a custom `View` subclass at top level
       (a separate top-level class file is fine; avoid inner classes);
     - the reasons, shown as human text.
  4. **Phone card**: battery %, with a charging bolt and temperature, and a thermal badge.
     Shows the cap reason, e.g. "Quality limited: phone warm".
  5. **Quality card**: an Auto (adaptive) toggle. When it is off, show segmented 720p/1080p,
     15/24/30 and bitrate controls.
  6. **Events**: the last 5 events in small text.
- Poll `/v2/status` every 1 s while resumed. Fall back to `/status` if the server answers 404
  (old desktop).
- When the laptop is unreachable, show an empty state with `ic_link_off` and the hint text.
- Content descriptions on all icon buttons; text contrast ≥ 4.5:1.

## 8. Work split

### CODER (desktop core, Windows, features)

1. Create `phonecam_core/` per §2.1 and move the existing logic out of `phonecam`: config,
   validate, adb helpers, camera query and pid handling. `phonecam` becomes a shim. The CLI
   keeps the same commands and flags, and adds `--source server|legacy|fake`.
2. `server_session.py`: launch, connect, and the pure `parse_codec_meta(bytes)` and
   `PacketReader` (a stream to `Packet` iterator over any file-like object).
3. `media/gst_backend.py`: GstOutput, GstDecoder with va→sw fallback, and the card renderer.
   `pump.py`.
4. `supervisor.py`: transports, warm standby, failover, the restart generation counter, pause
   semantics.
5. `metrics.py`, `adaptive.py`, `phoneinfo.py`, `health.py`. All pure, with injected clocks.
6. `control.py` v2 with the Host check and v1 aliases. `web/index.html`, a minimal one; UI/UX
   polishes it.
7. `fake.py`: `FakePhone(port, w, h, fps, bitrate)` with the pipeline
   `videotestsrc is-live=true pattern=ball ! video/x-raw,width,height,framerate ! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=30 bitrate=<kbps> ! h264parse config-interval=-1 ! video/x-h264,stream-format=byte-stream,alignment=au ! appsink`.
   - It writes the dummy byte, codec meta and framed packets (PTS from the buffer PTS) to a TCP
     client.
   - It supports faults: `drop_link()`, `stall(ms)`, `slow_camera(fps)`.
   - `--source fake` uses FakePhone in place of adb, which makes the full daemon runnable with
     no phone.
8. `media/av_backend.py`, `osdeps.py` Windows paths, `install.ps1`, Windows guards.
9. `install.sh`: install the package dir, check for and install the `python3-gi`
   `gir1.2-gst-plugins-base-1.0` `gstreamer1.0-libav` `gstreamer1.0-plugins-good` packages, and
   keep the `modprobe` config. `devices=2` stays, because `/dev/video11` is used by legacy
   mode and tests.
10. `phonecam selftest`: checks for adb, the server jar, the GStreamer elements, `/dev/video10`,
    and whether the port is free. It prints a table.

### UI/UX + TESTING

1. Android app per §7: res/, build.sh, icons, cards, sparkline. `bash android/build.sh` must succeed.
2. GTK GUI polish:
   - show `health.status` as a coloured pill, the transport, network delay, the level/cap
     reason, phone battery/temp/thermal, and an events expander;
   - an "Auto quality" switch;
   - manual combos are disabled while it is on;
   - remove the `SourceFileLoader` hack.
3. Polish `web/index.html`, which is the Windows UI. Use no external assets, and only
   same-origin fetch.
4. Tests, all runnable here with `python3 -m unittest discover -s tests -v`, no phone and no network:
   - `test_stream_parse.py`: header bits, config/key flags, packets split across reads, truncated stream → clean EOF.
   - `test_phoneinfo.py`: parsers on fixture text in `tests/fixtures/` (dumpsys battery, thermalservice
     from AOSP 15 and LineageOS shapes, plus empty and garbage inputs).
   - `test_adaptive.py`: a scripted metric timeline. Check: 2 bad windows → down; 1 bad → no change; 60 s clean →
     up; flap → holdoff doubles; caps override; 20 s restart limit; warm-up windows ignored.
   - `test_metrics.py`: synthetic arrivals with bursts (200 ms stalls). A low-light PTS spacing is not
     counted as a stall; p95 is correct.
   - `test_control.py`: start the server on an ephemeral port with a fake supervisor. Check v1 + v2
     shapes, validation errors, bad Host → 403, missing Content-Type → 415, body > 4 KiB → 413.
   - `test_pump.py`: a fake output with a fake clock. Check LIVE→HOLD after 250 ms, CARD after 3 s, pause never
     repeats a live frame, and generation filtering.
   - `test_gst_pipeline.py` (skipped if `gi`/`x264enc` is missing): FakePhone → GstDecoder (sw) →
     GstOutput with `v4l2sink` replaced by `appsink` (constructor arg `sink="appsink"`).
     - Assert that output caps stay constant across `drop_link()` + reconnect.
     - Assert that frames keep flowing during the gap (hold/card count > 0).
     - Assert that the gap is under 3 s.
   - `test_windows_guards.py` per §6.
   - `test_integration_v4l2.py` (opt-in `PHONECAM_IT=1`): daemon `--source fake --device /dev/video11`.
     It reads with `v4l2src` for 2 s, triggers `/v2/debug/fault drop_link`, and checks that the
     reader never gets an error and that the device stays a capture device.
5. A manual test script, `docs/MANUAL_TEST.md`, which the user runs with a real phone:
   - an unplug during a Meet test call;
   - a settings change during the call;
   - toggling Wi-Fi;
   - a phone heat test.

### REVIEW checklist

- [ ] `/dev/video10` is opened exactly once per daemon run. No code path closes the output on
      session failure, pause or settings change.
- [ ] The output caps are constant. Every decoder path ends in a capsfilter that matches the output.
- [ ] No pixel copies in Python on Linux (Gst.Buffer refs only). On Windows, one reformat per frame.
- [ ] Decoder errors are contained. The bus is watched for both pipelines. The decoder fallback works.
- [ ] Generation counter: no stale frames after a restart. No deadlock between the pump,
      supervisor and HTTP threads; the lock order is documented.
- [ ] Restart rate limit, hysteresis and caps match §4 exactly. The pure modules have no I/O.
- [ ] Pause never shows a stale frame. The privacy card shows immediately.
- [ ] Control server: loopback only, Host check, size limit, JSON content type, no CORS headers.
      The fault endpoint is only active under `--source fake`.
- [ ] Every subprocess has a timeout or is reaped. `adb forward --remove` runs on every exit
      path. No zombie adb shells.
- [ ] Windows: no import-time Linux modules, `CREATE_NO_WINDOW`, paths through `osdeps`,
      `install.ps1` verifies SHA256.
- [ ] Android: no inner or anonymous classes, no R references, `build.sh` succeeds, icons pass
      the adaptive safe zone, contrast is OK.
- [ ] v1 `/status` and `/set` stay compatible. The config migration keeps the user's settings.
- [ ] Tests pass on this machine without a phone. No test touches `/dev/video10`.

## 9. Risks

- **scrcpy-server protocol drift.** The server requires an exact version match. Pin 5.0.1,
  check the jar's version at start, and keep `--source legacy` as the escape hatch.
- **The camera is still held by the dying server** after a USB yank. The retry/backoff in §3.1
  handles it. If it persists, run `adb shell pkill -f scrcpy` on the new transport before
  launching (guarded by scid).
- **Wi-Fi bursts and stalls of about 200 ms are physical.** HOLD hides them visually, but
  latency adaptation must not over-react. The 250 ms stall threshold and the 2-window rule are
  chosen for that.
- **VA-API on the old HAINAN GPU** may be missing or slow, which is why the automatic fallback to
  `avdec_h264` exists. Measure `decode_ms_p95` for both.
- **Chrome and `exclusive_caps`**: the output must push a frame before Meet enumerates the
  device. Restarting the output (only on an output error) can still drop the camera.
- **OBS Virtual Camera on Windows** requires OBS to be installed, and the device name is "OBS
  Virtual Camera". This cannot be tested here; review it, and use the pyvirtualcam-on-Linux
  cross-check.
- **Battery temperature lags the SoC temperature.** Prefer the thermal status when present.
- **PyGObject threading**: appsink callbacks run on streaming threads. Keep them short, with no
  locks held during `push-buffer`.

## 10. Extra ideas (ranked by value/effort)

1. **High / low effort.** Web UI at `/`. It doubles as the Windows UI and as a remote UI on the
   phone browser through adb reverse.
2. **High / low.** "Privacy card on pause" with a custom image (`~/.config/phonecam/pause.png`,
   decoded once with `pngdec`).
3. **High / medium.** Auto-pause when the phone screen is face-down or the proximity sensor is
   covered. This needs the app and a sensor event that POSTs to `/v2/action`.
4. **Medium / low.** `phonecam doctor`: checks whether a Meet tab holds `/dev/video10`
   (`fuser`), adb pairing, the mDNS state and the decoder benchmark.
5. **Medium / low.** Mirror and rotate options in the decode pipeline (`videoflip`), plus
   digital zoom/crop (`videocrop`). They are free in GStreamer.
6. **Medium / medium.** Exposure, torch and focus. scrcpy 5 has no camera controls, so this
   needs a custom server, which is out of scope. Note it for later.
7. **Medium / medium.** H.265 when the phone encoder supports it: `video_codec=h265`, with
   `vah265dec`/`avdec_h265`. That gives half the bitrate on Wi-Fi.
8. **Low / low.** systemd user unit (`phonecam.service`) plus a GNOME quick-settings toggle
   through the existing `.desktop` action.
9. **Low / medium.** Recording a local copy (`tee ! x264enc ! mp4mux`) on demand.

# PhoneCam Wi-Fi app mode: design

Status: design for implementation. Audience: CODER (Sonnet), REVIEWER.
Scope: the PhoneCam Android app captures the camera itself and streams H.264 over Wi-Fi, with no
Developer options, Wireless debugging or adb pairing. USB through adb + scrcpy-server stays as it
is. Failover between USB and Wi-Fi keeps the persistent virtual camera described in DESIGN.md §3.2.

## 1. Key decisions

1. **One APK.** The existing `com.phonecam.remote` app gains a camera foreground service. No second
   app, no library, same `android/build.sh`.
2. **The phone is the TCP server; the desktop dials out.** The phone listens on TCP **47481**.
   Outbound connections from the desktop do not trigger firewall prompts on Linux or Windows.
3. **Discovery = UDP on port 47480.** The phone broadcasts a beacon every 2 s and answers probes.
   The desktop broadcasts a probe every 3 s and also probes remembered or manual addresses by
   unicast. The desktop needs only the stdlib. mDNS is not in v1 (see §3.3).
4. **Security = TLS + pinned phone certificate + HMAC with a shared secret.** The phone holds an
   EC P-256 key in AndroidKeyStore with a self-signed certificate. Pairing pins that certificate's
   SHA-256 and derives a 32-byte secret. A 6-digit code shown on the phone and typed on the desktop
   authenticates the exchange (commitment-based SAS, §4). Every session runs over TLS. Both sides
   prove the secret with HMAC. Python `ssl` and Android Conscrypt give hardware AES-GCM at no extra
   dependency.
5. **Wire format reuses the scrcpy packet.** A video frame carries the same `u64 pts_flags`
   (config bit 63, key bit 62, PTS µs) as `server_session.build_packet`. `AppSession.packets()`
   yields the same `server_session.Packet`. Decoder, pump, metrics, adaptive, health and
   supervisor need no changes to how they consume packets.
6. **New transport kind `"app"`.** Its serial is `app:<device_id>`. A composite source and backend
   route on that prefix. The choice order is `usb > app > wifi(adb)` when `prefer_usb`, else
   `app > wifi > usb`.
7. **Live bitrate only.** Bitrate changes go out as a control message (`MediaCodec.setParameters`).
   Changes to size, fps or camera reuse the existing session-restart path, so the encoder never
   changes resolution mid-stream.
8. **Wireless-debugging standby is off by default.** The new key `adb_wifi_standby=false` means
   `WarmStandby` never starts, so PhoneCam never runs `adb connect` or `adb mdns` and the phone stops
   asking about wireless debugging.
9. **Android code style is forced by d8 34.** Every callback is its own top-level class in its own
   file. Code uses no lambdas, no anonymous, inner or nested classes, no enums (a `switch` on an
   enum emits `$1`) and no R class. `build.sh` fails if any `*$*.class` is produced.

## 2. Android side

### 2.1 Manifest (minSdk stays 26, targetSdk stays 34; platform jar is android-34)

```xml
<uses-permission android:name="android.permission.INTERNET"/>
<uses-permission android:name="android.permission.CAMERA"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_CAMERA"/>   <!-- API 34 -->
<uses-permission android:name="android.permission.POST_NOTIFICATIONS"/>          <!-- API 33 runtime -->
<uses-permission android:name="android.permission.ACCESS_WIFI_STATE"/>
<uses-permission android:name="android.permission.ACCESS_NETWORK_STATE"/>
<uses-permission android:name="android.permission.CHANGE_WIFI_MULTICAST_STATE"/>  <!-- MulticastLock: some drivers drop broadcasts without it -->
<uses-permission android:name="android.permission.WAKE_LOCK"/>
<uses-feature android:name="android.hardware.camera.any" android:required="false"/>
<service android:name=".CamService" android:exported="false" android:foregroundServiceType="camera"/>
<receiver android:name=".IdReceiver" android:exported="true" android:permission="android.permission.DUMP">
  <intent-filter><action android:name="com.phonecam.remote.WHOAMI"/></intent-filter></receiver>
```

`IdReceiver` exists only so the desktop can link USB and Wi-Fi as one phone (§5.3).
`android.permission.DUMP` means only `adb shell` (or the system) can send to it.

### 2.2 Android 14/15 foreground-service rules (shape the UX)

- A camera-type FGS is a *while-in-use* FGS. It **must be started while an Activity is visible**.
  A start from the background throws `SecurityException`, and Android 15 blocks camera FGS from
  `BOOT_COMPLETED`. So the user taps **Start Wi-Fi camera** in `MainActivity`, which calls
  `startForegroundService`, and `CamService.onCreate` calls
  `startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA)` at once. Use the API 29+
  overload and plain `startForeground` on API 26–28.
- Ask for `CAMERA` and `POST_NOTIFICATIONS` (33+) with `requestPermissions` before starting.
- `onStartCommand` returns `START_NOT_STICKY`. A sticky restart would be a background start and
  would crash. When the service is killed, the user reopens the app.
- Once started, the service is **armed**. It runs discovery and the TCP server, and **the camera
  stays closed** until an authenticated desktop sends `start`. The camera is released as soon as
  the session ends: no grace period, so scrcpy-server over USB can take it immediately.
- Notification channel `phonecam_cam` (IMPORTANCE_LOW), ongoing. Text: "Ready on Wi-Fi
  (192.168.1.23)", "Streaming to <desktop> 720p30" or "Paused". Actions: **Pause/Resume** and
  **Stop**. Each action is a `PendingIntent.getService(..., FLAG_IMMUTABLE)` with an action string
  that `onStartCommand` handles. The small icon is looked up with
  `getIdentifier("ic_wifi","drawable",pkg)`.
- Locks while armed: a `WifiManager.MulticastLock` and a `WifiLock`. Use
  `WIFI_MODE_FULL_LOW_LATENCY` on API 29+ (it is effective only while the screen is on and the app
  is in the foreground) and also `WIFI_MODE_FULL_HIGH_PERF`. Hold a `PARTIAL_WAKE_LOCK` only while
  streaming.
- First run: one prompt that opens `Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS`. No
  permission is needed. This matters because ColorOS/Realme UI kills background services
  aggressively.

### 2.3 Classes (package `com.phonecam.remote`, one file each, all top-level)

| File | Role |
| --- | --- |
| `CamService.java` | Service: FGS, notification, locks, owns Server/Beacon/Capture, singleton `CamService.instance` for the Activity |
| `Store.java` | SharedPreferences `phonecam_wifi` (MODE_PRIVATE): `device_id` (random 16 bytes hex, created once), `name` (`Build.MODEL`), `desktops` JSON `{desktop_id: {name, secret, paired_at}}`, last settings |
| `Tls.java` | Creates or loads the AndroidKeyStore EC P-256 key `phonecam_tls` (KeyGenParameterSpec: PURPOSE_SIGN, SHA-256, subject `CN=PhoneCam <id>`, valid 2000–2100). Builds `SSLServerSocket` through `KeyManagerFactory` on the AndroidKeyStore. Returns `fp` = SHA-256 of `cert.getEncoded()` |
| `Beacon.java` (Runnable) | UDP 47480: broadcasts a beacon every 2 s to 255.255.255.255 and to the subnet broadcast from `WifiManager.getDhcpInfo()`; answers probes by unicast |
| `Server.java` (Runnable) | Accept loop on TLS 47481; one `Conn` thread per socket; at most 4 sockets that have not finished the handshake |
| `Conn.java` (Runnable) | Handshake, pairing, control reader, dispatch; owns the `Sender` |
| `Sender.java` (Runnable) | Bounded frame queue → socket. **Drop policy:** when queued video exceeds 300 ms, or 512 KiB, drop non-key frames until the next key frame and call `Capture.requestKeyframe()`. Counts drops for `status` |
| `Proto.java` | Frame read/write, JSON helpers, HMAC/SAS/secret derivation (same constants as `app_proto.py`) |
| `Capture.java` | Camera2 + MediaCodec orchestration on `HandlerThread "cam"`; `start(camId,w,h,fps,bps)`, `stop()`, `setBitrate(bps)`, `requestKeyframe()` |
| `CamStateCb.java` | extends `CameraDevice.StateCallback` → Capture |
| `SessionStateCb.java` | extends `CameraCaptureSession.StateCallback` → Capture |
| `EncoderDrain.java` (Runnable) | Synchronous `dequeueOutputBuffer(10 ms)` loop → Packet → Sender. Running synchronously avoids a `MediaCodec.Callback` class |
| `CameraList.java` | Lists `CameraCharacteristics` as `[{id, facing, size, fps:[..], label}]`, the same shape as `adb.query_cameras` |
| `PhoneStatus.java` | Battery from the sticky `ACTION_BATTERY_CHANGED` (`registerReceiver(null, filter)`, so no receiver class): level, plugged, temperature/10. Thermal from `PowerManager.getCurrentThermalStatus()` on API 29+ |
| `PairUi.java` (interface) | `onPairRequest(desktopName, code)`, `onPairDone(ok)`; `MainActivity implements PairUi` |
| `UiPost.java` (Runnable) | Carries one pair event to the UI thread through `runOnUiThread` (no lambda) |
| `IdReceiver.java` | `setResultData(Store.deviceId())` |
| `MainActivity.java` | New "Wi-Fi camera" card: Start/Stop, state line, **Pair new computer** (opens a 120 s pairing window), paired list with Forget, code + Allow/Deny dialog. The existing remote UI keeps working; over Wi-Fi it uses the API tunnel (§4.4) |

### 2.4 Capture pipeline (Camera2 → encoder Surface → TCP)

- **Encoder choice:** the first `MediaCodecList(REGULAR_CODECS)` encoder for `video/avc` that is
  hardware. On API 29+ use `isHardwareAccelerated()`. Otherwise reject names starting with
  `OMX.google.` or `c2.android.`. If none qualifies, fall back to `createEncoderByType`.
  `hello.caps.encoder` reports the codec name.
- **Size:** the first size that both `StreamConfigurationMap.getOutputSizes(MediaRecorder.class)`
  and `VideoCapabilities.isSizeSupported` accept. Take the exact match first, else the largest
  16:9 size no bigger than the request. `started` reports the real size, just as scrcpy reports
  `size_actual`.
- **Orientation:** the sensor orientation goes to the encoder unrotated (landscape), and the front
  camera is not mirrored. This **matches scrcpy-server camera output**, so the image does not flip
  on a USB↔Wi-Fi failover.
- **MediaFormat:**

  | Key | Value |
  | --- | --- |
  | `KEY_COLOR_FORMAT` | `COLOR_FormatSurface` |
  | `KEY_BIT_RATE` | bps |
  | `KEY_FRAME_RATE` | fps |
  | `KEY_I_FRAME_INTERVAL` | `2` |
  | `KEY_PROFILE` | `AVCProfileBaseline` |
  | `KEY_BITRATE_MODE` | `CBR` if `EncoderCapabilities.isBitrateModeSupported(CBR)`, else `VBR` |
  | `KEY_PRIORITY` | `0` |
  | `KEY_REPEAT_PREVIOUS_FRAME_AFTER` | `100000` µs (a static scene still produces packets, so the desktop's 2 s no-packet detector stays quiet) |
  | `KEY_LOW_LATENCY` | `1` on API 30+, when `isFeatureSupported(FEATURE_LowLatency)` |
  | `KEY_MAX_B_FRAMES` | `0` (API 29+) |
  | `KEY_PREPEND_HEADER_TO_SYNC_FRAMES` | `1` (API 29+) |
  | `vendor.qti-ext-enc-low-latency.enable` | `1`, best effort (Qualcomm) |

  Each optional key is set inside `try/catch`. If `configure` throws, retry with only the six
  mandatory keys.
- **Startup:** `createInputSurface()` → `start()` → open the camera → session with that single
  surface → repeating `TEMPLATE_RECORD` request with:
  - `CONTROL_AE_TARGET_FPS_RANGE = [fps,fps]` when advertised, else the narrowest range that
    contains fps;
  - `CONTROL_AF_MODE_CONTINUOUS_VIDEO`;
  - `CONTROL_VIDEO_STABILIZATION_MODE_OFF` (it adds latency).
- **Output:**
  - A buffer with `BUFFER_FLAG_CODEC_CONFIG` → VIDEO frame with the config bit set and pts 0.
  - Every other buffer → pts = `presentationTimeUs − firstPts`, with the key bit from
    `BUFFER_FLAG_KEY_FRAME`.
- **Runtime:**
  - `setBitrate` → `setParameters({PARAMETER_KEY_VIDEO_BITRATE: bps})`.
  - `requestKeyframe` → `setParameters({PARAMETER_KEY_REQUEST_SYNC_FRAME: 0})`.
- **Errors:**
  - `onDisconnected`, `onError` or `CodecException` → send `error{code:"camera_error"|"encoder_error"}`,
    stop, and close the session.
  - `onError(ERROR_CAMERA_IN_USE/MAX_CAMERAS_IN_USE)` → `camera_busy`.
  - `ERROR_CAMERA_DISABLED` → `camera_blocked` (camera privacy toggle or policy). The desktop shows
    it as an event.
- **Pause (phone side, privacy):** the notification action or a UI button stops the repeating
  request **and closes the camera**, so the system privacy dot goes off. The phone sends
  `status{paused:true}` and keeps answering pings. On resume it reopens the camera and sends a
  config packet plus a key frame.

## 3. Discovery

### 3.1 Packets (UDP 47480, UTF-8)

- Probe (desktop → broadcast or unicast): `PCAM?1\n`. Exactly these 7 bytes.
- Beacon or reply (phone → broadcast, or unicast to the prober): `PCAM!1\n` + JSON, ≤ 512 bytes:
  `{"id":"<32 hex>","name":"RMX1901","port":47481,"fp8":"<first 16 hex of cert fp>","pair":false,"busy":false,"app":"0.3.0"}`.
  `pair` is true while the phone's pairing window is open. `busy` is true while it is streaming.

### 3.2 Desktop `discovery.py` (stdlib only, Linux + Windows)

- `Discovery(port=47480, probe_every=3.0, ttl=6.0)` is a thread with one UDP socket bound to
  `0.0.0.0:port`, using `SO_REUSEADDR` and `SO_BROADCAST`. If the bind fails (port in use), it
  falls back to an ephemeral port and gets replies only, which still works because replies are
  unicast to the prober.
- Probes go to `255.255.255.255` and to every address in `cfg.app_addrs` and every paired phone's
  last `addr` (unicast). Probes use the same socket, so replies come back to it. Windows firewall
  allows a unicast reply to an outbound broadcast for 3 s by default. The Linux nftables/firewalld
  default zones allow established and related traffic. The inbound broadcast beacon on 47480 is a
  bonus when the firewall allows it.
- `peers()` → `{device_id: Peer(addr, port, name, fp8, pair_open, busy, last_seen)}`. A peer
  disappears `ttl` seconds after its last packet. Malformed packets are ignored. A paired phone's
  `addr` in `pairings.json` is updated whenever its address changes (DHCP).
- `probe_now()` wakes the thread at once. CLI pairing and the UI refresh button call it.
- Ports can be overridden with `PHONECAM_DISCOVERY_PORT` and `PHONECAM_APP_PORT`, so tests can
  run in parallel.

### 3.3 Rejected or deferred

- mDNS (`NsdManager` + a stdlib DNS-SD querier) is deferred. Routers that filter broadcast usually
  filter multicast too, so it rarely helps. The unicast probe to the last-known or manual address
  covers those networks.
- AP or client isolation (guest Wi-Fi) blocks everything, TCP included. The UI says so: "Phone not
  found: check both are on the same network and it is not a guest network". It also offers the
  manual IP field.

## 4. Pairing, authentication, wire protocol

### 4.1 Framing (inside TLS, both directions)

```
frame   = type:u8  length:u32be  payload[length]          (length <= 8 MiB, = server_session.MAX_PACKET)
type 0x01 VIDEO  payload = pts_flags:u64be  annexb[length-8]
                 pts_flags: bit63 CONFIG, bit62 KEY, bits0..61 PTS µs   (identical to scrcpy / build_packet)
type 0x02 CTRL   payload = UTF-8 JSON object with field "t"  (length <= 64 KiB)
other types      skipped (forward compatibility)
```

### 4.2 Messages

| Dir | `t` | Fields |
| --- | --- | --- |
| D→P | `hello` | `proto:1, desktop_id, name, nonce` (16 bytes hex), `mode:"auth"\|"pair"` |
| P→D | `hello` | `proto:1, device_id, name, model, app, nonce, cameras:[…], caps:{encoder, low_latency}` |
| D→P | `auth` | `mac` = HMAC(secret, `"pcam1-d" ‖ desktop_id ‖ device_id ‖ nonce_d ‖ nonce_p ‖ fp`) |
| P→D | `auth_ok` | `mac` = HMAC(secret, `"pcam1-p" ‖ …same…`) |
| D→P | `start` | `camera, size:"WxH", fps, bitrate` (bps) |
| P→D | `started` | `width, height, fps, camera` |
| D→P | `set` | `bitrate` (live; anything else returns `error bad_request`) |
| D→P | `keyframe` / `stop` | — |
| D→P | `ping` | `id, t` (desktop monotonic ms) |
| P→D | `pong` | echoes `id, t` |
| P→D | `status` | `battery_pct, charging, battery_temp_c, thermal_status (0..6\|null), paused, dropped, bitrate` (every 5 s, and on change) |
| P→D | `error` | `code` (one of `auth proto unpaired busy camera_busy camera_error camera_blocked encoder_error bad_request pair_closed pair_denied`), `msg` |
| P→D | `api` | `id, method, path, body` (remote-UI tunnel, §4.4) |
| D→P | `api_res` | `id, code, body` |

- **Encoding:** hex strings are lowercase. `‖` concatenates the UTF-8 field values. `fp` is the
  64-char hex SHA-256 of the phone cert's DER. HMAC is HMAC-SHA256 with hex output, compared with
  `hmac.compare_digest` or `MessageDigest.isEqual`.
- **Session order:**
  1. TLS.
  2. The desktop checks the fp against `pairings.json`. On a mismatch it raises
     `StreamError("phone identity changed: re-pair")`.
  3. `hello` ⇄ `hello`.
  4. `auth` → `auth_ok`. The desktop verifies the reply.
  5. `start` → `started` → VIDEO frames, with `ping`/`status` interleaved.
- **Timeouts:**
  - TCP connect: 1.5 s.
  - TLS + hello + auth: 3 s.
  - `start` → `started`: 4 s.
  - The phone ends the session when it gets no ping for 5 s.
- **Phone rules:**
  - Auth failure → `error auth` and close. After 5 failures in 60 s from one IP, that IP is
    ignored for 60 s.
  - One streaming session at a time. A new authenticated session from the **same** `desktop_id`
    preempts the old one (a stale socket after a desktop crash). A different desktop gets
    `error busy`.

### 4.3 Pairing (`mode:"pair"`, commitment-based SAS)

1. The user taps **Pair new computer** on the phone. The window stays open 120 s, takes at most 3
   attempts, and `pair:true` appears in the beacon.
2. The desktop runs `phonecam pair` or the GUI/web **Pair** button. It connects over TLS and
   records the fp, unpinned. It then sends `hello{mode:"pair"}` followed by
   `pair_req{commit: SHA256(Nd)}` (Nd = 32 random bytes).
3. P→D `pair_nonce{np}` (32 random bytes). D→P `pair_reveal{nd}`. The phone checks
   `SHA256(nd)==commit`.
4. Both compute
   `code = int.from_bytes(SHA256("pcam1-sas" ‖ fp_raw ‖ np ‖ nd)[:4], "big") % 1_000_000`,
   zero-padded to 6 digits.
5. The phone shows the code, "Pair with '<desktop name>'?", and **Allow** / **Deny**. The desktop
   asks the user to **type** the code. It compares the typed code with its own. On a match it sends
   `pair_ok` and tells the user "Code correct: tap Allow on the phone". On a mismatch it sends
   `pair_abort`, closes, and reports "Wrong code or someone is interfering".
6. When it has `pair_ok` and the user has tapped Allow, the phone stores the desktop and sends
   `paired`. The desktop stores the phone on `paired`.
   `secret = SHA256("pcam1-secret" ‖ fp_raw ‖ np ‖ nd ‖ desktop_id ‖ device_id)`. It is derived on
   both sides and never sent.

**Why this is sound:** the desktop commits to Nd before it sees np, and a MITM must present its
certificate before Nd is revealed. So a MITM cannot grind for two matching codes, and its chance
of success is 10⁻⁶ per attempt, which the 3-attempt window limits. TLS hides np and nd from
passive sniffers.

**Why encrypt:** "nobody else on the Wi-Fi may view the camera". Anyone who knows a WPA2-PSK
password can decrypt other clients' traffic, and open or café networks are plaintext. Encryption
is free here: both sides' TLS stacks are built in, AES-GCM runs in hardware, and the added latency
is under 1 ms.

**Unpair:** the desktop removes the entry, and the phone's **Forget** removes it on the phone.
Reinstalling the app gives a new key and fp, so the desktop asks for a re-pair.

### 4.4 Remote-UI tunnel

In Wi-Fi mode, `127.0.0.1:7748` (`adb reverse`) does not exist. `Api.call` tries 127.0.0.1 first.
On `UNREACHABLE`, while `CamService.instance` has an authenticated session, it sends `api{…}` over
that session and waits up to 4 s for `api_res`. The desktop answers in-process: `GET /v2/status`,
`POST /v2/set` and `POST /v2/action` map to `sup.snapshot()`, `sup.apply_settings()` and
`sup.action()`, through a helper that both this tunnel and `control.py` share. The existing remote
UI then works unchanged over Wi-Fi.

## 5. Desktop integration

### 5.1 New modules

- `phonecam_core/app_proto.py` (pure):
  - constants and ports;
  - `build_frame`, `FrameReader` (the same style as `PacketReader`);
  - `video_payload(Packet)`, `parse_video(payload) -> Packet` (reuses `build_packet` bit layout);
  - `mac_d/mac_p`, `sas_code`, `derive_secret`;
  - `beacon_parse/beacon_build`, `PROBE`.
- `phonecam_core/pairing.py`:
  - `PairStore` handles `config_dir()/pairings.json`: an atomic write, `chmod 0600` on POSIX, and
    on Windows the per-user `%LOCALAPPDATA%\PhoneCam` ACL. Schema:
    `{"desktop_id","desktop_name","phones":{device_id:{name,model,fp,secret,addr,port,adb_serial,paired_at}}}`.
    `desktop_id` is created on first load. `desktop_name` is `socket.gethostname()`.
  - `pair(addr, port, code_cb, store)` is the client flow of §4.3. `code_cb(sas_ready)` returns
    the typed code.
  - `public_view()` strips the secret and shortens fp to 16 hex.
  - **Secrets never appear in `/v2/status` or `config.json`.**
- `phonecam_core/app_source.py`:
  - `AppSession` provides `size`, `packets()`, `alive()`, `busy_hint()`, `close()`, plus
    `set_bitrate(bps)`, `request_keyframe()`, `rtt_ms`, `remote_paused`, `on_info` (callback),
    `dropped`. A ping thread runs at 1 Hz. `alive()` means not closed and the last pong was < 3 s
    ago. `packets()` reads frames. VIDEO frames yield a `Packet`. CTRL frames are handled inline:
    `pong` → `rtt_ms`, `status` → `on_info(phoneinfo-shaped dict)` and `remote_paused`, `error` →
    record it and end. Sends go through a lock. `close()` sends `stop` and shuts down the TLS
    socket.
  - `AppSource(store, discovery)`:
    - `open(serial, params, camera, log)` resolves `app:<id>` to an address, connects and
      authenticates. It retries `camera_busy` for up to 5 s, at 300 ms then doubling (the USB→app
      handover), then raises `StreamError("camera in use")`.
    - `cameras(serial)` returns the cameras from the cached `hello`, or does a quick
      hello/auth/stop.
    - `shell()` returns `""`, and `reverse()` is a no-op.
  - `AppBackend(store, discovery, manual_addrs)`: `devices()` returns `[(f"app:{id}", False)]` for
    each **paired** phone seen in the last 6 s (beacon, probe reply, or a successful connect).
    `phone_id(serial)` returns the linked `adb_serial` serialno if one is known, else the serial.
- `transports.py` gains two classes and changes `scan`:
  - `CompositeSource(server_src, app_src)` routes on the `app:` prefix. Its `name` is the server's
    name.
  - `CompositeBackend(adb_backend, app_backend)` merges `devices()` and routes `phone_id`.
    `connect`/`mdns` go to adb.
  - `scan()` maps a serial starting `app:` to kind `"app"`.
  - `choose()` uses the order `["usb","app","wifi"]` when prefer_usb, else `["app","wifi","usb"]`.
    `forced_kind="wifi"` means `["app","wifi"]` first.
  - New helper `is_wifi(kind)` returns `kind in ("wifi","app")`.

### 5.2 Supervisor changes (small, targeted)

- In `start()`, the `WarmStandby` thread is created only if `cfg["adb_wifi_standby"]` is true.
  Toggling it through `/v2/set` starts or stops it live.
- `Discovery` starts when `cfg["app_wifi"]` is true and the source is not legacy, and stops in
  `stop()`.
- Every `t.kind == "wifi"` test becomes `transports.is_wifi(t.kind)`:
  - `WIFI_START_CAP` in `_run_session`;
  - the `usb_back` check in `_monitor`;
  - `health.compute` "wifi_stalls";
  - snapshot `standby_wifi`, which now shows an app serial or an adb serial.
- After `source.open`, when the session has `on_info`, the supervisor sets
  `sess.on_info = self._on_phone_info`. Phone info then comes from the app, and `PhoneInfoPoller`
  quietly gets `""` from `shell`.
- `_monitor`: while `getattr(sess,"remote_paused",False)` is true, the `no_packets` check is
  skipped and the Paused card is shown (`pump.set_paused`). Phone-side pause only. When it clears,
  the supervisor goes back to the user's own pause state.
- `_policy`: when the new params differ from `self.params` **only in bitrate** and the session has
  `set_bitrate`, it calls that, updates `self.params`, logs event `adapt_live`, and does not
  restart.
- Snapshot:
  - `transport.kind` can be `"app"`, and `via` is `"Wi-Fi (app)"` or `"Wi-Fi (adb)"`.
  - `health.rtt_ms` comes from `sess.rtt_ms`.
  - New block `"app": {"enabled", "peers":[{id,name,addr,paired,pair_open,busy,last_seen_s}],
    "pairing": {"state":"idle|connecting|code|confirmed|done|failed","device","error"}}`.
  - Settings now include `app_wifi` and `adb_wifi_standby`.

### 5.3 Linking USB and app to one phone

The first time the supervisor sees a USB serial, it runs this in the background:
`adb -s S shell am broadcast -a com.phonecam.remote.WHOAMI -n com.phonecam.remote/.IdReceiver`.
It parses `data="<device_id>"`. When that id is paired, it stores `adb_serial = phone_id(S)` in
the pairing, and from then on the app transport shares the USB phone id. The result is cached for
each serial. If the app is not installed or never launched, nothing happens. Even unlinked,
failover still works for a single phone: `_pick_transport` already falls back to
`choose(good, …)` with no phone filter.

### 5.4 Failover rules

| Situation | Action |
| --- | --- |
| prefer_usb, USB present | USB (scrcpy-server). Discovery keeps running, so a fresh app peer is ready |
| USB lost | Pump HOLD → `app` if a paired peer was seen in the last 6 s → else adb `wifi` if one exists → else the "Reconnecting…" card. The first app session starts at `WIFI_START_CAP` |
| On app, USB back for 3 s | `usb_back`: close the app session (`stop` makes the phone release the camera) → scrcpy-server, which already retries camera-busy |
| App link dies (no packets 2 s, pong > 3 s, EOF) | The serial is marked bad for 5 s → USB if present, else retry the app (another peer or the same one after 5 s) |
| `prefer_usb=false` | `app > wifi > usb`, and the existing "keep current while good" rule |
| `use_wifi` action | Forces Wi-Fi: app first, then adb Wi-Fi |

The virtual camera is never touched: all of this happens behind `FramePump` as before.

### 5.5 Config keys (`config.DEFAULTS`)

| Key | Default | Meaning |
| --- | --- | --- |
| `app_wifi` | `true` | Use the PhoneCam app over Wi-Fi (discovery + app transport) |
| `adb_wifi_standby` | `false` | Old wireless-debugging warm standby (`adb connect`/`mdns` every 10 s) |
| `app_addrs` | `[]` | Manual `ip[:port]` list, probed by unicast |
| `prefer_usb` | `true` | Unchanged; now orders usb > app > adb-wifi |

`validate()` accepts the two booleans and `app_addrs`: a list of ≤ 8 strings, each matching
`^[0-9.]{7,15}(:\d{1,5})?$` or a hostname of ≤ 253 characters.

### 5.6 CLI

- `phonecam pair [--addr IP[:PORT]]`:
  - It discovers for 3 s and lists the phones whose pairing window is open. With exactly one, it
    picks it automatically.
  - It prompts "Type the 6-digit code shown on the phone:" and then "Tap Allow on the phone…".
  - When the daemon is running it goes through `/v2/app/pair`, otherwise it runs in-process.
  - Exit codes: 0 paired; 1 none found; 2 wrong code or denied.
- `phonecam phones` lists the discovered and paired phones and their link status.
  `phonecam unpair <id-prefix|--all>` removes pairings.
- New `start` flags:
  - `--no-app`;
  - `--app-addr IP[:PORT]` (persisted to `app_addrs`);
  - `--adb-wifi-standby on|off`;
  - `--source fake --fake-app` adds a `FakeAppPhone` peer.
- `start` no longer exits when scrcpy-server or adb is missing while `app_wifi` is on. It warns
  and runs app-only, using `CompositeSource` with a `ServerSource` that is never chosen because
  there are no adb devices.
- `status` prints the via label and the app peers.

### 5.7 Control API (`control.py`, loopback + Host check as today)

- `GET /v2/app/peers`
- `POST /v2/app/pair {device_id | addr}` → `{ok, pairing}`
- `POST /v2/app/pair/code {code}` (6 digits, validated)
- `POST /v2/app/pair/cancel`
- `POST /v2/app/unpair {device_id}`
- `POST /v2/set` accepts `app_wifi`, `adb_wifi_standby`, `app_addrs`.

Pairing state lives in a `PairingJob` on the supervisor, one at a time, reported in
`snapshot()["app"]["pairing"]`.

### 5.8 GUI (`phonecam-gui`, GTK4/Adw) and web UI (`web/index.html`)

- **Phones** group: one `Adw.ActionRow` per discovered or paired phone. The subtitle shows the
  address, "Paired" or "Ready to pair", and last seen. Each row has a button: **Pair** when the
  pairing window is open and the phone is unpaired, **Forget** when paired. A refresh icon calls
  probe-now. An entry adds a manual IP.
- **Pair dialog** (`Adw.AlertDialog`):
  - "Open PhoneCam on the phone → Pair new computer";
  - a 6-digit entry that accepts digits only and enables OK at 6;
  - then "Code correct: tap Allow on the phone" with a spinner;
  - then success or the error text.
- **Connection** section:
  - The status pill shows `USB` / `Wi-Fi (app)` / `Wi-Fi (adb)`, plus `rtt_ms`.
  - Switch rows: **Wi-Fi via PhoneCam app** (`app_wifi`) and **Wi-Fi via Wireless debugging (adb)
    standby** (`adb_wifi_standby`, default off). The subtitle reads "Needs Developer options;
    the phone may prompt about wireless debugging".
- The web UI gets the same three elements in plain HTML/JS. The GUI's daemon-stopped mode writes
  the two switches to `config.json`, as it already does for other settings.

## 6. Testing (headless; Debian CI container; the existing 121 tests stay green)

### 6.1 `phonecam_core/fake_app.py`: `FakeAppPhone`

- `FakeAppPhone(cert=tests/fixtures/app_tls_{cert,key}.pem, disc_port=0, app_port=0, stream="synthetic"|"x264", device_id, name)`.
- It runs:
  - a UDP responder on 127.0.0.1 that answers `PCAM?1` and can `beacon_to(addr)`;
  - a TLS server (stdlib `ssl.SSLContext(PROTOCOL_TLS_SERVER).load_cert_chain`);
  - the full §4 protocol (hello, auth, pairing, start/started, set, keyframe, ping/pong, status
    every 0.5 s, api).
- The pairing window is controlled with `open_pairing(auto_allow=True|False|"deny")`. Tests read
  `fake.last_code` to type the right or wrong code.
- Stream:
  - `synthetic` (no gi): a config packet, then a 2 KB fake NAL access unit at fps with a key every
    30 frames. Session-level tests use this, and it needs no decoder.
  - `x264`: reuses the `videotestsrc ! x264enc` loop from `fake.py`, refactored into a shared
    `_x264_access_units(w,h,fps,bps,stop)` generator that `FakePhone` also uses, without changing
    its behaviour.
- Fault hooks: `drop_link(refuse_ms)`, `stall(ms)`, `set_busy(n)` (the next n starts get
  `camera_busy`), `remote_pause(bool)`, `wrong_cert()` (swaps to a second fixture cert).
- Fixtures: two self-signed EC test certificates with their keys, generated once with `openssl`
  and committed. The `app_tls*` names make it obvious they are test-only.

### 6.2 New tests

- `test_app_proto.py`:
  - frame round trips;
  - truncation ends cleanly;
  - oversize → StreamError;
  - unknown type skipped;
  - VIDEO payload ↔ Packet bit layout equals `build_packet`;
  - fixed vectors for mac/sas/secret from `tests/fixtures/app_vectors.json`. The Java side logs
    the same vectors under `adb logcat -s PhoneCamProto` in debug builds for a manual cross-check.
- `test_discovery.py`:
  - a unicast probe to the fake gets a peer;
  - expiry after ttl;
  - garbage ignored;
  - a beacon updates the address;
  - an address change updates `pairings.json`;
  - the bind fallback when the port is taken.
- `test_pairing.py`:
  - the right code → both stores hold the same secret;
  - a wrong code → nothing stored and `pair_abort` sent;
  - deny → `pair_denied`;
  - window closed → `pair_closed`;
  - a commit mismatch from a tampered fake → abort;
  - the store file is mode 0600 (POSIX only);
  - `public_view` has no secret.
- `test_app_session.py`:
  - auth ok + streaming → Packets are identical to what was sent;
  - a wrong secret → StreamError, and the fake counts an auth failure;
  - a pinned fp mismatch → "re-pair";
  - camera_busy ×2 then success;
  - ping → `rtt_ms` is set;
  - status → `on_info` gets phoneinfo-shaped keys;
  - `set_bitrate`/`request_keyframe` arrive at the fake;
  - `drop_link` → `packets()` ends and `alive()` is false within 3 s;
  - `remote_paused` is reflected;
  - the same-desktop preempt works;
  - another desktop gets busy.
- `test_failover.py` (pure, extended):
  - choose order with app;
  - `forced_kind="wifi"` → app;
  - `scan` kind mapping;
  - `CompositeBackend` merges and routes;
  - WarmStandby is not started by default and `adb.connect` is never called (StubAdb records
    calls).
- `test_e2e_fake.py` (the existing gst/x264 skip guard):
  - fake USB + FakeAppPhone(x264): unplug USB → stream via app; the output never closes; caps
    stay constant; `last_gap_ms` < 4000;
  - plug USB → back to USB after ~3 s;
  - app `drop_link` → reconnect;
  - bitrate-only adaptive change → no session restart (`session_restarts` unchanged);
  - remote pause → Paused card, no reconnect loop.
- `test_control.py`: validation and status codes for the `/v2/app/*` endpoints and the new `/v2/set` keys.

Run the suite with `python3 -m unittest discover -s tests -v`. All sockets are on 127.0.0.1 with
ephemeral ports, and no broadcast is needed in CI.

## 7. Work breakdown (ordered; each step ships green tests)

| # | Step | Files | Acceptance |
| --- | --- | --- | --- |
| 1 | **Standby toggle (quick win)** | config.py, supervisor.py, control.py, cli.py, phonecam-gui, web/index.html, tests/test_failover.py, test_control.py | `adb_wifi_standby` defaults false. With it false, no `adb connect`/`mdns` calls (test). Toggling it live starts or stops the thread. GUI and web switches work. 121 + new tests pass |
| 2 | Protocol core | app_proto.py, tests/test_app_proto.py, tests/fixtures/app_vectors.json | Pure, 100 % of branches in the frame reader tested. The vectors file is committed |
| 3 | Pair store | pairing.py (store part), osdeps (nothing new beyond `config_dir`), tests/test_pairing.py (store) | Atomic write, 0600, `desktop_id` stable across loads, `public_view` has no secret |
| 4 | Fake phone app | fake_app.py, fake.py (`_x264_access_units` refactor), tests/fixtures/app_tls_*.pem | Existing fake tests unchanged and green. FakeAppPhone starts and stops cleanly with no leaked threads |
| 5 | Discovery | discovery.py, tests/test_discovery.py | Finds the fake by unicast probe in < 1 s. Expiry and the garbage cases pass. Works with no gi installed |
| 6 | Pairing flow | pairing.py (`pair`), tests/test_pairing.py | Every §6.2 pairing case passes |
| 7 | App session/source | app_source.py, tests/test_app_session.py | Every §6.2 session case passes. No thread outlives `close()` by more than 1 s |
| 8 | Supervisor integration | transports.py, supervisor.py, health.py, config.py, tests/test_failover.py, test_e2e_fake.py | e2e USB↔app failover with a persistent output. Live bitrate without restart. `/v2/status` gains the `app` block. 121 old tests are unchanged |
| 9 | API + CLI | control.py, cli.py, client.py, tests/test_control.py | `phonecam pair` against FakeAppPhone (`--source fake --fake-app`) works end to end, both in-process and through the daemon. Start works with no scrcpy-server when `app_wifi` is on |
| 10 | GUI + web | phonecam-gui, web/index.html | Manual: pair the fake, the via label switches, both toggles persist. Web flow tested through `/v2/app/*` |
| 11 | Android skeleton (no camera) | AndroidManifest.xml, build.sh (`$`-class guard, versionCode 3), CamService, Store, Tls, Beacon, Server, Conn, Sender, Proto, PhoneStatus, PairUi, UiPost, MainActivity, res/values/strings.xml | APK builds. `phonecam phones` sees the phone. `phonecam pair` completes on RMX1901. An auth failure with a wrong secret is rejected. Status messages arrive. No `*$*.class` |
| 12 | Android capture | Capture, CamStateCb, SessionStateCb, EncoderDrain, CameraList | `phonecam start` with no USB streams over Wi-Fi with latency p95 < 150 ms at 720p30 on a 5 GHz network. Bitrate changes live. The keyframe request works. Camera ids match the USB `cameras` list. Orientation matches USB |
| 13 | Android polish | IdReceiver, Api.java (tunnel), MainActivity (pause, Forget, battery-opt prompt), notification actions | USB↔Wi-Fi linking works (same `phone`). The remote UI works over Wi-Fi only. Pause from the notification turns the camera dot off. Screen off for 10 min keeps streaming |
| 14 | Docs + manual test | README.md, docs/USAGE.md, docs/CONFIGURATION.md, docs/MANUAL_TEST.md, DESIGN.md (link) | The manual checklist covers pairing, unplug and replug failover, router reboot, a phone reboot (needs the app reopened), and a Windows run |

Steps 2–10 need no phone. Step 1 is independent and should ship first, because it fixes the
complaint about wireless-debugging prompts.

## 8. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Android 14/15 camera FGS can only start from the foreground; it cannot auto-start after reboot or a kill | Make it explicit in the UI: "Open PhoneCam and tap Start". `START_NOT_STICKY`. Ask for the battery-optimisation exemption. The notification text explains it. Never call `startForeground` from the background |
| OEM killer (ColorOS/Realme UI) stops the service with the screen off | Battery-opt exemption, a partial wake lock while streaming, an ongoing notification. Manual test 10 min with the screen off. The desktop shows "Reconnecting…" and recovers when the app comes back |
| RMX1901 is a Snapdragon 710 (`c2.qti.avc.encoder` / `OMX.qcom.video.encoder.avc`), and Android 15 on it is a custom ROM, so HAL quirks are likely | Retry `configure` with only the mandatory keys. Try the QTI low-latency vendor key best effort. Choose sizes from `MediaRecorder.class` outputs. Report the encoder name in `hello` and the log |
| `KEY_LOW_LATENCY` not supported (most pre-2020 SoCs) | Baseline, no B-frames, priority 0 and the Sender drop policy already bound latency. Measure with `rtt_ms` + latency p95 |
| MediaTek encoders that ignore a runtime bitrate change | `status.bitrate` echoes the measured output rate. If it stays > 1.5× the target for 3 s, the desktop falls back to a session restart (the existing path) |
| Some encoders emit SPS/PPS only once | `PREPEND_HEADER_TO_SYNC_FRAMES` on API 29+. Below that, `Conn` caches the last config packet and re-sends it before every key frame it forwards after a drop or resume |
| Wi-Fi power save adds 100–300 ms of jitter | WifiLock LOW_LATENCY + HIGH_PERF. The desktop sets `TCP_NODELAY`. The phone sets a 256 KiB send buffer. Adaptive starts at L2 on Wi-Fi |
| Routers or firewalls drop broadcast, or AP isolation | Unicast probes to the last-known and manual addresses. A manual IP field. A clear "same network, not guest" hint |
| AndroidKeyStore keys rejected by `SSLServerSocket` on some ROMs | Contingency `CertBuilder.java`: a software EC key + a minimal DER self-signed certificate (~150 lines, signed with `Signature "SHA256withECDSA"`), stored as PKCS12 in app files. Only if step 11 fails on RMX1901 |
| TLS 1.3 needs API 29 | The desktop allows TLS ≥ 1.2 with ECDHE-AES-GCM, which Conscrypt on API 26+ has |
| d8 34 crashes on `$` classes | The rule in §1.9. The `build.sh` guard: `find build/classes -name '*$*.class'` → fail with the class names. Avoid enums, lambdas, anonymous `Comparator`s, and `switch` on enums or on `R`-like constants |
| Two desktops paired with one phone | One stream at a time. A different desktop gets `busy`, which the desktop shows as an event, and it does not hammer the phone because of the 5 s bad-serial backoff |
| The camera is held by the app when USB returns | The desktop sends `stop` before scrcpy-server launches. The phone releases the camera immediately. `ServerSession.start` already retries camera-busy for 5 s |
| Android 16+ (targetSdk 36) local-network permission | Not triggered while targetSdk is 34. Track it for when build-tools and the platform move |

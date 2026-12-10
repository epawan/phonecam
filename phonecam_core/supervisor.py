"""The state machine that wires transports, session, decoder, pump, adaptive quality and health.

Threads: supervisor (this loop), reader (packets -> decoder), pump tick, phone-info poller, wifi standby,
HTTP handlers.  Lock order: Supervisor.lock -> FramePump.lock.  Nothing calls adb/Gst while holding
Supervisor.lock except cheap bookkeeping.
"""
import threading
import time

from . import VERSION, health, osdeps, transports
from .adaptive import AdaptiveController, CapPolicy
from .config import (LADDER, bitrate_bps, OUTPUT_SIZE, RESTART_FIELDS, WIFI_START_CAP, ceiling_level, effective_params,
                     save_config, validate)
from .metrics import StreamMetrics
from .phoneinfo import PhoneInfoPoller
from .pump import FAILOVER, STOPPED, UP, WAITING, FramePump
from .server_session import StreamError

NO_PACKET_S = 2.0
PAUSE_STOP_S = 20.0
USB_BACK_S = 3.0
BAD_TRANSPORT_S = 5.0
APP_BACKOFF_S = (2.0, 5.0, 10.0, 30.0)      # unreachable Wi-Fi phone: retry delays, reset on a fresh beacon


class Supervisor:
    def __init__(self, cfg, source, backend, adb_backend, sink="v4l2sink", persist=True, preview=True,
                 debug_faults=False, log=None, clock=time.monotonic, standby_interval=10.0, port=None, app=None):
        self.cfg, self.source, self.backend, self.adb = cfg, source, backend, adb_backend
        self.sink, self.persist, self.preview, self.debug_faults = sink, persist, preview, debug_faults
        self.clock = clock
        self.app = app
        self.pairing = None
        self.remote_pause_shown = False
        self._remote_change_t = -1e9
        self.standby_interval = standby_interval
        self.port = port or osdeps.control_port()
        self.log = log or (lambda m: print(f"[phonecam] {m}", flush=True))
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.done = threading.Event()
        self.events = health.EventLog()
        self.metrics = StreamMetrics(clock)
        self.adaptive = AdaptiveController(ceiling=ceiling_level(cfg), now=clock())
        self.caps = CapPolicy()
        self.out_w, self.out_h = OUTPUT_SIZE[cfg["output_res"]]
        self.out_fps = int(cfg.get("output_fps", 30))
        self.output = None
        self.pump = None
        self.state = "starting"
        self.stopping = False
        self.paused = False
        self.paused_at = None
        self.transport = None
        self.phone = None
        self.forced_kind = None
        self.bad_serials = {}
        self.app_backoff = {}      # device_id -> {"until", "step", "addr", "gone", "error", "unreachable"}
        self.session = None
        self.decoder = None
        self.gen = 0
        self.applied_cap = 0
        self.params = None
        self.session_started = None
        self.had_stream = False
        self.lost_t = None
        self.gap_start = None
        self.last_gap_ms = None
        self.session_restarts = 0
        self.output_restarts = 0
        self.phone_info = None
        self._info_new = False
        self.last_window = None
        self.last_frame_t = None
        self.last_packet_t = None
        self.first_frame_seen = True
        self._restart_req = None
        self._reader_done = threading.Event()
        self.usb_seen_since = None
        self._next_usb_scan = 0.0
        self._thread = None
        self.standby = None
        self.poller = None
        self.extra_reasons = []

    # ---------------- lifecycle ----------------
    def start(self):
        """Open the persistent output, then run the loop on a thread."""
        self.output = self._make_output()
        self.output.open()
        self.pump = FramePump(self.output, self._card, self.clock)
        for text in ("Starting…", "Waiting for phone…", "Reconnecting…", "Paused"):
            self._card(text)
        self.pump.set_hint(WAITING, "Starting…")
        self.output.push(self._card("Starting…"))   # makes /dev/video10 a capture device at once
        self.pump.start()
        self.poller = PhoneInfoPoller(self._shell, self._on_phone_info, self.clock)
        self.poller.start()
        self._sync_standby()
        self._sync_app()
        self._thread = threading.Thread(target=self._main, daemon=True, name="supervisor")
        self._thread.start()

    def _sync_standby(self):
        """Start or stop the adb wireless-debugging warm standby to match cfg['adb_wifi_standby'] (default off)."""
        want = bool(self.cfg.get("adb_wifi_standby")) and self.source.name != "legacy"
        with self.lock:
            cur = self.standby
            if want and cur is None:
                self.standby = transports.WarmStandby(self.adb, lambda: self.cfg, lambda: self.transport,
                                                      interval=self.standby_interval)
                self.standby.start()
            elif not want and cur is not None:
                cur.stop()
                self.standby = None

    def _sync_app(self):
        """Discovery runs while app_wifi is on (and the source is not the legacy one)."""
        if self.app is None:
            return
        self.app.sync(bool(self.cfg.get("app_wifi")) and self.source.name != "legacy")
        if self.app.source.api_handler is None:
            self.app.source.api_handler = self.api_call
        if self.app.discovery and "app_addrs" in self.cfg:
            self.app.discovery.probe_now()

    def api_call(self, method, path, body):
        """Same API as the control server (used by the phone's remote-UI tunnel)."""
        from .control import handle_api
        if path.split("?")[0] not in ("/v2/status", "/v2/set", "/v2/action"):      # no pairing over the tunnel
            return 404, {"error": "not found"}
        code, result = handle_api(self, method, path, body)
        status = result if method == "GET" else result.get("status", {})
        (status.get("app") or {}).get("pairing", {}).pop("number", None)
        return code, result

    def stop(self):
        self.stopping = True
        self.state = "stopping"
        self.wake.set()
        if self._thread:
            self._thread.join(timeout=10)
        for c in (self.poller, self.standby):
            if c:
                c.stop()
        self.standby = None
        if self.pairing:
            self.pairing.cancel()
        if self.app:
            self.app.stop()
        if self.pump:
            self.pump.stop()
        if self.output:
            self.output.close()
        self.done.set()

    def _make_output(self):
        kw = {}
        if self.backend.name == "av":
            kw["backend"] = self.cfg.get("vcam_backend", "auto")
        prev = osdeps.preview_socket() if (self.preview and self.backend.name == "gst") else None
        return self.backend.Output(self.out_w, self.out_h, self.out_fps, device=self.cfg["device"],
                                   sink=self.sink, preview_path=prev, **kw)

    def _card(self, text):
        return self.backend.render_card(text, self.out_w, self.out_h)

    # ---------------- events ----------------
    def event(self, code, msg, notify=False):
        self.events.add(code, msg)
        self.log(f"{code}: {msg}")
        if notify:
            osdeps.notify_desktop(msg)

    # ---------------- API side ----------------
    def request_restart(self, reason="requested"):
        with self.lock:
            self._restart_req = reason
        self.wake.set()

    def apply_settings(self, changes):
        """-> (ok, error, field, applies_after)"""
        changes = dict(changes)
        paused = changes.pop("paused", None)
        with self.lock:
            new, err, field = validate(changes, self.cfg.get("cameras", []))
            if paused is not None and not isinstance(paused, bool):
                return False, "paused must be true or false", "paused", "now"
            if err:
                return False, err, field, "now"
            diff = {k: v for k, v in new.items() if self.cfg.get(k) != v}
            self.cfg.update(diff)
            if diff and self.persist:
                save_config(self.cfg)
            if {"res", "fps", "bitrate", "adaptive"} & set(diff):
                self.adaptive.reset(level=ceiling_level(self.cfg), ceiling=ceiling_level(self.cfg))
                self.adaptive.level = ceiling_level(self.cfg)
        if "adb_wifi_standby" in diff:
            self._sync_standby()
        if {"app_wifi", "app_addrs"} & set(diff):
            self._sync_app()
        if "rotation" in diff:
            self._apply_rotation(diff["rotation"])
        live = set(diff) - RESTART_FIELDS - {"prefer_usb", "adb_wifi_standby", "app_wifi", "app_addrs", "rotation"}
        if live:
            self.request_restart("settings")
        if paused is not None:
            self.action("pause" if paused else "resume")
        return True, None, None, ("restart" if set(diff) & RESTART_FIELDS else "now")

    def _apply_rotation(self, rotation):
        """Rotation is applied in the running decoder: no session restart, the output size never changes."""
        dec = self.decoder
        setter = getattr(dec, "set_rotation", None)
        if setter is None:
            if dec is not None:
                self.request_restart("settings")
            return
        try:
            setter(rotation)
        except Exception as e:      # noqa: BLE001 - fall back to a fresh decoder
            self.log(f"live rotation failed ({e}); restarting the decoder")
            self.request_restart("settings")

    def action(self, name):
        if name == "pause":
            with self.lock:
                if not self.paused:
                    self.paused, self.paused_at = True, self.clock()
                    self.state = "paused"
            self.pump.set_paused(True)
            self.event("paused", "Paused (privacy card shown)")
        elif name == "resume":
            with self.lock:
                self.paused, self.paused_at = False, None
                if self.session is not None:
                    self.state = "streaming"
            self.pump.set_paused(False)
            self.event("resumed", "Resumed")
        elif name == "restart":
            self.request_restart("manual")
        elif name in ("use_usb", "use_wifi"):
            self.forced_kind = "usb" if name == "use_usb" else "wifi"
            if self.transport and self.transport.kind != self.forced_kind:
                self.request_restart(name)
        elif name == "quit":
            self.stopping = True
        else:
            return False
        self.wake.set()
        return True

    # ---------------- phone info ----------------
    def _shell(self, cmd):
        t = self.transport
        return self.source.shell(t.serial, cmd) if t else ""

    def _on_phone_info(self, info):
        with self.lock:
            self.phone_info = info
            self._info_new = True
        self.wake.set()

    # ---------------- main loop ----------------
    def _loop_once(self):
        self._check_output()
        if self.paused and self.session is None:
            self.state = "paused"
            self.wake.wait(0.5)
            self.wake.clear()
            return
        t = self._pick_transport()
        if t is None:
            self._no_transport()
            return
        self._run_session(t)

    def _main(self):
        try:
            while not self.stopping:
                try:
                    self._loop_once()
                except Exception as e:     # noqa: BLE001 - one bad iteration must not end the daemon
                    import traceback
                    self.event("supervisor_error", f"{e}\n{traceback.format_exc()}")
                    self._end_session()
                    self.wake.wait(1.0)
                    self.wake.clear()
        except Exception as e:     # noqa: BLE001
            import traceback
            self.event("supervisor_crash", f"{e}\n{traceback.format_exc()}")
        finally:
            self.state = "stopping"
            self._end_session()

    def _no_transport(self):
        now = self.clock()
        with self.lock:
            self.transport = None
            self.state = "waiting"
        recent = self.lost_t is not None and now - self.lost_t < 3.0
        self.pump.set_hint(FAILOVER if recent else WAITING, "Reconnecting…")
        self.wake.wait(0.5 if (recent or self.had_stream) else 1.0)
        self.wake.clear()

    def _pick_transport(self):
        ts = transports.scan(self.adb)
        now = self.clock()
        self.bad_serials = {s: t for s, t in self.bad_serials.items() if now - t < BAD_TRANSPORT_S}
        if not ts:
            self.phone = None
            return None
        self._update_app_backoff(now)
        ts = [t for t in ts if not self._app_waiting(t.serial, now)]
        if not ts:
            return None
        good = [t for t in ts if t.serial not in self.bad_serials] or ts
        cur = self.transport
        if (cur and not self.cfg["prefer_usb"] and self.forced_kind is None
                and any(t.serial == cur.serial for t in good)):
            return cur
        if self.phone is None:
            self.phone = good[0].phone
        t = transports.choose(good, self.cfg["prefer_usb"], self.forced_kind, self.phone)
        return t or transports.choose(good, self.cfg["prefer_usb"], self.forced_kind)

    def _ensure_cameras(self, t):
        if self.cfg.get("cameras") and self.cfg.get("cameras_phone") == t.phone:
            return
        cams = self.source.cameras(t.serial)
        if cams:
            with self.lock:
                self.cfg["cameras"], self.cfg["cameras_phone"] = cams, t.phone
                if self.cfg["camera"] not in {c["id"] for c in cams}:
                    self.cfg["camera"] = cams[0]["id"]
            if self.persist:
                save_config(self.cfg)

    def _check_output(self):
        err = self.output.poll_error()
        if not err:
            return
        self.output_restarts += 1
        self.extra_reasons = ["output_error"]
        self.event("output_error", f"output pipeline error: {err}; rebuilding")
        try:
            self.output.close()
            new = self._make_output()
            new.open()
            new.push(self._card("Reconnecting…"))
            self.pump.set_output(new)
            self.output = new
            self.extra_reasons = []
        except Exception as e:     # noqa: BLE001
            self.event("output_error", f"cannot rebuild output: {e}")
            time.sleep(1.0)

    # ---------------- one session ----------------
    def _effective_level(self):
        return max(ceiling_level(self.cfg), self.adaptive.level, self.caps.cap)

    # ---------------- Wi-Fi app connect backoff ----------------
    def _app_peer(self, did):
        d = self.app.discovery if self.app else None
        return d.peer(did) if d else None

    def _app_failed(self, serial, err, now):
        if not serial.startswith("app:"):
            return
        did = serial[4:]
        b = self.app_backoff.get(did)
        step = min(b["step"] + 1, len(APP_BACKOFF_S) - 1) if b else 0
        p = self._app_peer(did)
        low = err.lower()
        self.app_backoff[did] = {"until": now + APP_BACKOFF_S[step], "step": step, "gone": False,
                                 "addr": (p.addr, p.port) if p else None, "error": err,
                                 "unreachable": "cannot connect" in low or "timed out" in low or "tls handshake" in low}

    def _update_app_backoff(self, now):
        """A fresh beacon (the phone went quiet then reappeared, or moved address) resets the backoff."""
        for did, b in list(self.app_backoff.items()):
            p = self._app_peer(did)
            if p is None:
                b["gone"] = True
            elif b["gone"] or (b["addr"] and (p.addr, p.port) != b["addr"]):
                del self.app_backoff[did]

    def _app_waiting(self, serial, now):
        b = self.app_backoff.get(serial[4:]) if serial.startswith("app:") else None
        return bool(b) and now < b["until"]

    def _run_session(self, t):
        now = self.clock()
        prev = self.transport
        with self.lock:
            self.gen += 1
            g = self.gen
            self.transport = t
            self.state = "reconnecting" if self.had_stream else "starting"
            self._restart_req = None
        self.pump.set_gen(g)
        self.pump.set_hint(FAILOVER, "Reconnecting…" if self.had_stream else "Starting…")
        if prev is None or prev.kind != t.kind:
            if transports.is_wifi(t.kind):
                self.adaptive.reset(level=max(self.adaptive.level, WIFI_START_CAP))
            else:
                self.adaptive.reset(level=ceiling_level(self.cfg))
                self.adaptive.level = ceiling_level(self.cfg)
        try:
            self.source.reverse(t.serial, 7748, self.port)
            self._ensure_cameras(t)
        except Exception as e:     # noqa: BLE001
            self.event("adb_error", str(e))
        self.applied_cap = self.caps.cap
        params = effective_params(self.cfg, self.adaptive.level, self.caps.cap)
        try:
            sess = self.source.open(t.serial, params, self.cfg["camera"], self.log)
        except StreamError as e:
            self.bad_serials[t.serial] = now
            self._app_failed(t.serial, str(e), now)
            self.event("session_failed", f"{t.kind} start failed: {e}")
            if "camera" in str(e).lower():
                self.extra_reasons = ["camera_busy"]
            self.wake.wait(0.5)
            self.wake.clear()
            return
        except Exception as e:     # noqa: BLE001
            self.bad_serials[t.serial] = now
            self.event("session_failed", f"{t.kind} start error: {e}")
            self.wake.wait(0.5)
            self.wake.clear()
            return
        self.extra_reasons = []
        if t.serial.startswith("app:"):
            self.app_backoff.pop(t.serial[4:], None)
        if hasattr(sess, "on_info"):
            sess.on_info = self._on_phone_info      # the app reports battery/thermal itself
        self.remote_pause_shown = False
        self.metrics.reset(now)
        self.adaptive.note_restart(self.clock())
        self.params = dict(params, size_actual="%dx%d" % sess.size)
        self.session_started = self.clock()
        self.session_restarts += 1
        self.last_packet_t = self.clock()
        self.last_frame_t = None
        self.first_frame_seen = False
        dec = self._make_decoder(sess, g)
        self.session, self.decoder = sess, dec
        self._reader_done.clear()
        reader = threading.Thread(target=self._reader, args=(sess, dec, g), daemon=True, name="reader")
        reader.start()
        self.event("session", f"streaming via {t.kind} {params['size']}@{params['fps']} {params['bitrate']}")
        reason = self._monitor(t, sess, dec, g)
        self._end_session()
        reader.join(timeout=2)
        if reason not in ("settings", "manual", "pause_idle", "stopping") and not reason.startswith(("adapt", "cap", "use_")):
            self.bad_serials[t.serial] = self.clock()
            self.lost_t = self.clock()
            self.gap_start = self.pump.last_live_t if self.pump.last_live_t else self.clock()
            self.pump.set_hint(FAILOVER, "Reconnecting…")
            self.state = "reconnecting"
            self.event("link_lost", f"{t.kind} session ended: {reason}")
            if t.kind == "usb":
                self.event("usb_lost", "USB connection lost")
            self.forced_kind = None
        elif reason in ("settings", "manual") or reason.startswith(("adapt", "cap", "use_", "usb_back")):
            self.gap_start = self.clock()

    def _make_decoder(self, sess, g):
        cb = lambda buf: self._on_frame(buf, g)      # noqa: E731
        if getattr(sess, "raw", False):
            dec = self.backend.V4l2Decoder(sess.device, self.out_w, self.out_h, cb, rotation=self._rotation())
        else:
            dec = self.backend.Decoder(self.out_w, self.out_h, self.cfg["decoder"], cb, self.metrics.on_decode_ms,
                                       rotation=self._rotation())
        dec.start()
        return dec

    def _rotation(self):
        try:
            r = int(self.cfg.get("rotation", 0) or 0)
        except (TypeError, ValueError):
            r = 0
        return r if r in (0, 90, 180, 270) else 0

    def _on_frame(self, buf, g):
        if g != self.gen:
            return
        now = self.clock()
        self.metrics.on_frame_out(now)
        self.last_frame_t = now
        if not self.first_frame_seen:
            self.first_frame_seen = True
            if self.gap_start is not None:
                self.last_gap_ms = int((now - self.gap_start) * 1000)
                self.gap_start = None
            with self.lock:
                if not self.paused:
                    self.state = "streaming"
            self.had_stream = True
            self.lost_t = None
        if self.pump.on_live(buf, g):
            pass

    def _reader(self, sess, dec, g):
        try:
            for pkt in sess.packets():
                if g != self.gen:
                    break
                now = self.clock()
                if not pkt.config:
                    self.metrics.on_packet(pkt.pts_s, now)
                    self.last_packet_t = now
                try:
                    dec.push(pkt)
                except Exception as e:     # noqa: BLE001
                    self.event("decoder_error", str(e))
        finally:
            self._reader_done.set()
            self.wake.set()

    def _end_session(self):
        sess, dec = self.session, self.decoder
        self.session = self.decoder = None
        if dec:
            try:
                dec.stop()
            except Exception:      # noqa: BLE001
                pass
        if sess:
            sess.close()

    def _monitor(self, t, sess, dec, g):
        raw = getattr(sess, "raw", False)
        while True:
            self.wake.wait(0.1)
            self.wake.clear()
            now = self.clock()
            if self.stopping:
                return "stopping"
            with self.lock:
                req, self._restart_req = self._restart_req, None
            if req:
                return req
            self._check_output()
            if self._reader_done.is_set() and not raw:
                return "eof"
            if not sess.alive():
                return "server_exit"
            remote = bool(getattr(sess, "remote_paused", False))
            if remote != self.remote_pause_shown:
                self.remote_pause_shown = remote
                self._remote_change_t = now
                self.last_packet_t = now
                self.pump.set_paused(remote or self.paused)
                self.event("phone_paused" if remote else "phone_resumed",
                           "Paused on the phone" if remote else "Resumed on the phone")
            if not raw and not remote and now - self.last_packet_t > NO_PACKET_S:
                return "no_packets"
            if self.paused and self.paused_at is not None and now - self.paused_at > PAUSE_STOP_S:
                self.event("pause_idle", "Paused for 20 s: stopping the phone camera")
                return "pause_idle"
            try:
                # no frames are expected while the phone is paused (and for a moment after it resumes)
                skip_poll = remote or now - self._remote_change_t < 3.5
                bad = None if skip_poll else dec.poll()
            except Exception as e:     # noqa: BLE001
                bad = f"error:{e}"
            if bad:
                self.extra_reasons = ["frozen"] if bad == "no_frames" else ["decoder_error"]
                return "decoder:" + bad
            if getattr(dec, "fell_back", False) and not getattr(dec, "_reported", False):
                dec._reported = True
                self.event("decoder_fallback", "VA-API decoder failed; using software decoder")
            # metrics / adaptive
            self.metrics.roll(now)
            for w in self.metrics.drain():
                self.last_window = w
                self.adaptive.on_window(w)
            r = self._policy(now, sess)
            if r:
                return r
            # prefer USB again once it has been back for a while
            if (transports.is_wifi(t.kind) and self.cfg["prefer_usb"] and self.forced_kind != "wifi"
                    and now >= self._next_usb_scan):
                self._next_usb_scan = now + 1.0
                usb = any(x.kind == "usb" and x.phone == t.phone for x in transports.scan(self.adb))
                if not usb:
                    self.usb_seen_since = None
                elif self.usb_seen_since is None:
                    self.usb_seen_since = now
                elif now - self.usb_seen_since >= USB_BACK_S:
                    self.usb_seen_since = None
                    self.event("usb_back", "USB is back: switching from Wi-Fi")
                    return "usb_back"

    def _live_bitrate(self, sess, new_params):
        """Bitrate-only change on a session that can change it live: no restart."""
        old = {k: self.params[k] for k in ("size", "fps", "bitrate")}
        if (new_params["size"], new_params["fps"]) != (old["size"], old["fps"]) or new_params["bitrate"] == old["bitrate"]:
            return False
        if not hasattr(sess, "set_bitrate") or not sess.set_bitrate(bitrate_bps(new_params["bitrate"])):
            return False
        self.params.update(bitrate=new_params["bitrate"])
        self.event("adapt_live", f"bitrate -> {new_params['bitrate']} (no restart)")
        return True

    def _policy(self, now, sess=None):
        """Adaptive and cap decisions.  Returns a restart reason or None."""
        with self.lock:
            info, new_info = self.phone_info, self._info_new
            self._info_new = False
        if new_info:
            changed, escalated, note = self.caps.update(info, now)
            if note:
                self.event("thermal" if "overheat" in note else "battery_low", note, notify=True)
            if changed:
                self.event("cap", f"quality cap L{self.caps.cap} ({self.caps.badge or 'released'})")
        if self.caps.cap != self.applied_cap:
            if self.caps.cap > self.applied_cap or self.adaptive.restart_allowed(now):
                new_params = effective_params(self.cfg, self.adaptive.level, self.caps.cap)
                old = {k: self.params[k] for k in ("size", "fps", "bitrate")}
                self.applied_cap = self.caps.cap
                if new_params != old:
                    if sess is not None and self._live_bitrate(sess, new_params):
                        return None
                    return "cap"
        if self.cfg["adaptive"]:
            lvl, why = self.adaptive.decision(now, self.caps.cap)
            if lvl is not None:
                if sess is not None and why in ("down", "up") and self._live_bitrate(
                        sess, effective_params(self.cfg, self.adaptive.level, self.caps.cap)):
                    self.adaptive.note_restart(now)
                    return None
                self.event("adapt_" + why, f"quality level -> L{max(lvl, self.caps.cap)}")
                return "adapt_" + why
        return None

    # ---------------- status ----------------
    def snapshot(self):
        now = self.clock()
        with self.lock:
            cfg = dict(self.cfg)
            t = self.transport
            sess = self.session
            state = self.state
            paused = self.paused
            info = dict(self.phone_info) if self.phone_info else None
        pump = self.pump
        since_live = None if (pump is None or pump.last_live_t is None) else now - pump.last_live_t
        w = (self.metrics.provisional(now) if sess is not None else None) or self.last_window
        level = self._effective_level()
        if sess is None:
            session_state = "none" if t is None else ("failing" if self.had_stream else "starting")
        else:
            session_state = "up" if self.first_frame_seen else "starting"
        if state in ("reconnecting", "starting"):
            session_state = "failing" if state == "reconnecting" else session_state
        status, reasons = health.compute({
            "has_transport": t is not None, "session": session_state, "since_live_s": since_live,
            "window": w, "fps_target": (self.params or {}).get("fps", cfg["fps"]), "kind": t.kind if t else None,
            "cap_reason": self.caps.reason, "extra_reasons": list(self.extra_reasons),
            "frozen": "frozen" in self.extra_reasons})
        if paused:
            status = "ok" if status in ("stalled",) else status
        standby = None
        if t and t.kind == "usb":
            try:
                standby = next((x.serial for x in transports.scan(self.adb)
                                if transports.is_wifi(x.kind) and x.phone == t.phone), None)
            except Exception:      # noqa: BLE001
                standby = None
        p = self.params or {}
        dec = self.decoder
        label = (dec.name if dec else None)
        phone = None
        if info:
            phone = {"battery_pct": info.get("battery_pct"), "charging": info.get("charging"),
                     "battery_temp_c": info.get("battery_temp_c"), "thermal_status": info.get("thermal_status"),
                     "thermal_label": info.get("thermal_label"), "age_s": round(now - info.get("t", now), 1),
                     "badge": self.caps.badge}
        via = {"usb": "USB", "wifi": "Wi-Fi", "app": "Wi-Fi"}.get(t.kind) if t else None
        via_label = {"usb": "USB", "wifi": "Wi-Fi (adb)", "app": "Wi-Fi (app)"}.get(t.kind) if t else None
        pm = self.pump.pushes if pump else {}
        return {
            "api": 2, "version": VERSION, "state": state,
            "status": state,                                    # v1 name
            "transport": {"kind": t.kind if t else None, "serial": t.serial if t else None, "standby_wifi": standby},
            "settings": {k: cfg[k] for k in ("camera", "res", "fps", "bitrate", "adaptive", "prefer_usb",
                                             "output_res", "decoder", "adb_wifi_standby", "app_wifi", "app_addrs")}
            | {"rotation": self._rotation()},
            "stream": {"level": level, "cap": self.caps.cap, "cap_reason": self.caps.reason,
                       "size": p.get("size_actual") or p.get("size"), "fps_target": p.get("fps"),
                       "bitrate": p.get("bitrate"), "decoder": label, "hw_decode": _hw_info(),
                       "since_s": round(now - self.session_started, 1) if (sess and self.session_started) else 0},
            "output": {"device": cfg["device"] if self.backend.name == "gst" else "virtual camera",
                       "size": f"{self.out_w}x{self.out_h}", "fps": self.out_fps,
                       "frame_source": pump.frame_source if pump else "card",
                       "card": pump.card if pump else None, "restarts": self.output_restarts},
            "health": {"status": status, "reasons": reasons,
                       "fps_src": round(w["fps_src"], 1) if w else None,
                       "fps_out": round(w["fps_out"], 1) if w else None,
                       "latency_ms_p50": _r(w and w["latency_ms_p50"]), "latency_ms_p95": _r(w and w["latency_ms_p95"]),
                       "stalls_5s": w["stalls"] if w else 0, "decode_ms_p95": _r(w and w["decode_ms_p95"]),
                       "rtt_ms": getattr(sess, "rtt_ms", None), "last_gap_ms": self.last_gap_ms, "session_restarts": self.session_restarts,
                       "events": self.events.list()},
            "phone": phone,
            "cameras": cfg.get("cameras", []),
            "camera": cfg["camera"], "res": cfg["res"], "fps": cfg["fps"], "bitrate": cfg["bitrate"],
            "via": via, "via_label": via_label, "paused": paused,
            "app": self._app_block(now), "preview": bool(self.preview and self.backend.name == "gst"),
        }


def _hw_info():
    """VA-API probe verdict for /v2/status (see hwdecode.py)."""
    try:
        from . import hwdecode
        return hwdecode.info()
    except Exception:      # noqa: BLE001
        return {"verdict": "unknown", "detail": "", "probe_enabled": False}


def _app_block(self, now):
    app = self.app
    if app is None:
        return {"enabled": False, "peers": [], "pairing": {"state": "idle", "device": "", "error": None}}
    return {"enabled": app.enabled, "peers": self.app_peers(),
            "pairing": self.pairing.snapshot() if self.pairing else {"state": "idle", "device": "", "error": None}}


def app_peers(self):
    """Discovered phones plus paired ones not currently seen: [{id,name,addr,paired,pair_open,busy,last_seen_s}]."""
    app = self.app
    if app is None:
        return []
    now = app.discovery.clock() if app.discovery else 0
    peers = app.discovery.peers() if app.discovery else {}
    paired = app.store.phones()
    out = []
    backoff = getattr(self, "app_backoff", {})
    for did, p in peers.items():
        b = backoff.get(did) if did in paired else None
        out.append({"id": did, "name": p.name or paired.get(did, {}).get("name", ""), "addr": p.addr, "port": p.port,
                    "paired": did in paired, "pair_open": p.pair_open, "busy": p.busy,
                    "last_seen_s": round(now - p.last_seen, 1),
                    "unreachable": bool(b and b["unreachable"]), "error": b["error"] if b else None,
                    "retry_in_s": max(0.0, round(b["until"] - self.clock(), 1)) if b else None})
    for did, p in paired.items():
        if did not in peers:
            out.append({"id": did, "name": p.get("name", ""), "addr": p.get("addr"), "port": p.get("port"),
                        "paired": True, "pair_open": False, "busy": False, "last_seen_s": None,
                    "unreachable": False, "error": None, "retry_in_s": None})
    return out


def app_start_pair(self, device_id=None, addr=None, *, compare=False):
    """-> (ok, error).  Starts the pairing job against a discovered phone or a manual address."""
    from .app_proto import app_port
    from .discovery import split_addr
    from .pairing import PairingJob
    if self.app is None or not self.cfg.get("app_wifi", True):
        return False, "Wi-Fi via the PhoneCam app is off"
    if self.pairing is None:
        self.pairing = PairingJob(self.app.store)
    host, port = None, None
    if device_id:
        p = (self.app.discovery.peer(device_id) if self.app.discovery else None)
        if p:
            host, port = p.addr, p.port
        else:
            return False, "phone not found: open PhoneCam on the phone"
    elif addr:
        host, port = split_addr(addr, app_port())
    else:
        return False, "device_id or addr required"
    return self.pairing.start(host, port, compare=compare)


def app_pair_code(self, code):
    if self.pairing is None:
        return False, "no pairing in progress"
    return self.pairing.submit_code(code)


def app_pair_cancel(self):
    if self.pairing:
        self.pairing.cancel()
    return True


def app_unpair(self, device_id):
    if self.app is None:
        return []
    return self.app.store.remove(device_id)


Supervisor._app_block, Supervisor.app_peers = _app_block, app_peers
Supervisor.app_start_pair, Supervisor.app_pair_code = app_start_pair, app_pair_code
Supervisor.app_pair_cancel, Supervisor.app_unpair = app_pair_cancel, app_unpair


def _r(v):
    return None if v is None else round(v)


def _fault(self, body):
    """/v2/debug/fault (only reachable with --source fake)."""
    kind = body.get("kind")
    try:
        ms = int(body.get("ms", 1500) or 0)
    except (TypeError, ValueError):
        return False, "ms must be an integer"
    fa = getattr(self.source, "adb", None)
    if fa is None:
        return False, "not a fake source"
    t = self.transport
    phone = fa.phones.get(t.serial) if t else None
    if kind == "drop_link" and phone:
        phone.drop_link(refuse_ms=ms)
    elif kind == "stall" and phone:
        phone.stall(ms)
    elif kind == "usb_unplug":
        fa.unplug("fake-usb")
    elif kind == "usb_plug":
        fa.plug("fake-usb")
    else:
        return False, "kind must be drop_link|stall|usb_unplug|usb_plug (and a live link)"
    return True, None


Supervisor.fault = _fault

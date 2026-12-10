"""phonecam command line: start | toggle | stop | status | pair | phones | unpair | cameras | selftest | repair."""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time

from . import VERSION, adb, client, config, osdeps

STOP_DEADLINE_S = 5.0      # daemon shutdown: after this, give up on stuck threads and os._exit


def _check_output_device(cfg):
    """Daemon start (gst + v4l2sink): self-repair our loopback device without sudo, and never run on a
    device that does not exist.  Returns an error string or None.  May point cfg at /dev/video10 for this
    run only (never saved) when the configured device is gone."""
    from . import loopback
    dev = cfg["device"]
    if not os.path.exists(dev) and dev not in [loopback.device_path(n) for n, _ in loopback.DEVICES]:
        main_dev = loopback.device_path(loopback.DEVICES[0][0])
        if loopback.is_phonecam_device(main_dev):
            print(f"phonecam: {dev} not found; using {main_dev} (Phone Camera) for this run.", flush=True)
            cfg["device"] = dev = main_dev
    if os.environ.get("PHONECAM_LOOPBACK_REPAIR", "1") != "0":
        try:
            r = loopback.ensure_at_start(dev, log=lambda m: print(f"[phonecam] loopback: {m}", flush=True))
        except Exception as e:      # noqa: BLE001
            r = None
            print(f"[phonecam] loopback check failed: {e}", flush=True)
        if r and r["status"] != loopback.OK:
            print(f"[phonecam] loopback: {r['status']}: {r['message']}", flush=True)
            if r["status"] == loopback.REBOOT:
                return r["message"]
    if not os.path.exists(dev):
        return f"{dev} not found. Run 'phonecam repair' (or install.sh)."
    return None


def _exit_watchdog(deadline=STOP_DEADLINE_S, exit_fn=os._exit, log=print):
    """Started when shutdown begins: if cleanup has not finished by the deadline (a thread stuck in a driver),
    drop the pid file and leave with os._exit so the process does not linger as 'stopping'."""
    import threading
    done = threading.Event()

    def watch():
        if done.wait(deadline):
            return
        log(f"[phonecam] shutdown did not finish in {deadline:g} s (a thread is stuck, probably in the video "
            f"driver); forcing exit", flush=True)
        try:
            osdeps.pid_path().unlink()
        except OSError:
            pass
        exit_fn(2)

    threading.Thread(target=watch, daemon=True, name="exit-watchdog").start()
    return done


def read_pid():
    try:
        pid = int(osdeps.pid_path().read_text().strip())
    except (FileNotFoundError, ValueError, OSError):
        return None
    try:
        if osdeps.IS_WINDOWS:
            return pid if client.status() else None
        os.kill(pid, 0)
        try:     # a recycled pid must not be mistaken for us (stop would SIGTERM a stranger)
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if b"phonecam" not in f.read():
                    return None
        except OSError:
            pass
        return pid
    except (ProcessLookupError, PermissionError, OSError):
        return None


def apply_args(cfg, args):
    changes = {k: getattr(args, k) for k in ("camera", "res", "fps", "bitrate", "output_res", "decoder", "rotation")
               if getattr(args, k, None) is not None}
    new, err, _f = config.validate(changes, cfg.get("cameras", []))
    if err:
        sys.exit(f"phonecam: {err}")
    for key in ("device", "wifi"):
        if getattr(args, key, None):
            new[key] = getattr(args, key)
    if getattr(args, "no_adaptive", False):
        new["adaptive"] = False
    if getattr(args, "adb_wifi_standby", None):
        new["adb_wifi_standby"] = args.adb_wifi_standby == "on"
    if getattr(args, "no_app", False):
        new["app_wifi"] = False
    if getattr(args, "app_addr", None):
        addrs = list(dict.fromkeys(list(cfg.get("app_addrs", [])) + list(args.app_addr)))
        v, err, _f = config.validate({"app_addrs": addrs})
        if err:
            sys.exit(f"phonecam: {err}")
        new["app_addrs"] = v["app_addrs"]
    persist = getattr(args, "source", "server") != "fake"
    cfg.update(new)
    if persist and new:
        config.save_config(cfg)


def cmd_start(args):
    if read_pid():
        print("PhoneCam is already running (use 'phonecam stop').")
        return 1
    from .media import get_backend
    from .supervisor import Supervisor
    from . import control, transports
    cfg = config.load_config()
    apply_args(cfg, args)
    source_kind = args.source
    fake_adb = None
    try:
        backend = get_backend()
    except ImportError as e:
        print(f"phonecam: media backend unavailable: {e}")
        return 1
    if source_kind == "fake":
        from .fake import FakeAdb, FakeSource
        fake_adb = FakeAdb()
        source, adb_backend = FakeSource(fake_adb), fake_adb
    elif source_kind == "legacy":
        from .legacy_source import LegacySource
        source, adb_backend = LegacySource(cfg), transports.RealAdb()
    else:
        from .server_session import ServerSource
        if not osdeps.scrcpy_server_path():
            if not cfg.get("app_wifi", True):
                print("phonecam: scrcpy-server not found. Run install.sh / install.ps1 first.")
                return 1
            print("phonecam: scrcpy-server not found: USB and adb Wi-Fi are unavailable, running app-only "
                  "(Wi-Fi via the PhoneCam app). Run install.sh / install.ps1 for USB.")
        source, adb_backend = ServerSource(), transports.RealAdb()
    stack, fake_app = None, None
    if source_kind != "legacy":
        from .app_source import AppStack
        from .pairing import PairStore
        kw = {}
        extra = []
        if source_kind == "fake" and args.fake_app:
            from .fake_app import FakeAppPhone, openssl_available
            if not openssl_available():
                print("phonecam: --fake-app needs the openssl command to create a test certificate")
                return 1
            fake_app = FakeAppPhone(stream="x264", name="FakeApp")
            fake_app.reopen = True
            fake_app.on_code = lambda c: print(f"[fake-app] pairing code: {c}", flush=True)
            fake_app.open_pairing()
            kw = dict(probe_port=fake_app.disc_port, broadcast=False, probe_every=1.0)
            extra = ["127.0.0.1"]
        stack = AppStack(PairStore(), lambda: list(cfg.get("app_addrs", [])) + extra, kw)
        source = transports.CompositeSource(source, stack.source)
        adb_backend = transports.CompositeBackend(adb_backend, stack.backend)
    port = osdeps.control_port()
    sink = args.sink or ("v4l2sink" if backend.name == "gst" else "vcam")
    if backend.name == "gst" and sink == "v4l2sink":
        err = _check_output_device(cfg)
        if err:
            print(f"phonecam: {err}")
            return 1
    sup = Supervisor(cfg, source, backend, adb_backend, sink=sink, persist=source_kind != "fake",
                     preview=not args.no_preview, debug_faults=source_kind == "fake", port=port, app=stack)
    osdeps.runtime_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        sup.start()
    except Exception as e:     # noqa: BLE001
        print(f"phonecam: cannot open the output: {e}")
        if stack:
            stack.stop()
        if backend.name == "av" and args.open_ui:      # Windows exe: explain it in the web UI, not a console
            again = _serve_setup_needed(port, str(e), getattr(e, "kind", "output"))
            return cmd_start(args) if again else 1
        return 1
    try:
        server = control.start_server(sup, port)
    except OSError as e:
        print(f"phonecam: control port {port} unavailable: {e}")
        sup.stop()
        return 1
    osdeps.pid_path().write_text(str(os.getpid()))

    def handle_stop(*_):
        sup.stopping = True
        sup.wake.set()

    signal.signal(signal.SIGINT, handle_stop)
    if hasattr(signal, "SIGTERM") and not osdeps.IS_WINDOWS:
        signal.signal(signal.SIGTERM, handle_stop)
    print(f"[phonecam] {VERSION} running ({source_kind} source, {backend.name} media), "
          f"control http://127.0.0.1:{port}/", flush=True)
    if args.open_ui:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}/")
    try:
        while not sup.stopping:
            time.sleep(0.2)
    finally:
        finished = _exit_watchdog()
        try:
            from . import hwdecode
            hwdecode.abort_probe()
        except Exception:      # noqa: BLE001
            pass
        sup.stop()
        server.shutdown()
        if fake_adb:
            fake_adb.close()
        if fake_app:
            fake_app.close()
        try:
            osdeps.pid_path().unlink()
        except OSError:
            pass
        finished.set()
    print("[phonecam] stopped", flush=True)
    return 0


def cmd_toggle(args):
    if read_pid():
        return cmd_stop(args)
    osdeps.runtime_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    env = dict(os.environ)
    if osdeps.frozen():
        cmd = [sys.executable, "start"]
    else:
        cmd = [sys.executable, "-m", "phonecam_core.cli", "start"]
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = here + os.pathsep + env.get("PYTHONPATH", "")
    with open(osdeps.log_path(), "ab") as log:
        subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=env, **osdeps.detached_flags())
    print(f"PhoneCam started in the background (log: {osdeps.log_path()}).")
    return 0


def cmd_stop(_args):
    pid = read_pid()
    if not pid:
        print("PhoneCam is not running.")
        return 0
    if osdeps.IS_WINDOWS:
        client.action("quit")
    else:
        os.kill(pid, signal.SIGTERM)
    for _ in range(int((STOP_DEADLINE_S + 2) * 10)):
        if not read_pid():
            break
        time.sleep(0.1)
    else:
        if osdeps.IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, **osdeps.popen_flags())
        else:
            state = _proc_state(pid)
            if state in ("D", "Z"):
                print(f"PhoneCam (pid {pid}) did not stop: it is stuck in the kernel (state {state}), probably after "
                      f"a graphics driver hang. Only a reboot will release the camera.")
            else:
                print(f"PhoneCam (pid {pid}) did not stop within {STOP_DEADLINE_S + 2:g} s. "
                      f"Try again, or run: kill -9 {pid}")
            return 1
    print("PhoneCam stopped.")
    return 0


def _proc_state(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
        return data[data.rindex(")") + 2:].split()[0]
    except (OSError, ValueError, IndexError):
        return None


def cmd_repair(_args):
    """Check and repair the virtual cameras without sudo (v4l2loopback-ctl via /dev/v4l2loopback)."""
    if osdeps.IS_WINDOWS:
        print("Nothing to repair on Windows.")
        return 0
    from . import loopback
    pid = read_pid()
    r = loopback.repair(exclude=(pid,) if pid else (), log=lambda m: print(f"  {m}"))
    print(loopback.describe(r))
    return loopback.EXIT.get(r["status"], 1)


def cmd_status(_args):
    cfg = config.load_config()
    pid = read_pid()
    print(f"Running:   {'yes (pid %d)' % pid if pid else 'no'}")
    st = client.status() if pid else None
    if st:
        print(f"State:     {st['state']}  health={st['health']['status']} {st['health']['reasons']}")
        print(f"Transport: {st.get('via_label') or st['transport']['kind']} {st['transport']['serial']}  "
              f"standby wifi: {st['transport']['standby_wifi']}")
        s = st["stream"]
        print(f"Stream:    L{s['level']} (cap {s['cap']}) {s['size']} @ {s['fps_target']} {s['bitrate']} via {s['decoder']}"
              + (f"  (VA-API probe: {s['hw_decode']['verdict']})" if s.get("hw_decode") else ""))
        print(f"Output:    {st['output']['device']} {st['output']['size']} source={st['output']['frame_source']}")
        h = st["health"]
        print(f"Link:      latency p95 {h['latency_ms_p95']} ms, fps {h['fps_src']}->{h['fps_out']}, last gap {h['last_gap_ms']} ms"
              + (f", rtt {h['rtt_ms']} ms" if h.get("rtt_ms") is not None else ""))
        for p in (st.get("app") or {}).get("peers", []):
            print(f"App phone: {p['name'] or p['id'][:8]} {p['addr'] or '-'} {_peer_state(p)}")
    else:
        print(f"scrcpy-server: {osdeps.scrcpy_server_path() or 'NOT FOUND (run install)'}")
        for serial, usb in adb.list_devices():
            print(f"Phone:     {serial} via {'USB' if usb else 'Wi-Fi'}")
    print(f"Settings:  camera {cfg['camera']}, {cfg['res']}, {cfg['fps']} fps, {cfg['bitrate']}bps, "
          f"adaptive={cfg['adaptive']}")
    return 0


def _peer_state(p):
    if p["paired"]:
        return "paired" + (", in use" if p.get("busy") else "") + ("" if p.get("last_seen_s") is not None else ", not seen")
    return "ready to pair" if p.get("pair_open") else "not paired (open 'Pair new computer' in the app)"


def _discover_local(store, seconds=3.0, addrs=()):
    """Run a discovery for a few seconds without the daemon.  -> (Discovery, peers dict)."""
    from .discovery import Discovery
    d = Discovery(addrs_fn=lambda: list(addrs), store=store)
    d.start()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.1)
    return d, d.peers()


def cmd_phones(_args):
    cfg = config.load_config()
    if read_pid():
        obj = client.app_peers()
        peers = (obj or {}).get("peers", [])
    else:
        from .pairing import PairStore
        store = PairStore()
        d, found = _discover_local(store, 2.0, cfg.get("app_addrs", []))
        d.stop()
        paired = store.phones()
        peers = [{"id": i, "name": p.name, "addr": p.addr, "paired": i in paired, "pair_open": p.pair_open,
                  "busy": p.busy, "last_seen_s": 0} for i, p in found.items()]
        peers += [{"id": i, "name": p.get("name", ""), "addr": p.get("addr"), "paired": True, "pair_open": False,
                   "busy": False, "last_seen_s": None} for i, p in paired.items() if i not in found]
    if not peers:
        print("No PhoneCam phones found. Open the PhoneCam app on the phone (same Wi-Fi, not a guest network).")
        return 1
    for p in peers:
        print(f"{p['id'][:8]}  {p['name'] or '-':<18} {p['addr'] or '-':<16} {_peer_state(p)}")
    return 0


def cmd_unpair(args):
    if not args.all and not args.id:
        print("phonecam: give an id prefix (see 'phonecam phones') or --all")
        return 2
    key = "all" if args.all else args.id
    if read_pid():
        code, obj = client.request("/v2/app/unpair", {"device_id": key})
        removed = (obj or {}).get("removed", []) if code == 200 else []
    else:
        from .pairing import PairStore
        removed = PairStore().remove(key)
    if not removed:
        print("No matching paired phone.")
        return 1
    print(f"Unpaired {len(removed)} phone(s). Tap Forget in the PhoneCam app too.")
    return 0


def _ask_code():
    try:
        return input("Type the 6-digit code shown on the phone: ").strip()
    except EOFError:
        return None


PAIR_EXIT = {"wrong_code": 2, "denied": 2, "cancelled": 2}


def cmd_pair(args):
    from .app_proto import app_port
    from .discovery import split_addr
    cfg = config.load_config()
    daemon = read_pid() is not None
    store = None
    host = port = device_id = None
    if args.addr:
        if not config.valid_app_addr(args.addr):
            print(f"phonecam: bad address '{args.addr}' (use IP or IP:PORT)")
            return 1
        host, port = split_addr(args.addr, app_port())
    else:
        print("Looking for phones with an open pairing window (3 s)...")
        if daemon:
            client.request("/v2/app/probe", {})
            time.sleep(3.0)
            peers = (client.app_peers() or {}).get("peers", [])
            cands = [p for p in peers if p["pair_open"] and not p["paired"]]
        else:
            from .pairing import PairStore
            store = PairStore()
            d, found = _discover_local(store, 3.0, cfg.get("app_addrs", []))
            d.stop()
            cands = [{"id": i, "name": p.name, "addr": p.addr, "port": p.port} for i, p in found.items() if p.pair_open]
        if not cands:
            print("No phone is ready to pair. In the PhoneCam app tap 'Pair new computer', keep both on the same "
                  "Wi-Fi (not a guest network), or give --addr IP[:PORT].")
            return 1
        pick = cands[0]
        if len(cands) > 1:
            for n, c in enumerate(cands, 1):
                print(f"  {n}) {c['name'] or c['id'][:8]} {c['addr']}")
            try:
                pick = cands[int(input("Which phone? ").strip()) - 1]
            except (ValueError, IndexError, EOFError):
                print("phonecam: no phone chosen")
                return 1
        host, port, device_id = pick["addr"], pick.get("port") or app_port(), pick["id"]
        print(f"Found '{pick['name'] or pick['id'][:8]}' at {host}.")
    if daemon:
        return _pair_via_daemon(device_id, f"{host}:{port}" if not device_id else None)
    from .pairing import PairError, PairStore, pair
    store = store or PairStore()

    def on_state(name, **_k):
        if name == "confirmed":
            print("Code correct. Tap Allow on the phone...")
    try:
        did = pair(host, port, lambda _i: _ask_code(), store, on_state=on_state)
    except PairError as e:
        print(f"phonecam: {e}")
        return PAIR_EXIT.get(e.code, 1)
    print(f"Paired with {store.get(did)['name'] or did[:8]}.")
    return 0


def _pair_via_daemon(device_id, addr):
    body = {"device_id": device_id} if device_id else {"addr": addr}
    code, obj = client.request("/v2/app/pair", body)
    if code != 200:
        print(f"phonecam: {(obj or {}).get('error', 'the daemon is not reachable')}")
        return 1
    sent = False
    end = time.monotonic() + 130
    while time.monotonic() < end:
        st = (client.status() or {}).get("app", {}).get("pairing", {})
        state = st.get("state")
        if state == "code" and not sent:
            typed = _ask_code()
            if not typed:
                client.request("/v2/app/pair/cancel", {})
                return 2
            c, o = client.request("/v2/app/pair/code", {"code": typed})
            if c != 200:
                print(f"phonecam: {(o or {}).get('error')}")
                client.request("/v2/app/pair/cancel", {})
                return 2
            sent = True
        elif state == "confirmed":
            print("Code correct. Tap Allow on the phone...")
            while time.monotonic() < end and (client.status() or {}).get("app", {}).get("pairing", {}).get("state") == "confirmed":
                time.sleep(0.3)
            continue
        elif state == "done":
            print(f"Paired with {st.get('device') or 'the phone'}.")
            return 0
        elif state == "failed":
            err = st.get("error") or "pairing failed"
            print(f"phonecam: {err}")
            return 2 if ("Wrong code" in err or "Denied" in err or "cancel" in err.lower()) else 1
        time.sleep(0.3)
    print("phonecam: timed out")
    return 1


def cmd_cameras(_args):
    cfg = config.load_config()
    devs = adb.list_devices()
    if not devs or not osdeps.scrcpy_path():
        print("Need a connected phone and scrcpy installed.")
        return 1
    serial = next((s for s, usb in devs if usb), devs[0][0])
    cams = adb.query_cameras(serial)
    if cams:
        cfg["cameras"] = cams
        config.save_config(cfg)
    for c in cams:
        print(f"  --camera {c['id']}: {c['label']}, max {c['size']}, fps {c['fps']}")
    return 0 if cams else 1


def cmd_selftest(_args):
    rows = []

    def row(name, ok, detail=""):
        rows.append((name, "ok" if ok else "FAIL", detail))

    row("adb", shutil.which(osdeps.adb_path()) is not None or os.path.exists(osdeps.adb_path()), osdeps.adb_path())
    jar = osdeps.scrcpy_server_path()
    row("scrcpy-server jar", bool(jar), jar or "not found")
    try:
        from .media import get_backend
        b = get_backend()
        row(f"media backend ({b.name})", True)
        if b.name == "gst":
            for e in ("appsrc", "appsink", "h264parse", "avdec_h264", "v4l2sink", "shmsink", "textoverlay",
                      "videoconvertscale", "tee"):
                row(f"gst element {e}", b.has_element(e))
            row("gst element vah264dec (optional)", True, "present" if b.has_element("vah264dec") else "missing: software decode")
            from . import hwdecode
            hi = hwdecode.info()
            row("VA-API decode probe (optional)", True,
                {"safe": "passed: decoder=auto may use VA", "unsafe": "failed: software decode",
                 "probing": "running", "unknown": "not run yet: software decode until it passes"}.get(hi["verdict"], hi["verdict"])
                + (f" ({hi['detail']})" if hi["detail"] else ""))
    except ImportError as e:
        row("media backend", False, str(e))
    cfg = config.load_config()
    if not osdeps.IS_WINDOWS:
        from . import loopback
        row(f"output {cfg['device']}", os.path.exists(cfg["device"]), "")
        for st in loopback.check():
            prob = st["problem"]
            row(f"virtual camera {st['path']}", prob is None,
                "ok" if prob is None else f"{prob.replace('_', ' ')}: run 'phonecam repair'")
    import socket
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", osdeps.control_port()))
        free = True
    except OSError:
        free = False
    finally:
        s.close()
    row(f"port {osdeps.control_port()} free", free, "" if free else "in use (PhoneCam running?)")
    for name, status, detail in rows:
        print(f"{name:<36} {status:<5} {detail}")
    return 0 if all(r[1] == "ok" for r in rows) else 1


def _serve_setup_needed(port, error, kind, open_ui=True, wait=True):
    """Keep the web UI up with the start error (e.g. no virtual camera) until Quit or Try again.
    -> True when the user asked to try again."""
    from . import control
    state = control.SetupNeeded(error, kind)
    try:
        server = control.start_server(state, port)
    except OSError as e:
        print(f"phonecam: control port {port} unavailable: {e}")
        return False
    if open_ui:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{port}/")
    if not wait:
        return server, state
    try:
        while not state.stopping:
            time.sleep(0.2)
    except KeyboardInterrupt:
        state.retry = False
    finally:
        server.shutdown()
        server.server_close()
    return state.retry


def cmd_vcam(args):
    from . import winvcam
    if args.action == "status":
        st = winvcam.status()
        print(f"PhoneCam camera (Unity Capture): {'installed' if st['unitycapture'] else 'not installed'}"
              f"{'' if st['bundled'] else ' (filter not bundled)'}")
        print(f"OBS Virtual Camera: {'installed' if st['obs'] else 'not installed'}")
        return 0 if not st["missing"] else 1
    unregister = args.action == "unregister"
    if args.elevated:
        ok, msg = winvcam.run_regsvr32(unregister)
    else:
        ok, msg = winvcam.register(unregister)
    print(msg if ok else f"phonecam: {msg}")
    return 0 if ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="phonecam", description="Use your Android phone as a webcam.")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("start", help="run in the foreground")
    s.add_argument("--camera", help="camera id from 'phonecam cameras'")
    s.add_argument("--res", choices=list(config.RES_TO_SIZE))
    s.add_argument("--fps", type=int, choices=list(config.ALLOWED_FPS))
    s.add_argument("--bitrate", choices=list(config.ALLOWED_BITRATES))
    s.add_argument("--output-res", dest="output_res", choices=list(config.OUTPUT_SIZE))
    s.add_argument("--decoder", choices=list(config.DECODERS))
    s.add_argument("--rotation", type=int, choices=list(config.ROTATIONS),
                   help="rotate the picture clockwise (degrees); the output size stays the same")
    s.add_argument("--no-adaptive", action="store_true")
    s.add_argument("--device", help="v4l2loopback device, default /dev/video10")
    s.add_argument("--wifi", metavar="IP:PORT", help="wireless debugging connect address")
    s.add_argument("--adb-wifi-standby", dest="adb_wifi_standby", choices=["on", "off"],
                   help="keep an adb wireless-debugging link warm while on USB (default off; needs Developer options)")
    s.add_argument("--no-app", dest="no_app", action="store_true",
                   help="do not use the PhoneCam app over Wi-Fi (saved)")
    s.add_argument("--app-addr", dest="app_addr", action="append", metavar="IP[:PORT]",
                   help="also look for the phone at this address (saved; repeatable)")
    s.add_argument("--fake-app", dest="fake_app", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--source", choices=["server", "legacy", "fake"], default="server")
    s.add_argument("--sink", choices=["v4l2sink", "appsink", "fakesink"], help=argparse.SUPPRESS)
    s.add_argument("--no-preview", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--open-ui", action="store_true", help="open the web UI in the browser")
    sub.add_parser("toggle", help="start in background, or stop if running")
    sub.add_parser("stop", help="stop the background instance")
    sub.add_parser("status", help="show status")
    pp = sub.add_parser("pair", help="pair this computer with the PhoneCam app (Wi-Fi without Developer options)")
    pp.add_argument("--addr", metavar="IP[:PORT]", help="phone address when discovery is blocked")
    sub.add_parser("phones", help="list discovered and paired phones")
    up = sub.add_parser("unpair", help="forget a paired phone")
    up.add_argument("id", nargs="?", help="id prefix from 'phonecam phones'")
    up.add_argument("--all", action="store_true")
    sub.add_parser("cameras", help="list the phone's cameras")
    sub.add_parser("selftest", help="check the installation")
    sub.add_parser("repair", help="check and repair the virtual cameras (no sudo)")
    vc = sub.add_parser("vcam", help="Windows: install or remove the PhoneCam virtual camera (asks for permission)")
    vc.add_argument("action", choices=["status", "register", "unregister"])
    vc.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    handlers = {"start": cmd_start, "toggle": cmd_toggle, "stop": cmd_stop, "status": cmd_status,
                "cameras": cmd_cameras, "selftest": cmd_selftest, "pair": cmd_pair, "phones": cmd_phones,
                "unpair": cmd_unpair, "repair": cmd_repair, "vcam": cmd_vcam}
    if not args.cmd:
        p.print_help()
        return 0
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

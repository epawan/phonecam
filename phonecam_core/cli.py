"""phonecam command line: start | toggle | stop | status | cameras | selftest."""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time

from . import VERSION, adb, client, config, osdeps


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
    changes = {k: getattr(args, k) for k in ("camera", "res", "fps", "bitrate", "output_res", "decoder")
               if getattr(args, k, None) is not None}
    new, err, _f = config.validate(changes, cfg.get("cameras", []))
    if err:
        sys.exit(f"phonecam: {err}")
    for key in ("device", "wifi"):
        if getattr(args, key, None):
            new[key] = getattr(args, key)
    if getattr(args, "no_adaptive", False):
        new["adaptive"] = False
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
            print("phonecam: scrcpy-server not found. Run install.sh / install.ps1 first.")
            return 1
        source, adb_backend = ServerSource(), transports.RealAdb()
    port = osdeps.control_port()
    sink = args.sink or ("v4l2sink" if backend.name == "gst" else "vcam")
    if backend.name == "gst" and sink == "v4l2sink" and not os.path.exists(cfg["device"]):
        print(f"phonecam: {cfg['device']} not found. Run install.sh (or: sudo modprobe v4l2loopback).")
        return 1
    sup = Supervisor(cfg, source, backend, adb_backend, sink=sink, persist=source_kind != "fake",
                     preview=not args.no_preview, debug_faults=source_kind == "fake", port=port)
    osdeps.runtime_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        sup.start()
    except Exception as e:     # noqa: BLE001
        print(f"phonecam: cannot open the output: {e}")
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
        sup.stop()
        server.shutdown()
        if fake_adb:
            fake_adb.close()
        try:
            osdeps.pid_path().unlink()
        except OSError:
            pass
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
    for _ in range(50):
        if not read_pid():
            break
        time.sleep(0.1)
    else:
        if osdeps.IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, **osdeps.popen_flags())
    print("PhoneCam stopped.")
    return 0


def cmd_status(_args):
    cfg = config.load_config()
    pid = read_pid()
    print(f"Running:   {'yes (pid %d)' % pid if pid else 'no'}")
    st = client.status() if pid else None
    if st:
        print(f"State:     {st['state']}  health={st['health']['status']} {st['health']['reasons']}")
        print(f"Transport: {st['transport']['kind']} {st['transport']['serial']}  standby wifi: {st['transport']['standby_wifi']}")
        s = st["stream"]
        print(f"Stream:    L{s['level']} (cap {s['cap']}) {s['size']} @ {s['fps_target']} {s['bitrate']} via {s['decoder']}")
        print(f"Output:    {st['output']['device']} {st['output']['size']} source={st['output']['frame_source']}")
        h = st["health"]
        print(f"Link:      latency p95 {h['latency_ms_p95']} ms, fps {h['fps_src']}->{h['fps_out']}, last gap {h['last_gap_ms']} ms")
    else:
        print(f"scrcpy-server: {osdeps.scrcpy_server_path() or 'NOT FOUND (run install)'}")
        for serial, usb in adb.list_devices():
            print(f"Phone:     {serial} via {'USB' if usb else 'Wi-Fi'}")
    print(f"Settings:  camera {cfg['camera']}, {cfg['res']}, {cfg['fps']} fps, {cfg['bitrate']}bps, "
          f"adaptive={cfg['adaptive']}")
    return 0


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
    except ImportError as e:
        row("media backend", False, str(e))
    cfg = config.load_config()
    if not osdeps.IS_WINDOWS:
        row(f"output {cfg['device']}", os.path.exists(cfg["device"]), "")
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
    s.add_argument("--no-adaptive", action="store_true")
    s.add_argument("--device", help="v4l2loopback device, default /dev/video10")
    s.add_argument("--wifi", metavar="IP:PORT", help="wireless debugging connect address")
    s.add_argument("--source", choices=["server", "legacy", "fake"], default="server")
    s.add_argument("--sink", choices=["v4l2sink", "appsink", "fakesink"], help=argparse.SUPPRESS)
    s.add_argument("--no-preview", action="store_true", help=argparse.SUPPRESS)
    s.add_argument("--open-ui", action="store_true", help="open the web UI in the browser")
    sub.add_parser("toggle", help="start in background, or stop if running")
    sub.add_parser("stop", help="stop the background instance")
    sub.add_parser("status", help="show status")
    sub.add_parser("cameras", help="list the phone's cameras")
    sub.add_parser("selftest", help="check the installation")
    args = p.parse_args(argv)
    handlers = {"start": cmd_start, "toggle": cmd_toggle, "stop": cmd_stop, "status": cmd_status,
                "cameras": cmd_cameras, "selftest": cmd_selftest}
    if not args.cmd:
        p.print_help()
        return 0
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

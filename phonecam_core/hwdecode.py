"""Hardware (VA-API) decode safety.

A VA-API hang can wedge the GPU driver in the kernel and leave the process unkillable while it holds the
virtual camera.  So the daemon never runs VA unless a probe, run in a SEPARATE child process with a hard
timeout, proved it works on this machine.  The verdict is cached per machine (GPU driver + GStreamer version +
kernel release) in <config dir>/hwdecode.json.  Unknown machine => software decode now, probe in the
background, VA from the next start if it passed.  A hung probe child is abandoned, never waited for.
"""
import json
import os
import subprocess
import sys
import textwrap
import threading
import time

from . import osdeps

PROBE_TIMEOUT_S = 8.0
PENDING_STALE_S = 30.0
SAFE, UNSAFE, PENDING = "safe", "unsafe", "pending"

PROBE_CODE = textwrap.dedent(r'''
    import sys
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    for el in ("vah264dec", "vapostproc"):
        if Gst.ElementFactory.find(el) is None:
            print("NO_ELEMENT " + el); sys.exit(3)
    enc = next((e for e in ("x264enc", "openh264enc") if Gst.ElementFactory.find(e)), None)
    if enc is None:
        print("NO_ENCODER"); sys.exit(4)
    p = Gst.parse_launch("videotestsrc num-buffers=15 ! video/x-raw,width=320,height=240,framerate=30/1 ! " + enc +
                         " ! h264parse ! vah264dec ! vapostproc ! video/x-raw,format=I420 ! fakesink name=s")
    p.set_state(Gst.State.PLAYING)
    m = p.get_bus().timed_pop_filtered(6 * Gst.SECOND, Gst.MessageType.ERROR | Gst.MessageType.EOS)
    ok = m is not None and m.type == Gst.MessageType.EOS
    if m is not None and m.type == Gst.MessageType.ERROR:
        print("ERROR " + m.parse_error()[0].message)
    p.set_state(Gst.State.NULL)
    print("VA_OK" if ok else "VA_FAIL")
    sys.exit(0 if ok else 1)
''')

_lock = threading.Lock()
_key_cache = None
_child = None          # the running probe Popen (so shutdown can kill it)
_started = False       # a background probe was already started in this process


def cache_path():
    return osdeps.config_dir() / "hwdecode.json"


def probe_enabled():
    return os.environ.get("PHONECAM_HWPROBE", "1") != "0" and sys.platform.startswith("linux")


def _gst_version():
    try:
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        return Gst.version_string()
    except Exception:      # noqa: BLE001
        return "nogst"


def _gpu_drivers():
    out = []
    try:
        for d in sorted(os.listdir("/sys/class/drm")):
            if d.startswith("card") and "-" not in d:
                link = f"/sys/class/drm/{d}/device/driver"
                try:
                    vendor = open(f"/sys/class/drm/{d}/device/vendor").read().strip()
                except OSError:
                    vendor = "?"
                out.append(f"{os.path.basename(os.readlink(link))}:{vendor}" if os.path.islink(link) else f"none:{vendor}")
    except OSError:
        pass
    return ",".join(out) or "nogpu"


def machine_key():
    global _key_cache
    if _key_cache is None:
        _key_cache = f"{_gpu_drivers()}|{_gst_version()}|{os.uname().release}"
    return _key_cache


def _read():
    try:
        with open(cache_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(verdict, detail=""):
    p = cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"key": machine_key(), "verdict": verdict, "detail": detail,
                                   "t": time.time(), "pid": os.getpid()}))
        os.replace(tmp, p)
    except OSError:
        pass


def _clear_pending():
    d = _read()
    if d.get("verdict") == PENDING and d.get("key") == machine_key():
        try:
            cache_path().unlink()
        except OSError:
            pass


def verdict():
    """-> 'safe' | 'unsafe' | 'probing' | None (never probed on this machine)."""
    d = _read()
    if d.get("key") != machine_key():
        return None
    v = d.get("verdict")
    if v in (SAFE, UNSAFE):
        return v
    if v == PENDING:
        age = time.time() - float(d.get("t", 0))
        if age < PENDING_STALE_S and (d.get("pid") == os.getpid() or _pid_alive(d.get("pid"))):
            return "probing"
        return UNSAFE      # a probe started and never reported: it hung or took the machine down
    return None


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (TypeError, ValueError, OSError):
        return False


def info():
    """Status/selftest dict."""
    d = _read()
    v = verdict()
    detail = d.get("detail", "") if d.get("key") == machine_key() else ""
    if v == UNSAFE and not detail and d.get("verdict") == PENDING:
        detail = "a previous probe never finished"
    return {"verdict": v or "unknown", "detail": detail, "probe_enabled": probe_enabled()}


def run_probe(timeout=PROBE_TIMEOUT_S, popen=subprocess.Popen, clock=time.monotonic, record=True):
    """Run the VA probe in a child process.  Blocks at most `timeout` (+ tiny slack); a hung child is abandoned
    (killed best-effort, never waited on).  Returns (verdict, detail) and caches it."""
    global _child
    if record:
        _write(PENDING, "probe running")
    try:
        proc = popen([sys.executable, "-I", "-c", PROBE_CODE], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        v, detail = UNSAFE, f"cannot start probe: {e}"
        if record:
            _write(v, detail)
        return v, detail
    _child = proc
    out = {}
    done = threading.Event()

    def reader():
        try:
            out["text"] = proc.stdout.read()
            out["rc"] = proc.wait()
        except Exception:      # noqa: BLE001
            pass
        finally:
            done.set()

    threading.Thread(target=reader, daemon=True).start()
    finished = done.wait(timeout)
    _child = None
    if not finished:
        try:
            proc.kill()
        except OSError:
            pass
        v, detail = UNSAFE, f"VA-API probe did not finish in {timeout:g} s"
    else:
        text = out.get("text", b"")
        text = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text)
        rc = out.get("rc")
        if rc == 0 and "VA_OK" in text:
            v, detail = SAFE, "decoded test video with vah264dec"
        elif rc in (3, 4):      # not unsafe, just not testable: stay on software, but don't keep probing
            v, detail = UNSAFE, text.strip() or "VA-API elements unavailable"
        else:
            v, detail = UNSAFE, (text.strip().splitlines() or [f"probe failed (exit {rc})"])[-1]
    if record:
        _write(v, detail)
    return v, detail


def start_background_probe(**kw):
    """Probe once per process, in a thread, only on a machine with no verdict.  Never blocks."""
    global _started
    if not probe_enabled():
        return False
    with _lock:
        if _started or verdict() is not None:
            return False
        _started = True
    threading.Thread(target=run_probe, kwargs=kw, daemon=True, name="va-probe").start()
    return True


def abort_probe():
    """Daemon shutdown: kill a running probe child and drop its pending marker (an interrupted probe is not a verdict)."""
    global _child
    c, _child = _child, None
    if c is not None:
        try:
            c.kill()
        except OSError:
            pass
        _clear_pending()


def choose(mode):
    """'va' | 'sw' for the in-process decoder.  Explicit modes are honoured; auto needs a proven-safe verdict."""
    if mode == "va":
        return "va"
    if mode == "sw":
        return "sw"
    v = verdict()
    if v == SAFE:
        return "va"
    if v is None:
        start_background_probe()
    return "sw"


def explicit_va_warning(mode):
    if mode == "va" and verdict() == UNSAFE:
        return "decoder=va but the VA-API probe failed on this machine (it can hang the GPU driver); use auto or sw"
    return None

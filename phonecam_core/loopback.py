"""Self-repair of the v4l2loopback virtual cameras without sudo.

Uses `v4l2loopback-ctl` (package v4l2loopback-utils) through /dev/v4l2loopback, which is root:video 0660, so
members of group `video` can add and delete devices.  A device is never deleted while any process holds it
open; the holder is reported instead (and a reboot is advised when the holder is a zombie or stuck in the
kernel, e.g. after a GPU driver hang).
"""
import os
import re
import shutil
import struct
import subprocess
import time

CONTROL = "/dev/v4l2loopback"
DEVICES = [(10, "Phone Camera"), (11, "PhoneCam internal (do not select)")]
SUDO_CMD = "sudo modprobe -r v4l2loopback && sudo modprobe v4l2loopback"

OK, REPAIRED, BUSY, NO_ACCESS, NO_CTL, FAILED, REBOOT = "ok", "repaired", "busy", "no_access", "no_ctl", "failed", "reboot"
EXIT = {OK: 0, REPAIRED: 0, FAILED: 1, BUSY: 1, NO_ACCESS: 3, NO_CTL: 3, REBOOT: 4}

_STUCK_THREAD = re.compile(r":(rcs|bcs|vcs|vecs|ccs)\d+$")     # i915 engine threads named like "python3:rcs0"
VIDIOC_QUERYCAP = 0x80685600
CAP_CAPTURE, CAP_OUTPUT, CAP_DEVICE_CAPS = 0x1, 0x2, 0x80000000


def name_matches(actual, want):
    """True when the kernel name is ours.  Tolerates the stray quotes an old modprobe.d line
    (card_label="Phone Camera","...") left in the label, e.g. 'Phone Camera"'."""
    if actual is None:
        return True
    norm = lambda x: x.strip().strip('"').strip("'").strip()     # noqa: E731
    return norm(actual) == norm(want)


def device_path(nr):
    return f"/dev/video{nr}"


def sys_name(nr, sysfs="/sys/class/video4linux"):
    try:
        with open(f"{sysfs}/video{nr}/name") as f:
            return f.read().strip()
    except OSError:
        return None


def query_caps(path):
    """-> device capability bits or None.  Short read-only open; only call when nobody holds the device."""
    import fcntl      # Linux only: imported lazily (Windows builds import this module)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        buf = bytearray(104)
        fcntl.ioctl(fd, VIDIOC_QUERYCAP, buf)
        _drv, _card, _bus, _ver, caps, dcaps = struct.unpack_from("16s32s32sIII", buf)
        return dcaps if caps & CAP_DEVICE_CAPS else caps
    except OSError:
        return None
    finally:
        os.close(fd)


def holders(path, proc="/proc", exclude=()):
    """Processes (of this user; others are invisible) that have `path` open.
    -> [{pid, comm, state, stuck}]"""
    found = []
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return found
    me = os.getpid()
    for p in pids:
        pid = int(p)
        if pid == me or pid in exclude:
            continue
        try:
            fds = os.listdir(f"{proc}/{p}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(f"{proc}/{p}/fd/{fd}") == path:
                    found.append(_describe(proc, pid))
                    break
            except OSError:
                continue
    return found


def _describe(proc, pid):
    comm, state = "?", "?"
    try:
        with open(f"{proc}/{pid}/stat") as f:
            data = f.read()
        comm = data[data.index("(") + 1:data.rindex(")")]
        state = data[data.rindex(")") + 2:].split()[0]
    except (OSError, ValueError, IndexError):
        pass
    stuck = state in ("Z", "D", "X")
    try:
        for t in os.listdir(f"{proc}/{pid}/task"):
            with open(f"{proc}/{pid}/task/{t}/comm") as f:
                if _STUCK_THREAD.search(f.read().strip()):
                    stuck = True
                    break
    except OSError:
        pass
    return {"pid": pid, "comm": comm, "state": state, "stuck": stuck}


def zombie_holders(path, proc="/proc"):
    """A zombie has no fds in /proc, so look for stuck processes whose threads still hold nothing visible:
    callers only need this to word the 'busy' message; plain holders() covers live ones."""
    return [h for h in holders(path, proc) if h["stuck"]]


def inspect(nr, name, proc="/proc", sysfs="/sys/class/video4linux", caps_fn=query_caps, exists=os.path.exists,
            exclude=()):
    path = device_path(nr)
    st = {"nr": nr, "path": path, "want_name": name, "name": None, "holders": [], "problem": None, "caps": None}
    if not exists(path):
        st["problem"] = "missing"
        return st
    st["name"] = sys_name(nr, sysfs)
    st["holders"] = holders(path, proc, exclude)
    if not name_matches(st["name"], name):
        st["problem"] = "wrong_name"
    elif not st["holders"]:
        caps = caps_fn(path)
        st["caps"] = caps
        if caps is not None and caps & CAP_CAPTURE and not caps & CAP_OUTPUT:
            st["problem"] = "capture_only"      # nobody has it open, yet it only advertises capture: no one can write
    return st


def check(devices=DEVICES, **kw):
    return [inspect(nr, name, **kw) for nr, name in devices]


def can_control(access=os.access, exists=os.path.exists):
    return exists(CONTROL) and access(CONTROL, os.R_OK | os.W_OK)


def _run(cmd, timeout=10.0, popen=subprocess.Popen):
    """Run a command; on timeout abandon it (it may be stuck in the kernel).  -> (rc|None, output)."""
    try:
        p = popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                  start_new_session=True)
    except OSError as e:
        return None, str(e)
    import threading
    res = {}
    done = threading.Event()

    def w():
        try:
            res["out"] = p.communicate()[0]
            res["rc"] = p.returncode
        finally:
            done.set()

    threading.Thread(target=w, daemon=True).start()
    if not done.wait(timeout):
        try:
            p.kill()
        except OSError:
            pass
        return None, f"timed out after {timeout:g} s"
    out = res.get("out", b"")
    return res.get("rc"), (out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)).strip()


def _busy_message(st):
    hs = st["holders"]
    who = ", ".join(f"pid {h['pid']} ({h['comm']}{', state ' + h['state'] if h['state'] in 'ZD' else ''})" for h in hs)
    return f"{st['path']} is busy, held by {who}"


def repair(devices=DEVICES, only=None, proc="/proc", sysfs="/sys/class/video4linux", caps_fn=query_caps,
           exists=os.path.exists, access=os.access, which=shutil.which, run=_run, exclude=(), log=None):
    """Check every device and fix what is safe to fix.  -> {"status": ..., "devices": [...], "message": str}
    status: ok | repaired | busy | reboot | no_access | no_ctl | failed"""
    log = log or (lambda m: None)
    states = [s for s in check(devices, proc=proc, sysfs=sysfs, caps_fn=caps_fn, exists=exists, exclude=exclude)
              if only is None or s["path"] in only]
    bad = [s for s in states if s["problem"]]
    if not bad:
        return {"status": OK, "devices": states, "message": "Virtual cameras are fine."}
    # busy devices are never touched
    busy = [s for s in bad if s["holders"]]
    todo = [s for s in bad if not s["holders"]]
    notes = []
    status = OK
    for s in busy:
        msg = _busy_message(s)
        if any(h["stuck"] for h in s["holders"]):
            msg += ". That process is stuck (zombie or kernel hang); only a reboot can release it"
            status = REBOOT
        else:
            msg += ". Close it (for example stop PhoneCam or the app using the camera) and run again"
            status = BUSY if status != REBOOT else status
        notes.append(msg)
    if todo:
        if not can_control(access, exists):
            notes.append(f"no access to {CONTROL} (is the v4l2loopback module loaded, and are you in group 'video'?)")
            return {"status": NO_ACCESS if status == OK else status, "devices": states, "message": "; ".join(notes)}
        ctl = which("v4l2loopback-ctl")
        if not ctl:
            notes.append("v4l2loopback-ctl not found (install v4l2loopback-utils)")
            return {"status": NO_CTL if status == OK else status, "devices": states, "message": "; ".join(notes)}
        fixed = 0
        for s in todo:
            if s["problem"] != "missing":
                rc, out = run([ctl, "delete", s["path"]])
                log(f"delete {s['path']}: rc={rc} {out}")
                if rc != 0:
                    notes.append(f"could not delete {s['path']}: {out or 'failed'}")
                    status = FAILED if status == OK else status
                    continue
            rc, out = run([ctl, "add", "-x", "1", "-n", s["want_name"], s["path"]])
            log(f"add {s['path']}: rc={rc} {out}")
            if rc != 0:
                notes.append(f"could not create {s['path']}: {out or 'failed'}")
                status = FAILED if status == OK else status
            else:
                fixed += 1
                notes.append(f"fixed {s['path']} ({s['problem'].replace('_', ' ')})")
        if fixed and status == OK:
            status = REPAIRED
    return {"status": status, "devices": states, "message": "; ".join(notes)}


def is_phonecam_device(path, sysfs="/sys/class/video4linux", exists=os.path.exists):
    """The path exists and is one of our loopback devices (by number and by name)."""
    for nr, name in DEVICES:
        if str(path) == device_path(nr):
            return exists(str(path)) and name_matches(sys_name(nr, sysfs), name)
    return False


def describe(result):
    """Human text for `phonecam repair`."""
    lines = []
    for s in result["devices"]:
        what = {"missing": "missing", "wrong_name": f"wrong name {s['name']!r}",
                "capture_only": "stuck in capture-only mode"}.get(s["problem"], "ok")
        held = ", ".join(f"pid {h['pid']} {h['comm']}" for h in s["holders"])
        lines.append(f"{s['path']} ({s['want_name']}): {what}" + (f"; in use by {held}" if held else ""))
    if result["message"]:
        lines.append(result["message"])
    if result["status"] == NO_ACCESS:
        lines.append(f"To repair with sudo instead: {SUDO_CMD}")
    elif result["status"] == REBOOT:
        lines.append("Reboot the computer to release the virtual camera.")
    return "\n".join(lines)


def ensure_at_start(device, **kw):
    """Daemon start: repair just the configured device if it is one of ours and the repair is safe."""
    path = str(device)
    if path not in [device_path(n) for n, _ in DEVICES]:
        return None
    return repair(only=[path], **kw)

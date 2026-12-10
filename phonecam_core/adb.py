"""Thin adb wrapper.  Every call has a timeout; every Popen is reaped by its owner."""
import re
import subprocess
from . import osdeps

_serialno_cache = {}
CAMERA_LINE = re.compile(r"--camera-id=(\S+)\s+\((\w+),\s*(\d+x\d+),\s*fps=\{([\d,\s]+)\}")


def run(*args, timeout=15):
    try:
        r = subprocess.run([osdeps.adb_path(), *args], capture_output=True, text=True, timeout=timeout,
                           **osdeps.popen_flags())
        return r.stdout + r.stderr
    except (subprocess.TimeoutExpired, OSError):
        return ""


def popen(*args, **kw):
    kw.update(osdeps.popen_flags())
    return subprocess.Popen([osdeps.adb_path(), *args], **kw)


def is_usb_serial(serial):
    return ":" not in serial and not serial.startswith("adb-")


def list_devices():
    """[(serial, is_usb)] for devices in 'device' state."""
    out = []
    for line in run("devices").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            out.append((parts[0], is_usb_serial(parts[0])))
    return out


def phone_id(serial):
    """Hardware serial number: the same phone over USB and Wi-Fi shares it."""
    if serial not in _serialno_cache:
        v = run("-s", serial, "shell", "getprop", "ro.serialno", timeout=8).strip()
        if v and " " not in v and "error" not in v.lower():
            _serialno_cache[serial] = v
        else:
            return serial
    return _serialno_cache[serial]


def whoami(serial):
    """PhoneCam app device id of the phone behind this adb serial (WHOAMI broadcast), or None."""
    out = run("-s", serial, "shell", "am", "broadcast", "-a", "com.phonecam.remote.WHOAMI",
              "-n", "com.phonecam.remote/.IdReceiver", timeout=6)
    m = re.search(r'data="([0-9a-f]{32})"', out)
    return m.group(1) if m else None


def mdns_addresses():
    addrs = []
    for line in run("mdns", "services").splitlines():
        if "_adb-tls-connect" in line:
            parts = line.split()
            if parts and ":" in parts[-1]:
                addrs.append(parts[-1])
    return addrs


def connect(addr):
    return "connected to" in run("connect", addr, timeout=10)


def shell(serial, cmd, timeout=10):
    return run("-s", serial, "shell", cmd, timeout=timeout)


def reverse(serial, port, local_port=None):
    run("-s", serial, "reverse", f"tcp:{port}", f"tcp:{local_port or port}")


def forward_abstract(serial, name):
    """adb forward tcp:0 localabstract:name -> local port (int) or None."""
    out = run("-s", serial, "forward", "tcp:0", f"localabstract:{name}", timeout=10).strip().splitlines()
    for line in out:
        if line.strip().isdigit():
            return int(line.strip())
    return None


def forward_remove(serial, port):
    run("-s", serial, "forward", "--remove", f"tcp:{port}", timeout=5)


def remote_size(serial, path):
    out = shell(serial, f"stat -c %s {path} 2>/dev/null").strip()
    return int(out) if out.isdigit() else None


def push(serial, local, remote):
    return run("-s", serial, "push", local, remote, timeout=60)


def query_cameras(serial):
    """Cameras from `scrcpy --list-cameras`: [{id, facing, size, fps, label}]."""
    sp = osdeps.scrcpy_path()
    if not sp:
        return []
    import os
    try:
        r = subprocess.run([sp, "-s", serial, "--list-cameras"], env=dict(os.environ, ADB=osdeps.adb_path()),
                           capture_output=True, text=True, timeout=30, **osdeps.popen_flags())
    except (subprocess.TimeoutExpired, OSError):
        return []
    return parse_cameras(r.stdout + r.stderr)


def parse_cameras(text):
    cams, count = [], {}
    for m in CAMERA_LINE.finditer(text):
        cid, facing, size, fps = m.groups()
        count[facing] = count.get(facing, 0) + 1
        w, h = (int(x) for x in size.split("x"))
        cams.append({"id": cid, "facing": facing, "size": size,
                     "fps": [int(f) for f in fps.split(",") if f.strip()],
                     "label": f"{facing.capitalize()} {count[facing]} ({round(w * h / 1e6)} MP)"})
    return cams

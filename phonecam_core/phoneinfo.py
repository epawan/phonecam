"""Parsers for `dumpsys battery` / `dumpsys thermalservice` and the poller.  Parsers are pure and forgiving."""
import re
import threading
import time

THERMAL_LABELS = ["none", "light", "moderate", "severe", "critical", "emergency", "shutdown"]


def parse_battery(text):
    """-> dict(battery_pct, battery_temp_c, charging, status, ac, usb); missing values are None."""
    out = {"battery_pct": None, "battery_temp_c": None, "charging": None,
           "status": None, "ac": None, "usb": None}
    if not text:
        return out
    for line in str(text).splitlines():
        m = re.match(r"\s*([A-Za-z ]+?)\s*:\s*(\S+)\s*$", line)
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2)
        try:
            if key == "level":
                out["battery_pct"] = int(val)
            elif key == "temperature":
                out["battery_temp_c"] = int(val) / 10.0
            elif key == "status":
                out["status"] = int(val)
            elif key == "ac powered":
                out["ac"] = val.lower() == "true"
            elif key in ("usb powered", "wireless powered"):
                out["usb"] = bool(out["usb"]) or val.lower() == "true"
        except ValueError:
            pass
    if out["status"] is not None or out["ac"] is not None or out["usb"] is not None:
        out["charging"] = out["status"] in (2, 5) or bool(out["ac"]) or bool(out["usb"])
    return out


def parse_thermal(text):
    """-> dict(thermal_status 0..6|None, thermal_label, temp_c max of CPU/skin|None)."""
    out = {"thermal_status": None, "thermal_label": None, "temp_c": None}
    if not text:
        return out
    m = re.search(r"Thermal Status:\s*(-?\d+)", str(text))
    if m:
        s = int(m.group(1))
        if 0 <= s <= 6:
            out["thermal_status"] = s
            out["thermal_label"] = THERMAL_LABELS[s]
    temps = []
    for m in re.finditer(r"Temperature\{mValue=([-\d.]+),\s*mType=(\d+)", str(text)):
        try:
            v, t = float(m.group(1)), int(m.group(2))
        except ValueError:
            continue
        if t in (0, 3) and 0 < v < 150:
            temps.append(v)
    if temps:
        out["temp_c"] = max(temps)
    return out


def merge(battery, thermal):
    info = dict(battery)
    info.update({"thermal_status": thermal["thermal_status"], "thermal_label": thermal["thermal_label"] or "none",
                 "soc_temp_c": thermal["temp_c"]})
    return info


class PhoneInfoPoller(threading.Thread):
    """Polls every 15 s (30 s when battery < 20%).  `shell(cmd)` runs an adb shell command, or returns ''."""

    def __init__(self, shell, on_info, clock=time.monotonic):
        super().__init__(daemon=True, name="phoneinfo")
        self.shell, self.on_info, self.clock = shell, on_info, clock
        self.stop_ev = threading.Event()
        self.wake = threading.Event()
        self.interval = 15.0

    def poll_once(self):
        bat = parse_battery(self.shell("dumpsys battery"))
        if bat["battery_pct"] is None:
            return None
        th = parse_thermal(self.shell("dumpsys thermalservice"))
        info = merge(bat, th)
        info["t"] = self.clock()
        self.interval = 30.0 if info["battery_pct"] < 20 else 15.0
        self.on_info(info)
        return info

    def run(self):
        while not self.stop_ev.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            self.wake.wait(self.interval)
            self.wake.clear()

    def stop(self):
        self.stop_ev.set()
        self.wake.set()

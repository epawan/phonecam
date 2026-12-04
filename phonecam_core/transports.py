"""USB / Wi-Fi transports for one phone, warm Wi-Fi standby, and the choice between them.

`AdbBackend` is the interface; `RealAdb` talks to adb, `fake.FakeAdb` serves the fake phone.
"""
import threading
from dataclasses import dataclass
from . import adb as adbmod


@dataclass(frozen=True)
class Transport:
    serial: str
    kind: str          # "usb" | "wifi"
    phone: str         # hardware id shared by both transports of one phone


class RealAdb:
    def devices(self):
        return adbmod.list_devices()

    def phone_id(self, serial):
        return adbmod.phone_id(serial)

    def connect(self, addr):
        return adbmod.connect(addr)

    def mdns(self):
        return adbmod.mdns_addresses()


def scan(backend):
    return [Transport(s, "usb" if usb else "wifi", backend.phone_id(s)) for s, usb in backend.devices()]


def choose(transports, prefer_usb=True, forced_kind=None, phone=None):
    """Pick the best transport.  Returns Transport or None."""
    ts = [t for t in transports if phone is None or t.phone == phone]
    if not ts:
        return None
    order = ["usb", "wifi"] if prefer_usb else ["wifi", "usb"]
    if forced_kind in ("usb", "wifi"):
        order = [forced_kind] + [k for k in order if k != forced_kind]
    for kind in order:
        for t in ts:
            if t.kind == kind:
                return t
    return ts[0]


class WarmStandby(threading.Thread):
    """While streaming over USB keep a Wi-Fi transport in 'device' state so failover skips `adb connect`."""

    def __init__(self, backend, get_cfg, get_current, interval=10.0):
        super().__init__(daemon=True, name="wifi-standby")
        self.backend, self.get_cfg, self.get_current, self.interval = backend, get_cfg, get_current, interval
        self.stop_ev = threading.Event()

    def tick(self):
        cur = self.get_current()
        if not cur or cur.kind != "usb":
            return
        if any(t.kind == "wifi" and t.phone == cur.phone for t in scan(self.backend)):
            return
        cfg = self.get_cfg()
        for addr in dict.fromkeys(([cfg["wifi"]] if cfg.get("wifi") else []) + list(self.backend.mdns())):
            if self.backend.connect(addr):
                break

    def run(self):
        while not self.stop_ev.wait(self.interval):
            try:
                self.tick()
            except Exception:
                pass

    def stop(self):
        self.stop_ev.set()

"""USB / Wi-Fi transports for one phone, warm Wi-Fi standby, and the choice between them.

`AdbBackend` is the interface; `RealAdb` talks to adb, `fake.FakeAdb` serves the fake phone.
"""
import threading
import time
from dataclasses import dataclass
from . import adb as adbmod


@dataclass(frozen=True)
class Transport:
    serial: str
    kind: str          # "usb" | "wifi" (adb over Wi-Fi) | "app" (PhoneCam app over Wi-Fi)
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

    def whoami(self, serial):
        return adbmod.whoami(serial)


def is_wifi(kind):
    return kind in ("wifi", "app")


def _kind(serial, usb):
    return "app" if serial.startswith("app:") else ("usb" if usb else "wifi")


def scan(backend):
    return [Transport(s, _kind(s, usb), backend.phone_id(s)) for s, usb in backend.devices()]


def choose(transports, prefer_usb=True, forced_kind=None, phone=None):
    """Pick the best transport.  Returns Transport or None."""
    ts = [t for t in transports if phone is None or t.phone == phone]
    if not ts:
        return None
    order = ["usb", "app", "wifi"] if prefer_usb else ["app", "wifi", "usb"]
    if forced_kind == "wifi":
        order = ["app", "wifi"] + [k for k in order if k not in ("app", "wifi")]
    elif forced_kind in ("usb", "app"):
        order = [forced_kind] + [k for k in order if k != forced_kind]
    for kind in order:
        for t in ts:
            if t.kind == kind:
                return t
    return ts[0]


class CompositeSource:
    """Routes `app:` serials to the app source and everything else to the adb-based source."""

    def __init__(self, server_src, app_src):
        self.server, self.app = server_src, app_src
        self.name = server_src.name

    def _pick(self, serial):
        return self.app if str(serial).startswith("app:") else self.server

    def open(self, serial, params, camera, log=print):
        return self._pick(serial).open(serial, params, camera, log)

    def shell(self, serial, cmd):
        return self._pick(serial).shell(serial, cmd)

    def cameras(self, serial):
        return self._pick(serial).cameras(serial)

    def reverse(self, serial, port, local_port):
        return self._pick(serial).reverse(serial, port, local_port)

    def __getattr__(self, name):          # e.g. FakeSource.adb for the debug fault endpoint
        return getattr(self.server, name)


class CompositeBackend:
    """Merges adb devices and paired app phones; connect/mdns stay with adb."""

    LINK_RETRY_S = 60.0

    def __init__(self, adb_backend, app_backend):
        self.adb, self.app = adb_backend, app_backend
        self._whoami_next = {}
        self._pid = {}

    def devices(self):
        devs = list(self.adb.devices())
        self._link(devs)
        return devs + list(self.app.devices())

    def _link(self, devs):
        """Docs 5.3: ask each USB phone (once per LINK_RETRY_S) which app device id it is, so USB and the app
        connection count as one phone.  Only runs when a phone is paired; never touches the network."""
        store = getattr(self.app, "store", None)
        probe = getattr(self.adb, "whoami", None)
        if probe is None or store is None or not store.phones():
            return
        now = time.monotonic()
        for s, usb in devs:
            if not usb or now < self._whoami_next.get(s, 0):
                continue
            self._whoami_next[s] = now + self.LINK_RETRY_S
            try:
                did = probe(s)
                if did and store.is_paired(did):
                    store.update(did, adb_serial=self.adb.phone_id(s))
                    self._whoami_next[s] = now + 3600
            except Exception:      # noqa: BLE001
                pass

    def phone_id(self, serial):
        if serial.startswith("app:"):
            linked = self.app.phone_id(serial)
            if linked == serial:
                return serial
            if linked not in self._pid:          # adb.phone_id spawns adb: scan() runs every second
                self._pid[linked] = self.adb.phone_id(linked)
            return self._pid[linked]
        return self.adb.phone_id(serial)

    def connect(self, addr):
        return self.adb.connect(addr)

    def mdns(self):
        return self.adb.mdns()

    def __getattr__(self, name):
        return getattr(self.adb, name)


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

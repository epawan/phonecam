"""UDP discovery of PhoneCam phones (docs/WIFI_APP_DESIGN.md section 3).  Stdlib only; Linux and Windows.

A thread broadcasts `PCAM?1\\n` every few seconds and unicasts it to manual and remembered addresses.  Phones
answer (and also broadcast on their own); replies come back to the same socket, so no inbound firewall rule is
needed for the unicast replies.
"""
import socket
import threading
import time
from dataclasses import dataclass

from . import app_proto as ap


@dataclass
class Peer:
    id: str
    addr: str
    port: int
    name: str
    fp8: str
    pair_open: bool
    busy: bool
    last_seen: float


def split_addr(s, default_port=None):
    """'ip' or 'ip:port' or 'host:port' -> (host, port|default_port)."""
    s = str(s).strip()
    if s.count(":") == 1:
        h, _, p = s.partition(":")
        if p.isdigit() and 0 < int(p) < 65536:
            return h, int(p)
    return s, default_port


class Discovery(threading.Thread):
    def __init__(self, port=None, probe_port=None, probe_every=3.0, ttl=6.0, addrs_fn=None, store=None,
                 clock=time.monotonic, broadcast=True):
        super().__init__(daemon=True, name="discovery")
        self.port = ap.discovery_port() if port is None else port
        self.probe_port = ap.discovery_port() if probe_port is None else probe_port
        self.probe_every, self.ttl = probe_every, ttl
        self.addrs_fn = addrs_fn or (lambda: [])
        self.store = store
        self.clock = clock
        self.broadcast = broadcast
        self._peers = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.bound_fallback = False
        self.sock = self._bind()

    def _bind(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        try:
            s.bind(("0.0.0.0", self.port))
        except OSError:
            self.bound_fallback = True       # port taken: replies only (they are unicast to us)
            s.bind(("0.0.0.0", 0))
        s.settimeout(0.2)
        return s

    @property
    def bound_port(self):
        return self.sock.getsockname()[1]

    # -- results --
    def peers(self):
        now = self.clock()
        with self._lock:
            self._peers = {k: p for k, p in self._peers.items() if now - p.last_seen <= self.ttl}
            return dict(self._peers)

    def peer(self, device_id):
        return self.peers().get(device_id)

    def seen_within(self, device_id, seconds):
        p = self._peers.get(device_id)
        return bool(p) and self.clock() - p.last_seen <= seconds

    def mark_seen(self, device_id, addr, port, name=""):
        """A successful connect proves the phone is there even when no beacon arrived."""
        with self._lock:
            old = self._peers.get(device_id)
            self._peers[device_id] = Peer(device_id, addr, port, name or (old.name if old else ""),
                                          old.fp8 if old else "", old.pair_open if old else False,
                                          old.busy if old else False, self.clock())

    def probe_now(self):
        self._wake.set()

    # -- thread --
    def _targets(self):
        out = []
        for a in self.addrs_fn():
            h, _p = split_addr(a)
            out.append((h, self.probe_port))
        if self.store:
            for p in self.store.phones().values():
                if p.get("addr"):
                    out.append((p["addr"], self.probe_port))
        return list(dict.fromkeys(out))

    def send_probes(self):
        targets = self._targets()
        if self.broadcast:
            targets.append(("255.255.255.255", self.probe_port))
        for t in targets:
            try:
                self.sock.sendto(ap.PROBE, t)
            except (OSError, UnicodeError):
                pass

    def handle(self, data, addr):
        info = ap.beacon_parse(data)
        if not info:
            return
        stored = self.store.get(info["id"]) if self.store else None
        if stored and info["fp8"] and not info["pair"] and str(stored.get("fp", ""))[:16] != info["fp8"]:
            return      # a paired id announced with another certificate: spoof (or a reinstalled phone: it must
                        # re-open pairing).  Never let it redirect the desktop or rewrite pairings.json.
        with self._lock:
            self._peers[info["id"]] = Peer(info["id"], addr[0], info["port"], info["name"], info["fp8"],
                                           info["pair"], info["busy"], self.clock())
        if self.store:
            self.store.update(info["id"], addr=addr[0], port=info["port"])

    def run(self):
        next_probe = 0.0
        while not self._stop.is_set():
            now = self.clock()
            if self._wake.is_set() or now >= next_probe:
                self._wake.clear()
                self.send_probes()
                next_probe = now + self.probe_every
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.05)
                continue
            self.handle(data, addr)

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self.is_alive():
            self.join(timeout=2)
        try:
            self.sock.close()
        except OSError:
            pass

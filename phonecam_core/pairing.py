"""Pairing store (pairings.json) and the desktop side of the pairing flow (docs/WIFI_APP_DESIGN.md 4.3, 5.1)."""
import json
import os
import secrets
import socket
import threading
import time

from . import app_proto as ap
from . import osdeps
from .app_link import AppError, Link
from .server_session import StreamError


class PairStore:
    """Paired phones, one JSON file in the config dir.  Atomic writes, 0600 on POSIX (on Windows the file
    sits in the per-user %LOCALAPPDATA%\\PhoneCam directory, which only that user can read).

    {"desktop_id", "desktop_name", "phones": {device_id: {name, model, fp, secret, addr, port, adb_serial,
    paired_at}}}.  `secret` is hex.  It never leaves this module except through get()/phones()."""

    def __init__(self, path=None):
        self.path = path
        self.lock = threading.RLock()
        self.data = None
        self._stamp = None
        self._load()

    def _file_stamp(self):
        try:
            st = os.stat(self._path())
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    def _sync(self):
        """Re-read pairings.json when another process (CLI, GUI, a reinstall) changed or removed it, so the
        in-memory copy never claims a phone is paired after the file lost it, and a write never puts back
        phones another process removed (or drops ones it added)."""
        stamp = self._file_stamp()
        if stamp == self._stamp:
            return
        if stamp is None:      # file deleted: nothing is paired; keep this desktop's identity, do not recreate
            self.data["phones"] = {}
            self._stamp = None
            return
        self._load()

    def _path(self):
        return self.path or (osdeps.config_dir() / "pairings.json")

    def _load(self):
        data = {}
        try:
            with open(self._path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        changed = False
        if not isinstance(data.get("desktop_id"), str) or len(data["desktop_id"]) != 32:
            data["desktop_id"] = secrets.token_hex(16)
            changed = True
        if not isinstance(data.get("desktop_name"), str) or not data["desktop_name"]:
            data["desktop_name"] = (socket.gethostname() or "computer")[:48]
            changed = True
        if not isinstance(data.get("phones"), dict):
            data["phones"] = {}
            changed = True
        self.data = data
        if changed:
            self._save()
        else:
            self._stamp = self._file_stamp()

    def _save(self):
        p = self._path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.data, indent=2) + "\n")
        if not osdeps.IS_WINDOWS:
            os.chmod(str(tmp), 0o600)
        os.replace(str(tmp), str(p))
        self._stamp = self._file_stamp()

    # -- accessors --
    @property
    def desktop_id(self):
        return self.data["desktop_id"]

    @property
    def desktop_name(self):
        return self.data["desktop_name"]

    def phones(self):
        with self.lock:
            self._sync()
            return {k: dict(v) for k, v in self.data["phones"].items()}

    def get(self, device_id):
        with self.lock:
            self._sync()
            v = self.data["phones"].get(device_id)
            return dict(v) if v else None

    def is_paired(self, device_id):
        with self.lock:
            self._sync()
            return device_id in self.data["phones"]

    def add_phone(self, device_id, name, model, fp, secret_hex, addr=None, port=None):
        with self.lock:
            self._sync()
            old = self.data["phones"].get(device_id, {})
            self.data["phones"][device_id] = {
                "name": name, "model": model, "fp": fp, "secret": secret_hex, "addr": addr, "port": port,
                "adb_serial": old.get("adb_serial"), "paired_at": int(time.time())}
            self._save()

    def update(self, device_id, **fields):
        """Update addr / port / adb_serial; writes only when something changed."""
        with self.lock:
            self._sync()
            p = self.data["phones"].get(device_id)
            if not p:
                return False
            diff = {k: v for k, v in fields.items() if k in ("addr", "port", "adb_serial", "name") and p.get(k) != v}
            if diff:
                p.update(diff)
                self._save()
            return True

    def remove(self, key):
        """Remove by exact id, unique id prefix, or 'all'.  -> list of removed ids."""
        with self.lock:
            self._sync()
            ids = list(self.data["phones"])
            hit = ids if key == "all" else [i for i in ids if i == key] or (
                [i for i in ids if i.startswith(key)] if key else [])
            if key != "all" and len(hit) != 1:
                return []
            for i in hit:
                del self.data["phones"][i]
            if hit:
                self._save()
            return hit

    def public_view(self):
        """Phones without secrets; the fingerprint is shortened to 16 hex chars.  Safe for /v2/status."""
        with self.lock:
            self._sync()
            return {k: {"name": v.get("name"), "model": v.get("model"), "fp8": str(v.get("fp", ""))[:16],
                        "addr": v.get("addr"), "port": v.get("port"), "paired_at": v.get("paired_at"),
                        "adb_serial": v.get("adb_serial")}
                    for k, v in self.data["phones"].items()}


class PairError(Exception):
    """Pairing failed.  code: closed | denied | wrong_code | cancelled | protocol | network."""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


_PAIR_MESSAGES = {
    "pair_closed": ("closed", "The phone's pairing window is closed: tap 'Pair new computer' in the PhoneCam app"),
    "pair_denied": ("denied", "Denied on the phone"),
}


def pair(addr, port, code_cb, store, on_state=None, allow_timeout=90.0, *,
         compare=False, on_link=None, cancelled=None):
    """Pair with the phone at addr:port. Compare mode displays the number and waits for approval on the phone.

    In code-entry mode, code_cb(info) returns the digits read from the phone or None to cancel.
    """
    def state(name, **kw):
        if on_state:
            on_state(name, **kw)

    state("connecting")
    link = None
    try:
        try:
            link = Link(addr, port)
            if on_link is not None:
                on_link(link)
            link.send_ctrl({"t": "hello", "proto": ap.PROTO, "desktop_id": store.desktop_id,
                            "name": store.desktop_name, "nonce": secrets.token_hex(16), "mode": "pair"})
            hello = link.read_ctrl("hello")
            compare = compare and (hello.get("caps") or {}).get("pair_compare") is True
            device_id = str(hello.get("device_id", ""))
            if not device_id:
                raise PairError("protocol", "phone sent no device id")
            nd = secrets.token_bytes(32)
            request = {"t": "pair_req", "commit": ap.commit(nd)}
            if compare:
                request["compare"] = True
            link.send_ctrl(request)
            np_ = bytes.fromhex(link.read_ctrl("pair_nonce").get("np", ""))
            if len(np_) != 32:
                raise PairError("protocol", "bad phone nonce")
            link.send_ctrl({"t": "pair_reveal", "nd": nd.hex()})
        except AppError as e:
            code, msg = _PAIR_MESSAGES.get(e.code, ("protocol", f"Phone refused: {e}"))
            raise PairError(code, msg)
        mine = ap.sas_code(link.fp_raw, np_, nd)
        if not compare:
            state("code", device=hello.get("name", ""), device_id=device_id)
            typed = code_cb({"device_id": device_id, "name": hello.get("name", ""), "model": hello.get("model", "")})
            if typed is None:
                link.send_ctrl({"t": "pair_abort"})
                raise PairError("cancelled", "Pairing cancelled")
            if not hmac_equal(str(typed).strip(), mine):
                try:
                    link.send_ctrl({"t": "pair_abort"})
                except StreamError:
                    pass
                raise PairError("wrong_code", "Wrong code or someone is interfering")
        if cancelled and cancelled():
            raise PairError("cancelled", "Pairing cancelled")
        link.send_ctrl({"t": "pair_ok"})
        state("confirmed", device=hello.get("name", ""), number=mine if compare else None)
        link.settimeout(allow_timeout)
        try:
            link.read_ctrl("paired")
        except AppError as e:
            code, msg = _PAIR_MESSAGES.get(e.code, ("protocol", f"Phone refused: {e}"))
            raise PairError(code, msg)
        if cancelled and cancelled():
            raise PairError("cancelled", "Pairing cancelled")
        secret = ap.derive_secret(link.fp_raw, np_, nd, store.desktop_id, device_id)
        store.add_phone(device_id, hello.get("name", ""), hello.get("model", ""), link.fp, secret.hex(), addr, port)
        state("done", device=hello.get("name", ""), device_id=device_id)
        return device_id
    except StreamError as e:
        if cancelled and cancelled():
            raise PairError("cancelled", "Pairing cancelled") from e
        if isinstance(e, AppError):
            raise PairError("protocol", str(e))
        raise PairError("network", str(e))
    except ValueError as e:
        raise PairError("protocol", f"bad message: {e}")
    finally:
        if link:
            link.close()


def hmac_equal(a, b):
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())


class PairingJob:
    """One pairing at a time, run on a thread.  state: idle | connecting | code | confirmed | done | failed."""

    CODE_TIMEOUT_S = 120.0

    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.state, self.device, self.error, self.device_id = "idle", "", None, None
        self._code = None
        self._code_ev = threading.Event()
        self._cancel = False
        self._thread = None
        self._link = None
        self._number = None

    def snapshot(self):
        with self.lock:
            view = {"state": self.state, "device": self.device, "error": self.error}
            if self.state == "confirmed" and self._number is not None:
                view["number"] = self._number
            return view

    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _set(self, state, **kw):
        with self.lock:
            self.state = state
            self._number = kw.get("number")
            if "device" in kw:
                self.device = kw["device"]
            if "device_id" in kw:
                self.device_id = kw["device_id"]

    def start(self, addr, port, *, compare=False):
        """-> (ok, error)."""
        if self.running():
            return False, "a pairing is already in progress"
        with self.lock:
            self.state, self.device, self.error, self.device_id = "connecting", "", None, None
            self._number = None
        self._code, self._cancel = None, False
        self._code_ev.clear()
        self._thread = threading.Thread(target=self._run, args=(addr, port, compare), daemon=True, name="pairing")
        self._thread.start()
        return True, None

    def _code_cb(self, _info):
        self._code_ev.wait(self.CODE_TIMEOUT_S)
        return None if self._cancel else self._code

    def _run(self, addr, port, compare):
        try:
            pair(addr, port, self._code_cb, self.store, on_state=self._set, compare=compare,
                 on_link=self._set_link, cancelled=lambda: self._cancel)
        except PairError as e:
            with self.lock:
                self.state, self.error = "failed", str(e)
        except Exception as e:      # noqa: BLE001
            with self.lock:
                self.state, self.error = "failed", f"{type(e).__name__}: {e}"
        finally:
            self._set_link(None)

    def _set_link(self, link):
        with self.lock:
            self._link = link

    def submit_code(self, code):
        """-> (ok, error)."""
        if not (isinstance(code, str) and len(code) == 6 and code.isdigit()):
            return False, "code must be 6 digits"
        if self.snapshot()["state"] != "code":
            return False, "not waiting for a code"
        self._code = code
        self._code_ev.set()
        return True, None

    def cancel(self):
        with self.lock:
            self._cancel = True
            link = self._link if self.state == "confirmed" else None
        self._code_ev.set()
        if link is not None:
            link.close()

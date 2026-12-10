"""PhoneCam app wire protocol (docs/WIFI_APP_DESIGN.md section 4).  Pure: no sockets, stdlib only.

Frame = type:u8 length:u32be payload.  VIDEO payload = pts_flags:u64be + Annex-B, the same bit layout as
the scrcpy packet header (server_session.build_packet), so a parsed frame is a server_session.Packet.
"""
import hashlib
import hmac
import json
import os
import struct

from .server_session import FLAG_CONFIG, FLAG_KEY, MAX_PACKET, PTS_MASK, Packet, StreamError

PROTO = 1
DEFAULT_DISCOVERY_PORT = 47480
DEFAULT_APP_PORT = 47481
T_VIDEO = 0x01
T_CTRL = 0x02
MAX_CTRL = 64 * 1024
MAX_FRAME = MAX_PACKET
PROBE = b"PCAM?1\n"
BEACON_MAGIC = b"PCAM!1\n"
BEACON_MAX = 512
ERROR_CODES = ("auth", "proto", "unpaired", "busy", "camera_busy", "camera_error", "camera_blocked",
               "encoder_error", "bad_request", "pair_closed", "pair_denied")


def discovery_port():
    return _env_port("PHONECAM_DISCOVERY_PORT", DEFAULT_DISCOVERY_PORT)


def app_port():
    return _env_port("PHONECAM_APP_PORT", DEFAULT_APP_PORT)


def _env_port(name, default):
    try:
        v = int(os.environ.get(name, default))
        return v if 0 <= v <= 65535 else default
    except ValueError:
        return default


# ---------------- framing ----------------
def build_frame(ftype, payload):
    if len(payload) > MAX_FRAME:
        raise StreamError("frame too large")
    return struct.pack(">BI", ftype, len(payload)) + payload


def build_ctrl(obj):
    data = json.dumps(obj, separators=(",", ":")).encode()
    if len(data) > MAX_CTRL:
        raise StreamError("control message too large")
    return build_frame(T_CTRL, data)


def video_payload(pkt):
    flags = pkt.pts_us & PTS_MASK
    if pkt.config:
        flags |= FLAG_CONFIG
    if pkt.key:
        flags |= FLAG_KEY
    return struct.pack(">Q", flags) + pkt.data


def build_video(pkt):
    return build_frame(T_VIDEO, video_payload(pkt))


def parse_video(payload):
    if len(payload) < 8:
        raise StreamError("short video frame")
    flags = struct.unpack(">Q", payload[:8])[0]
    return Packet(flags & PTS_MASK, bool(flags & FLAG_KEY), bool(flags & FLAG_CONFIG), bytes(payload[8:]))


def parse_ctrl(payload):
    try:
        obj = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError):
        raise StreamError("bad control JSON")
    if not isinstance(obj, dict) or not isinstance(obj.get("t"), str):
        raise StreamError("control message without 't'")
    return obj


class FrameReader:
    """Iterate (type, payload) from a file-like object.  Unknown types are skipped; a truncated stream
    ends the iteration cleanly; an oversize length raises StreamError."""

    def __init__(self, f):
        self.f = f

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.f.read(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def __iter__(self):
        while True:
            hdr = self._read(5)
            if hdr is None:
                return
            ftype, size = struct.unpack(">BI", hdr)
            limit = MAX_CTRL if ftype == T_CTRL else MAX_FRAME
            if size > limit:
                raise StreamError(f"frame too large ({size})")
            payload = self._read(size) if size else b""
            if payload is None:
                return
            if ftype in (T_VIDEO, T_CTRL):
                yield ftype, payload


# ---------------- crypto helpers ----------------
def _hmac(secret, tag, desktop_id, device_id, nonce_d, nonce_p, fp):
    msg = "".join((tag, desktop_id, device_id, nonce_d, nonce_p, fp)).encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def mac_d(secret, desktop_id, device_id, nonce_d, nonce_p, fp):
    """Desktop's proof.  secret = bytes; the ids, nonces and fp are lowercase hex / text strings."""
    return _hmac(secret, "pcam1-d", desktop_id, device_id, nonce_d, nonce_p, fp)


def mac_p(secret, desktop_id, device_id, nonce_d, nonce_p, fp):
    return _hmac(secret, "pcam1-p", desktop_id, device_id, nonce_d, nonce_p, fp)


def macs_equal(a, b):
    return hmac.compare_digest(str(a).encode(), str(b).encode())


def commit(nd):
    return hashlib.sha256(nd).hexdigest()


def sas_code(fp_raw, np, nd):
    """6-digit pairing code (string) both sides compute from the phone cert fingerprint and both nonces."""
    h = hashlib.sha256(b"pcam1-sas" + fp_raw + np + nd).digest()
    return "%06d" % (int.from_bytes(h[:4], "big") % 1_000_000)


def derive_secret(fp_raw, np, nd, desktop_id, device_id):
    return hashlib.sha256(b"pcam1-secret" + fp_raw + np + nd + desktop_id.encode() + device_id.encode()).digest()


def cert_fp(der):
    """SHA-256 of a DER certificate -> (raw bytes, 64 hex chars)."""
    raw = hashlib.sha256(der).digest()
    return raw, raw.hex()


# ---------------- discovery packets ----------------
def beacon_build(info):
    data = BEACON_MAGIC + json.dumps(info, separators=(",", ":")).encode()
    if len(data) > BEACON_MAX:
        raise ValueError("beacon too large")
    return data


def beacon_parse(data):
    """Beacon / probe reply -> dict, or None for anything malformed."""
    if not data.startswith(BEACON_MAGIC) or len(data) > BEACON_MAX:
        return None
    try:
        obj = json.loads(data[len(BEACON_MAGIC):].decode())
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(obj, dict):
        return None
    did, port = obj.get("id"), obj.get("port")
    if not isinstance(did, str) or not (1 <= len(did) <= 64) or not all(c in "0123456789abcdef" for c in did):
        return None
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return None
    return {"id": did, "name": str(obj.get("name", ""))[:64], "port": port, "fp8": str(obj.get("fp8", ""))[:16],
            "pair": obj.get("pair") is True, "busy": obj.get("busy") is True, "app": str(obj.get("app", ""))[:16]}

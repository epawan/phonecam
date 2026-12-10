"""TLS control/video link to a phone running the PhoneCam app (client side).  Shared by pairing and sessions."""
import socket
import ssl
import threading

from . import app_proto as ap
from .server_session import StreamError

CONNECT_TIMEOUT = 1.5
HANDSHAKE_TIMEOUT = 3.0


def client_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False          # identity is the pinned certificate fingerprint, not a hostname
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class Link:
    """One TLS connection.  Sends are serialised; reading is done by one thread through frames()/read_ctrl()."""

    def __init__(self, addr, port, connect_timeout=CONNECT_TIMEOUT, handshake_timeout=HANDSHAKE_TIMEOUT):
        try:
            raw = socket.create_connection((addr, port), timeout=connect_timeout)
        except OSError as e:
            raise StreamError(f"cannot connect to {addr}:{port}: {e}")
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            raw.settimeout(handshake_timeout)
            self.sock = client_context().wrap_socket(raw)
        except (OSError, ssl.SSLError) as e:
            raw.close()
            raise StreamError(f"TLS handshake failed: {e}")
        der = self.sock.getpeercert(binary_form=True)
        self.fp_raw, self.fp = ap.cert_fp(der)
        self.file = self.sock.makefile("rb")
        self._reader = iter(ap.FrameReader(self.file))
        self._wlock = threading.Lock()
        self.closed = False

    def send_ctrl(self, obj):
        data = ap.build_ctrl(obj)
        with self._wlock:
            try:
                self.sock.sendall(data)
            except (OSError, ssl.SSLError) as e:
                raise StreamError(f"send failed: {e}")

    def next_frame(self):
        """-> (type, payload) or None at EOF.  Raises StreamError on socket errors (including timeouts)."""
        try:
            return next(self._reader, None)
        except (OSError, ssl.SSLError, ValueError) as e:
            raise StreamError(f"read failed: {e}")

    def read_ctrl(self, expect=None):
        """Next control message (video frames are ignored).  An `error` message raises StreamError(code, msg);
        EOF raises StreamError.  With `expect`, any other message type raises StreamError too."""
        while True:
            fr = self.next_frame()
            if fr is None:
                raise StreamError("connection closed")
            if fr[0] != ap.T_CTRL:
                continue
            msg = ap.parse_ctrl(fr[1])
            if msg["t"] == "error":
                raise AppError(msg.get("code", "proto"), msg.get("msg", ""))
            if expect and msg["t"] != expect:
                raise StreamError(f"unexpected '{msg['t']}' (wanted '{expect}')")
            return msg

    def settimeout(self, t):
        self.sock.settimeout(t)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.file.close()
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class AppError(StreamError):
    """The phone sent `error{code,msg}`."""

    def __init__(self, code, msg=""):
        super().__init__(f"{code}: {msg}" if msg else code)
        self.code, self.msg = code, msg

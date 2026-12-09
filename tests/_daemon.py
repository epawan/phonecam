"""In-process daemon on the fake phone: real Supervisor + control server, output = appsink (no v4l2)."""
import http.client
import json
import socket
import time

import _util
from phonecam_core import config, control
from phonecam_core.fake import FakeAdb, FakePhone, FakeSource
from phonecam_core.media import gst_backend as gb
from phonecam_core.supervisor import Supervisor


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Daemon:
    def __init__(self, **cfg_over):
        self.port = free_port()
        cfg = dict(config.DEFAULTS)
        cfg.update(output_res="720p", wifi="", adaptive=True, res="720p", bitrate="4M")
        cfg.update(cfg_over)
        self.adb = FakeAdb({"fake-usb": FakePhone(w=1280, h=720, fps=30),
                            "192.168.0.50:5555": FakePhone(w=1280, h=720, fps=30)})
        self.sup = Supervisor(cfg, FakeSource(self.adb), gb, self.adb, sink="appsink", persist=False,
                              preview=False, debug_faults=True, log=lambda m: None, port=self.port,
                              standby_interval=0.5)
        self.server = None

    def start(self):
        self.sup.start()
        self.server = control.start_server(self.sup, self.port)
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.sup.stop()
        self.adb.close()

    # -- http helpers --
    def request(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if body is not None or raw is not None:
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        data = raw if raw is not None else (None if body is None else json.dumps(body))
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        text = r.read()
        c.close()
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, text

    def wait_status(self, pred, timeout=15):
        end = time.monotonic() + timeout
        st = None
        while time.monotonic() < end:
            _, st = self.request("GET", "/v2/status")
            if pred(st):
                return st
            time.sleep(0.1)
        raise AssertionError(f"timeout waiting for status; last={json.dumps(st)[:800]}")


def available():
    return _util.have("gi") and gb.has_element("x264enc") and gb.has_element("avdec_h264")

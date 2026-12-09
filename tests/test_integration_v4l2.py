"""Opt-in (PHONECAM_IT=1): the real daemon with `--source fake` writing to the loopback device
/dev/video11 (never /dev/video10), read back with GStreamer's v4l2src across a dropped link."""
import os
import subprocess
import sys
import tempfile
import time
import unittest

import _util

DEVICE = os.environ.get("PHONECAM_IT_DEVICE", "/dev/video11")




@unittest.skipUnless(os.environ.get("PHONECAM_IT") == "1", "set PHONECAM_IT=1 to run (uses /dev/video11)")
@unittest.skipUnless(os.path.exists(DEVICE), f"{DEVICE} not present")
class V4l2Loopback(unittest.TestCase):
    def test_reader_survives_drop_link(self):
        self.assertNotEqual(DEVICE, "/dev/video10", "refusing to touch the live camera device")
        port = __import__("_daemon").free_port()
        env = dict(os.environ, PHONECAM_PORT=str(port), PHONECAM_CONFIG_DIR=tempfile.mkdtemp(),
                   PHONECAM_RUNTIME_DIR=tempfile.mkdtemp())
        d = subprocess.Popen([sys.executable, str(_util.ROOT / "phonecam"), "start", "--source", "fake",
                              "--device", DEVICE, "--res", "720p", "--bitrate", "4M"],
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            import http.client
            import json

            def post(path, body):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("POST", path, json.dumps(body), {"Content-Type": "application/json",
                                                            "Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                r.read()
                return r.status
            for _ in range(100):
                try:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                    c.request("GET", "/v2/status", headers={"Host": f"127.0.0.1:{port}"})
                    if c.getresponse().status == 200:
                        break
                except OSError:
                    time.sleep(0.2)
            r = subprocess.Popen(["gst-launch-1.0", "-q", "v4l2src", f"device={DEVICE}", "num-buffers=150",
                                  "!", "fakesink"], stderr=subprocess.PIPE, text=True)
            time.sleep(2)
            self.assertEqual(post("/v2/debug/fault", {"kind": "drop_link", "ms": 1000}), 200)
            _, err = r.communicate(timeout=40)
            self.assertEqual(r.returncode, 0, err)
            self.assertNotIn("ERROR", err)
        finally:
            d.terminate()
            try:
                d.wait(timeout=10)
            except subprocess.TimeoutExpired:
                d.kill()


if __name__ == "__main__":
    unittest.main()

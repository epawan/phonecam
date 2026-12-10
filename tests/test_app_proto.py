"""Pure protocol layer: framing, VIDEO <-> Packet bit layout, crypto vectors, beacons."""
import io
import json
import struct
import unittest

import _util
from phonecam_core import app_proto as ap
from phonecam_core.server_session import Packet, StreamError, build_packet

V = json.loads((_util.FIXTURES / "app_vectors.json").read_text())


def frames(data):
    return list(ap.FrameReader(io.BytesIO(data)))


class Framing(unittest.TestCase):
    def test_round_trip(self):
        data = ap.build_ctrl({"t": "ping", "id": 1}) + ap.build_video(Packet(5, True, False, b"\x00\x00\x01abc"))
        got = frames(data)
        self.assertEqual([t for t, _ in got], [ap.T_CTRL, ap.T_VIDEO])
        self.assertEqual(ap.parse_ctrl(got[0][1]), {"t": "ping", "id": 1})

    def test_truncation_ends_cleanly(self):
        data = ap.build_ctrl({"t": "a"}) + ap.build_ctrl({"t": "b"})
        for cut in (1, 3, 5, len(data) - 1, len(data) // 2):
            out = frames(data[:cut])
            self.assertLessEqual(len(out), 1)
        self.assertEqual(frames(b""), [])
        self.assertEqual(frames(struct.pack(">BI", ap.T_VIDEO, 10) + b"abc"), [])

    def test_oversize_raises(self):
        with self.assertRaises(StreamError):
            frames(struct.pack(">BI", ap.T_VIDEO, ap.MAX_FRAME + 1))
        with self.assertRaises(StreamError):
            frames(struct.pack(">BI", ap.T_CTRL, ap.MAX_CTRL + 1))
        with self.assertRaises(StreamError):
            ap.build_frame(ap.T_VIDEO, b"x" * (ap.MAX_FRAME + 1))
        with self.assertRaises(StreamError):
            ap.build_ctrl({"t": "x", "pad": "y" * ap.MAX_CTRL})

    def test_unknown_type_skipped(self):
        data = ap.build_frame(0x7F, b"hello") + ap.build_frame(0x00, b"") + ap.build_ctrl({"t": "ok"})
        got = frames(data)
        self.assertEqual(len(got), 1)
        self.assertEqual(ap.parse_ctrl(got[0][1])["t"], "ok")

    def test_zero_length_frame(self):
        self.assertEqual(frames(ap.build_frame(ap.T_CTRL, b"")), [(ap.T_CTRL, b"")])

    def test_bad_ctrl(self):
        for bad in (b"\xff", b"[1]", b"{}", b'{"t":5}', b"nope"):
            with self.assertRaises(StreamError):
                ap.parse_ctrl(bad)

    def test_short_video(self):
        with self.assertRaises(StreamError):
            ap.parse_video(b"1234567")


class VideoLayout(unittest.TestCase):
    def test_payload_equals_scrcpy_packet_layout(self):
        for pkt in (Packet(0, False, True, b"cfg"), Packet(123456, True, False, b"key"),
                    Packet(2**62 - 1, False, False, b"")):
            scrcpy = build_packet(pkt)
            self.assertEqual(ap.video_payload(pkt), scrcpy[:8] + pkt.data)
            self.assertEqual(ap.parse_video(ap.video_payload(pkt)), pkt)
            self.assertEqual(struct.unpack(">Q", scrcpy[:8])[0], struct.unpack(">Q", ap.video_payload(pkt)[:8])[0])


class Vectors(unittest.TestCase):
    def test_vectors(self):
        fp, np_, nd = (bytes.fromhex(V[k]) for k in ("fp_raw", "np", "nd"))
        self.assertEqual(ap.commit(nd), V["commit"])
        self.assertEqual(ap.sas_code(fp, np_, nd), V["sas"])
        sec = ap.derive_secret(fp, np_, nd, V["desktop_id"], V["device_id"])
        self.assertEqual(sec.hex(), V["secret"])
        args = (V["desktop_id"], V["device_id"], V["nonce_d"], V["nonce_p"], V["fp"])
        self.assertEqual(ap.mac_d(sec, *args), V["mac_d"])
        self.assertEqual(ap.mac_p(sec, *args), V["mac_p"])
        self.assertNotEqual(V["mac_d"], V["mac_p"])

    def test_sas_is_six_digits(self):
        for i in range(50):
            c = ap.sas_code(bytes([i]) * 32, b"n" * 32, b"d" * 32)
            self.assertRegex(c, r"^\d{6}$")

    def test_cert_fp(self):
        raw, hx = ap.cert_fp(b"der")
        self.assertEqual(hx, raw.hex())
        self.assertEqual(len(hx), 64)

    def test_macs_equal(self):
        self.assertTrue(ap.macs_equal("ab", "ab"))
        self.assertFalse(ap.macs_equal("ab", "ac"))


class Beacon(unittest.TestCase):
    INFO = {"id": "ab" * 16, "name": "RMX1901", "port": 47481, "fp8": "0123456789abcdef", "pair": True,
            "busy": False, "app": "0.3.0"}

    def test_round_trip(self):
        self.assertEqual(ap.beacon_parse(ap.beacon_build(self.INFO)), self.INFO)

    def test_probe_is_seven_bytes(self):
        self.assertEqual(len(ap.PROBE), 7)

    def test_garbage(self):
        good = ap.beacon_build(self.INFO)
        for bad in (b"", b"PCAM?1\n", b"PCAM!1\n", b"PCAM!1\nnot json", b"PCAM!1\n[]", good[:-3], b"\xff" * 20,
                    b"PCAM!1\n" + json.dumps({**self.INFO, "port": 0}).encode(),
                    b"PCAM!1\n" + json.dumps({**self.INFO, "port": True}).encode(),
                    b"PCAM!1\n" + json.dumps({**self.INFO, "id": "XYZ"}).encode(),
                    b"PCAM!1\n" + json.dumps({"port": 1}).encode(),
                    good + b" " * 600):
            self.assertIsNone(ap.beacon_parse(bad), bad[:30])

    def test_too_large_build(self):
        with self.assertRaises(ValueError):
            ap.beacon_build({**self.INFO, "name": "x" * 600})

    def test_ports_env(self):
        import os
        old = os.environ.get("PHONECAM_APP_PORT")
        try:
            os.environ["PHONECAM_APP_PORT"] = "5555"
            self.assertEqual(ap.app_port(), 5555)
            os.environ["PHONECAM_APP_PORT"] = "junk"
            self.assertEqual(ap.app_port(), 47481)
        finally:
            if old is None:
                os.environ.pop("PHONECAM_APP_PORT", None)
            else:
                os.environ["PHONECAM_APP_PORT"] = old
        self.assertEqual(ap.discovery_port(), 47480)


if __name__ == "__main__":
    unittest.main()

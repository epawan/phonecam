import io
import struct
import unittest

import _util  # noqa: F401
from phonecam_core import server_session as ss


def frame(pts_us, data, key=False, config=False):
    return ss.build_packet(ss.Packet(pts_us, key, config, data))


class Trickle(io.RawIOBase):
    """File-like that returns at most `n` bytes per read, to simulate split TCP reads."""
    def __init__(self, data, n):
        self.buf, self.n = io.BytesIO(data), n

    def read(self, size=-1):
        return self.buf.read(min(size, self.n) if size and size > 0 else self.n)


class CodecMeta(unittest.TestCase):
    def test_ok(self):
        meta = struct.pack(">III", 0x68323634, 1920, 1080)
        self.assertEqual(ss.parse_codec_meta(meta), (0x68323634, 1920, 1080))

    def test_wrong_codec_and_short(self):
        with self.assertRaises(ss.StreamError):
            ss.parse_codec_meta(struct.pack(">III", 0x68323635, 1, 1))
        with self.assertRaises(ss.StreamError):
            ss.parse_codec_meta(b"\0" * 5)


class Header(unittest.TestCase):
    def test_flags_and_pts(self):
        for key, config in [(False, False), (True, False), (False, True)]:
            hdr = frame(123456, b"abc", key, config)[:12]
            self.assertEqual(ss.parse_packet_header(hdr), (123456, key, config, 3))

    def test_pts_uses_low_62_bits(self):
        big = (1 << 62) - 1
        self.assertEqual(ss.parse_packet_header(frame(big, b"", True, True)[:12])[0], big)

    def test_pts_s(self):
        self.assertAlmostEqual(ss.Packet(1_500_000, False, False, b"").pts_s, 1.5)


class Reader(unittest.TestCase):
    def stream(self):
        return (frame(0, b"\0\0\0\1cfg", config=True) + frame(33_000, b"K" * 100, key=True)
                + frame(66_000, b"P" * 7) + frame(99_000, b""))

    def test_all_packets(self):
        pk = list(ss.PacketReader(io.BytesIO(self.stream())))
        self.assertEqual([p.pts_us for p in pk], [0, 33_000, 66_000, 99_000])
        self.assertEqual([(p.config, p.key) for p in pk], [(True, False), (False, True), (False, False), (False, False)])
        self.assertEqual(pk[1].data, b"K" * 100)
        self.assertEqual(pk[3].data, b"")

    def test_split_reads(self):
        for n in (1, 3, 11, 13, 50):
            pk = list(ss.PacketReader(Trickle(self.stream(), n)))
            self.assertEqual(len(pk), 4, n)

    def test_truncated_payload_is_clean_eof(self):
        data = self.stream()[:-5] + b""   # last packet is empty; cut into the 3rd instead
        data = frame(0, b"x" * 10) + frame(1, b"y" * 10)[:-4]
        self.assertEqual(len(list(ss.PacketReader(io.BytesIO(data)))), 1)

    def test_truncated_header_is_clean_eof(self):
        data = frame(0, b"x") + b"\x00\x01\x02"
        self.assertEqual(len(list(ss.PacketReader(io.BytesIO(data)))), 1)

    def test_empty(self):
        self.assertEqual(list(ss.PacketReader(io.BytesIO(b""))), [])

    def test_oversize_rejected(self):
        hdr = struct.pack(">QI", 0, ss.MAX_PACKET + 1)
        with self.assertRaises(ss.StreamError):
            list(ss.PacketReader(io.BytesIO(hdr)))


if __name__ == "__main__":
    unittest.main()

"""AppSource / AppSession against FakeAppPhone (synthetic stream, no decoder, loopback only)."""
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _util  # noqa: F401
from phonecam_core import app_proto as ap
from phonecam_core.pairing import PairStore, pair
from phonecam_core.server_session import StreamError

try:
    from phonecam_core.app_source import AppBackend, AppSource
    from phonecam_core.discovery import Discovery
    from phonecam_core.fake_app import FakeAppPhone, openssl_available, synthetic_packets
    HAVE = openssl_available()
except Exception:      # noqa: BLE001
    HAVE = False

PARAMS = {"size": "1280x720", "fps": 30, "bitrate": "4M"}


def wait(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def new_store():
    return PairStore(Path(tempfile.mkdtemp(prefix="pc-sess-")) / "pairings.json")


def pair_with(store, fake):
    fake.open_pairing()

    def code(_info):
        wait(lambda: fake.last_code is not None, 10)
        return fake.last_code
    return pair("127.0.0.1", fake.app_port, code, store)


@unittest.skipUnless(HAVE, "needs the openssl CLI")
class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAppPhone()
        self.store = new_store()
        self.dev = pair_with(self.store, self.fake)
        self.serial = "app:" + self.dev
        self.src = AppSource(self.store)
        self.sessions = []
        self.before = threading.active_count()

    def tearDown(self):
        for s in self.sessions:
            s.close()
        self.fake.close()

    def open(self, src=None, **kw):
        s = (src or self.src).open(self.serial, PARAMS, "0")
        self.sessions.append(s)
        return s

    def take(self, sess, n):
        out = []
        for p in sess.packets():
            out.append(p)
            if len(out) >= n:
                break
        return out


class Streaming(Base):
    def test_packets_identical_to_sent(self):
        s = self.open()
        self.assertEqual(s.size, (1280, 720))
        got = self.take(s, 12)
        self.assertTrue(got[0].config)
        sent = self.fake.sent[:len(got)]
        self.assertEqual([(p.pts_us, p.key, p.config, p.data) for p in got],
                         [(p.pts_us, p.key, p.config, p.data) for p in sent])
        ref = synthetic_packets(30)
        self.assertEqual(got[1].data, next(ref) and next(ref).data)
        self.assertEqual(self.fake.starts[0]["bitrate"], 4_000_000)
        self.assertEqual(self.fake.starts[0]["size"], "1280x720")

    def test_rtt_and_alive(self):
        s = self.open()
        threading.Thread(target=lambda: self.take(s, 10**6), daemon=True).start()
        self.assertTrue(wait(lambda: s.rtt_ms is not None, 10))
        self.assertLess(s.rtt_ms, 500)
        self.assertTrue(s.alive())

    def test_status_feeds_on_info(self):
        s = self.open()
        infos = []
        s.on_info = infos.append
        threading.Thread(target=lambda: self.take(s, 10**6), daemon=True).start()
        self.assertTrue(wait(lambda: infos, 10))
        i = infos[0]
        self.assertEqual((i["battery_pct"], i["charging"], i["thermal_status"], i["thermal_label"]),
                         (81, True, 0, "none"))
        self.assertIn("battery_temp_c", i)

    def test_set_bitrate_and_keyframe_reach_phone(self):
        s = self.open()
        self.assertTrue(s.set_bitrate(2_000_000))
        self.assertTrue(s.request_keyframe())
        self.assertTrue(wait(lambda: self.fake.sets and self.fake.keyframes, 10))
        self.assertEqual(self.fake.sets[0]["bitrate"], 2_000_000)

    def test_drop_link_ends_packets_and_alive_false(self):
        s = self.open()
        res = {}

        def run():
            res["n"] = len(self.take(s, 10**6))
        th = threading.Thread(target=run, daemon=True)
        th.start()
        self.assertTrue(wait(lambda: self.fake.sent, 10))
        t0 = time.monotonic()
        self.fake.drop_link(refuse_ms=1000)
        th.join(3)
        self.assertFalse(th.is_alive())
        self.assertTrue(wait(lambda: not s.alive(), 10))
        self.assertLess(time.monotonic() - t0, 3.2)

    def test_remote_paused_reflected(self):
        s = self.open()
        threading.Thread(target=lambda: self.take(s, 10**6), daemon=True).start()
        self.fake.remote_pause(True)
        self.assertTrue(wait(lambda: s.remote_paused, 10))
        self.fake.remote_pause(False)
        self.assertTrue(wait(lambda: not s.remote_paused, 10))

    def test_close_stops_camera_and_threads(self):
        s = self.open()
        th = threading.Thread(target=lambda: self.take(s, 10**6), daemon=True)
        th.start()
        self.assertTrue(wait(lambda: self.fake.sent, 10))
        t0 = time.monotonic()
        s.close()
        th.join(2)
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertFalse(th.is_alive())
        self.assertFalse(s._ping_thread.is_alive())
        self.assertTrue(wait(lambda: self.fake.stops >= 1, 10))

    def test_api_tunnel(self):
        s = self.open()
        s.api_handler = lambda m, p, b: (200, {"echo": [m, p, b]})
        threading.Thread(target=lambda: self.take(s, 10**6), daemon=True).start()
        r = self.fake.send_api("POST", "/v2/set", {"a": 1})
        self.assertEqual((r["code"], r["body"]), (200, {"echo": ["POST", "/v2/set", {"a": 1}]}))


class Failures(Base):
    def test_wrong_secret_rejected(self):
        p = self.store.get(self.dev)
        self.store.add_phone(self.dev, p["name"], p["model"], p["fp"], secrets.token_hex(32), p["addr"], p["port"])
        with self.assertRaises(StreamError) as cm:
            self.open()
        self.assertIn("authentication failed", str(cm.exception))
        self.assertEqual(self.fake.auth_failures, 1)

    def test_pinned_fingerprint_mismatch_says_repair(self):
        self.fake.wrong_cert()
        with self.assertRaises(StreamError) as cm:
            self.open()
        self.assertIn("re-pair", str(cm.exception))
        self.assertEqual(self.fake.sessions, 0)

    def test_forgotten_by_phone(self):
        self.fake.forget_all()
        with self.assertRaises(StreamError) as cm:
            self.open()
        self.assertIn("re-pair", str(cm.exception))

    def test_unknown_phone(self):
        with self.assertRaises(StreamError):
            self.src.open("app:" + "00" * 16, PARAMS, "0")

    def test_camera_busy_twice_then_success(self):
        self.fake.set_busy(2)
        t0 = time.monotonic()
        s = self.open()
        self.assertGreaterEqual(time.monotonic() - t0, 0.8)     # 0.3 + 0.6 back-off
        self.assertEqual(len(self.fake.starts), 3)
        self.assertEqual(s.size, (1280, 720))

    def test_camera_busy_forever_raises(self):
        self.fake.set_busy(99)
        with self.assertRaises(StreamError) as cm:
            self.open()
        self.assertIn("camera in use", str(cm.exception))

    def test_phone_gone(self):
        self.fake.close()
        with self.assertRaises(StreamError):
            self.open()


class Sessions(Base):
    def test_same_desktop_preempts_old_session(self):
        s1 = self.open()
        th = threading.Thread(target=lambda: self.take(s1, 10**6), daemon=True)
        th.start()
        self.assertTrue(wait(lambda: self.fake.sent, 10))
        s2 = self.open()
        th.join(3)
        self.assertFalse(th.is_alive(), "old session was preempted")
        self.assertEqual(len(self.take(s2, 3)), 3)

    def test_other_desktop_gets_busy(self):
        s1 = self.open()
        threading.Thread(target=lambda: self.take(s1, 10**6), daemon=True).start()
        other = new_store()
        pair_with(other, self.fake)           # a second computer pairs (window re-opened)
        src2 = AppSource(other)
        # the pairing above preempted nothing: session 1 is still active (different desktop)
        self.assertTrue(wait(lambda: self.fake.active is not None, 10))
        with self.assertRaises(StreamError) as cm:
            src2.open(self.serial, PARAMS, "0")
        self.assertIn("another computer", str(cm.exception))

    def test_cameras_from_hello(self):
        cams = self.src.cameras(self.serial)
        self.assertEqual([c["id"] for c in cams], ["0", "1"])
        self.assertEqual(self.src.shell(self.serial, "dumpsys battery"), "")
        self.assertIsNone(self.src.reverse(self.serial, 1, 2))

    def test_no_thread_leaks_after_close(self):
        s = self.open()
        s.close()
        self.assertTrue(wait(lambda: threading.active_count() <= self.before + 1, 10))


class FakeLifecycle(unittest.TestCase):
    @unittest.skipUnless(HAVE, "needs the openssl CLI")
    def test_fake_starts_and_stops_cleanly(self):
        before = {t.name for t in threading.enumerate()}
        f = FakeAppPhone()
        f.close()
        self.assertTrue(wait(lambda: {t.name for t in threading.enumerate()} <= before, 10))


@unittest.skipUnless(HAVE, "needs the openssl CLI")
class BackendAndDiscovery(Base):
    def test_backend_lists_only_seen_paired_phones(self):
        d = Discovery(port=0, probe_port=self.fake.disc_port, addrs_fn=lambda: ["127.0.0.1"], broadcast=False,
                      store=self.store)
        d.start()
        try:
            be = AppBackend(self.store, d)
            self.assertTrue(wait(lambda: be.devices(), 10))
            self.assertEqual(be.devices(), [(self.serial, False)])
            self.assertEqual(be.phone_id(self.serial), self.serial)
            self.store.update(self.dev, adb_serial="ABC")
            self.assertEqual(be.phone_id(self.serial), "ABC")
            self.store.remove(self.dev)
            self.assertEqual(be.devices(), [])
            src = AppSource(self.store, d)
            self.assertTrue(wait(lambda: d.peers(), 10))
            self.assertEqual(src.name, "app")
        finally:
            d.stop()


if __name__ == "__main__":
    unittest.main()

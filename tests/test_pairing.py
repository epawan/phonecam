"""Pairing store and the pairing flow against FakeAppPhone."""
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path

import _util  # noqa: F401
from phonecam_core import osdeps
from phonecam_core.pairing import PairStore


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pc-store-")
        self.path = Path(self.dir) / "sub" / "pairings.json"

    def test_desktop_id_stable_across_loads(self):
        a = PairStore(self.path)
        b = PairStore(self.path)
        self.assertEqual(a.desktop_id, b.desktop_id)
        self.assertEqual(len(a.desktop_id), 32)
        self.assertTrue(a.desktop_name)

    def test_default_path_uses_config_dir(self):
        s = PairStore()
        self.assertTrue((osdeps.config_dir() / "pairings.json").exists())
        self.assertTrue(s.desktop_id)

    def test_add_get_update_remove(self):
        s = PairStore(self.path)
        s.add_phone("ab" * 16, "RMX", "RMX1901", "f" * 64, "11" * 32, "10.0.0.5", 47481)
        s2 = PairStore(self.path)
        self.assertTrue(s2.is_paired("ab" * 16))
        self.assertEqual(s2.get("ab" * 16)["secret"], "11" * 32)
        s2.update("ab" * 16, addr="10.0.0.9", adb_serial="SER")
        self.assertEqual(PairStore(self.path).get("ab" * 16)["addr"], "10.0.0.9")
        self.assertFalse(s2.update("nope", addr="x"))
        self.assertEqual(s2.remove("zz"), [])
        self.assertEqual(s2.remove("abab"), ["ab" * 16])
        self.assertEqual(PairStore(self.path).phones(), {})

    def test_remove_all_and_ambiguous_prefix(self):
        s = PairStore(self.path)
        s.add_phone("aa" + "0" * 30, "a", "m", "f" * 64, "1" * 64)
        s.add_phone("ab" + "0" * 30, "b", "m", "f" * 64, "1" * 64)
        self.assertEqual(s.remove("a"), [])          # ambiguous prefix removes nothing
        self.assertEqual(len(s.remove("all")), 2)

    def test_atomic_write_leaves_no_tmp(self):
        s = PairStore(self.path)
        s.add_phone("ab" * 16, "n", "m", "f" * 64, "1" * 64)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["pairings.json"])
        json.loads(self.path.read_text())

    def test_corrupt_file_is_replaced(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        s = PairStore(self.path)
        self.assertEqual(len(s.desktop_id), 32)
        self.assertEqual(s.phones(), {})

    @unittest.skipIf(osdeps.IS_WINDOWS, "POSIX permissions")
    def test_file_mode_0600(self):
        s = PairStore(self.path)
        s.add_phone("ab" * 16, "n", "m", "f" * 64, "1" * 64)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_sees_changes_made_by_another_process(self):
        a, b = PairStore(self.path), PairStore(self.path)
        a.add_phone("ab" * 16, "n", "m", "f" * 64, "1" * 64)
        self.assertTrue(b.is_paired("ab" * 16))
        b.remove("all")
        self.assertFalse(a.is_paired("ab" * 16))
        a.add_phone("cd" * 16, "n2", "m", "f" * 64, "1" * 64)
        self.assertEqual(set(b.phones()), {"cd" * 16})      # b's write did not resurrect ab..

    def test_deleted_file_means_nothing_paired(self):
        s = PairStore(self.path)
        s.add_phone("ab" * 16, "n", "m", "f" * 64, "1" * 64)
        did = s.desktop_id
        os.remove(self.path)
        self.assertEqual(s.public_view(), {})
        self.assertFalse(s.is_paired("ab" * 16))
        self.assertEqual(s.desktop_id, did)

    def test_public_view_has_no_secret(self):
        s = PairStore(self.path)
        s.add_phone("ab" * 16, "n", "m", "f" * 64, "deadbeef" * 8, "1.2.3.4", 1)
        view = s.public_view()
        text = json.dumps(view)
        self.assertNotIn("deadbeef", text)
        self.assertNotIn("secret", text)
        self.assertEqual(view["ab" * 16]["fp8"], "f" * 16)


try:
    from phonecam_core import app_proto as ap
    from phonecam_core.fake_app import FakeAppPhone, openssl_available
    from phonecam_core.pairing import PairError, pair
    HAVE = openssl_available()
except Exception:      # noqa: BLE001
    HAVE = False


@unittest.skipUnless(HAVE, "needs the openssl CLI")
class FlowTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAppPhone()
        self.store = PairStore(Path(tempfile.mkdtemp(prefix="pc-flow-")) / "pairings.json")
        self.states = []

    def tearDown(self):
        self.fake.close()

    def run_pair(self, code_fn):
        return pair("127.0.0.1", self.fake.app_port, code_fn, self.store,
                    on_state=lambda n, **k: self.states.append(n))

    def right(self, info):
        end = time.monotonic() + 2
        while self.fake.last_code is None and time.monotonic() < end:
            time.sleep(0.01)
        return self.fake.last_code

    def test_right_code_both_stores_hold_same_secret(self):
        self.fake.open_pairing(auto_allow=True)
        dev = self.run_pair(self.right)
        self.assertEqual(dev, self.fake.device_id)
        mine = self.store.get(dev)
        self.assertEqual(bytes.fromhex(mine["secret"]), self.fake.paired[self.store.desktop_id])
        self.assertEqual(mine["fp"], self.fake.fp[1])
        self.assertEqual(self.states, ["connecting", "code", "confirmed", "done"])
        self.assertEqual(self.fake.last_desktop_name, self.store.desktop_name)
        self.assertFalse(self.fake.pair_open, "window closes after a successful pairing")

    def test_wrong_code_stores_nothing_and_aborts(self):
        self.fake.open_pairing()
        wrong = lambda info: "%06d" % ((int(self.right(info)) + 1) % 1000000)      # noqa: E731
        with self.assertRaises(PairError) as cm:
            self.run_pair(wrong)
        self.assertEqual(cm.exception.code, "wrong_code")
        self.assertEqual(self.store.phones(), {})
        self.assertEqual(self.fake.paired, {})
        deadline = time.monotonic() + 2
        while not self.fake.pair_aborts and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.fake.pair_aborts, 1)

    def test_cancel(self):
        self.fake.open_pairing()
        with self.assertRaises(PairError) as cm:
            self.run_pair(lambda info: None)
        self.assertEqual(cm.exception.code, "cancelled")

    def test_deny(self):
        self.fake.open_pairing(auto_allow="deny")
        with self.assertRaises(PairError) as cm:
            self.run_pair(self.right)
        self.assertEqual(cm.exception.code, "denied")
        self.assertEqual(self.store.phones(), {})

    def test_window_closed(self):
        with self.assertRaises(PairError) as cm:
            self.run_pair(self.right)
        self.assertEqual(cm.exception.code, "closed")

    def test_three_attempts_then_closed(self):
        self.fake.open_pairing()
        for _ in range(3):
            with self.assertRaises(PairError):
                self.run_pair(lambda info: "000000" if self.right(info) != "000000" else "000001")
        with self.assertRaises(PairError) as cm:
            self.run_pair(self.right)
        self.assertEqual(cm.exception.code, "closed")

    def test_commit_mismatch_aborts(self):
        self.fake.open_pairing()
        self.fake.tamper_commit = True
        with self.assertRaises(PairError) as cm:
            self.run_pair(lambda info: "123456")      # the phone never shows a code; whatever is typed fails
        self.assertIn(cm.exception.code, ("protocol", "wrong_code"))
        self.assertEqual(self.store.phones(), {})
        self.assertIsNone(self.fake.last_code)

    def test_waits_for_allow_tap(self):
        self.fake.open_pairing(auto_allow=False)
        threading.Timer(0.4, self.fake.allow).start()
        self.assertEqual(self.run_pair(self.right), self.fake.device_id)

    def test_unreachable(self):
        self.fake.close()
        with self.assertRaises(PairError) as cm:
            self.run_pair(self.right)
        self.assertEqual(cm.exception.code, "network")


if __name__ == "__main__":
    unittest.main()

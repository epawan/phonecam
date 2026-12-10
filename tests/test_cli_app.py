"""`phonecam pair|phones|unpair` against FakeAppPhone: in-process, and through a running (in-process) daemon."""
import builtins
import contextlib
import io
import os
import time
import unittest
from unittest import mock

import _util

try:
    from phonecam_core import cli
    from phonecam_core.fake_app import FakeAppPhone, openssl_available
    from phonecam_core.pairing import PairStore
    HAVE = openssl_available()
except Exception:      # noqa: BLE001
    HAVE = False
HAVE_DAEMON = HAVE and _util.have("gi")
if HAVE_DAEMON:
    import _daemon
    HAVE_DAEMON = _daemon.app_available()


def run(argv, typed=None):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), mock.patch.object(builtins, "input", lambda *_a: typed() if callable(typed) else typed):
        code = cli.main(argv)
    return code, out.getvalue()


def wait_code(fake):
    def f():
        end = time.monotonic() + 3
        while fake.last_code is None and time.monotonic() < end:
            time.sleep(0.02)
        return fake.last_code
    return f


@unittest.skipUnless(HAVE, "needs the openssl CLI")
class InProcess(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAppPhone()
        for f in ("pairings.json",):
            try:
                os.unlink(_util_config() / f)
            except OSError:
                pass

    def tearDown(self):
        self.fake.close()

    def test_pair_addr_success_then_phones_and_unpair(self):
        self.fake.open_pairing()
        code, out = run(["pair", "--addr", f"127.0.0.1:{self.fake.app_port}"], wait_code(self.fake))
        self.assertEqual(code, 0, out)
        self.assertIn("Tap Allow", out)
        self.assertIn("Paired with FakePhone", out)
        did = self.fake.device_id
        self.assertTrue(PairStore().is_paired(did))
        with mock.patch.dict(os.environ, {"PHONECAM_DISCOVERY_PORT": str(self.fake.disc_port)}):
            with mock.patch("phonecam_core.cli._discover_local", lambda store, s, a: _fake_disc(store, self.fake)):
                code, out = run(["phones"])
        self.assertEqual(code, 0)
        self.assertIn(did[:8], out)
        self.assertIn("paired", out)
        code, out = run(["unpair", did[:6]])
        self.assertEqual(code, 0, out)
        self.assertFalse(PairStore().is_paired(did))
        code, out = run(["unpair", "--all"])
        self.assertEqual(code, 1)

    def test_wrong_code_exit_2(self):
        self.fake.open_pairing()
        code, out = run(["pair", "--addr", f"127.0.0.1:{self.fake.app_port}"], lambda: "000000" if wait_code(self.fake)() != "000000" else "111111")
        self.assertEqual(code, 2, out)
        self.assertIn("Wrong code", out)
        self.assertEqual(PairStore().phones(), {})

    def test_denied_exit_2(self):
        self.fake.open_pairing(auto_allow="deny")
        code, out = run(["pair", "--addr", f"127.0.0.1:{self.fake.app_port}"], wait_code(self.fake))
        self.assertEqual(code, 2, out)

    def test_window_closed_exit_1(self):
        code, out = run(["pair", "--addr", f"127.0.0.1:{self.fake.app_port}"], "123456")
        self.assertEqual(code, 1, out)
        self.assertIn("pairing window", out)

    def test_none_found_exit_1(self):
        with mock.patch("phonecam_core.cli._discover_local", lambda store, s, a: _empty_disc()):
            code, out = run(["pair"])
        self.assertEqual(code, 1)
        self.assertIn("No phone is ready", out)

    def test_discovery_picks_single_phone(self):
        self.fake.open_pairing()
        with mock.patch("phonecam_core.cli._discover_local", lambda store, s, a: _fake_disc(store, self.fake)):
            code, out = run(["pair"], wait_code(self.fake))
        self.assertEqual(code, 0, out)
        self.assertIn("Found 'FakePhone'", out)

    def test_bad_addr_and_unpair_args(self):
        self.assertEqual(run(["pair", "--addr", "not an addr!"])[0], 1)
        self.assertEqual(run(["unpair"])[0], 2)

    def test_start_flags_parse(self):
        from phonecam_core import config
        args = mock.Mock(no_app=True, app_addr=["10.0.0.2"], adb_wifi_standby="on", source="fake")
        for k in ("camera", "res", "fps", "bitrate", "output_res", "decoder", "rotation", "device", "wifi", "no_adaptive"):
            setattr(args, k, None if k != "no_adaptive" else False)
        cfg = dict(config.DEFAULTS)
        cli.apply_args(cfg, args)
        self.assertEqual((cfg["app_wifi"], cfg["app_addrs"], cfg["adb_wifi_standby"]), (False, ["10.0.0.2"], True))


def _util_config():
    from phonecam_core import osdeps
    return osdeps.config_dir()


def _fake_disc(store, fake):
    from phonecam_core.discovery import Discovery
    d = Discovery(port=0, probe_port=fake.disc_port, addrs_fn=lambda: ["127.0.0.1"], broadcast=False, store=store)
    d.start()
    end = time.monotonic() + 3
    while not d.peers() and time.monotonic() < end:
        time.sleep(0.05)
    return d, d.peers()


def _empty_disc():
    class D:
        def stop(self):
            pass
    return D(), {}


@unittest.skipUnless(HAVE_DAEMON, "needs gi + x264enc + openssl")
class ThroughDaemon(unittest.TestCase):
    def setUp(self):
        self.d = _daemon.Daemon(app=True, pre_pair=False).start()
        self.env = mock.patch.dict(os.environ, {"PHONECAM_PORT": str(self.d.port)})
        self.env.start()
        self.pid = mock.patch.object(cli, "read_pid", lambda: 1)
        self.pid.start()

    def tearDown(self):
        self.pid.stop()
        self.env.stop()
        self.d.stop()

    def test_pair_through_daemon_then_phones_unpair(self):
        code, out = run(["pair"], wait_code(self.d.fake_app))
        self.assertEqual(code, 0, out)
        self.assertIn("Paired with FakePhone", out)
        self.assertTrue(self.d.stack.store.is_paired(self.d.fake_app.device_id))
        code, out = run(["phones"])
        self.assertEqual(code, 0)
        self.assertIn("paired", out)
        _, st = self.d.request("GET", "/v2/status")
        self.assertEqual(st["app"]["pairing"]["state"], "done")
        code, out = run(["unpair", self.d.fake_app.device_id[:8]])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.d.stack.store.is_paired(self.d.fake_app.device_id))

    def test_wrong_code_through_daemon(self):
        code, out = run(["pair"], "000000" if False else (lambda: "%06d" % ((int(wait_code(self.d.fake_app)()) + 1) % 10**6)))
        self.assertEqual(code, 2, out)
        self.assertIn("Wrong code", out)


if __name__ == "__main__":
    unittest.main()

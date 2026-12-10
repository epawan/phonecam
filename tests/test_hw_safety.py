"""VA-API probe safety, loopback self-repair, shutdown watchdog, device persistence.  Headless: subprocess, /proc
and sysfs are faked; nothing touches the GPU or /dev/video*."""
import io
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

import _util  # noqa: F401  (sets PHONECAM_* env to temp dirs)
from phonecam_core import cli, config, hwdecode, loopback, osdeps


class FakeProc:
    def __init__(self, out=b"VA_OK\n", rc=0, hang=False):
        self._out, self._rc, self._hang = out, rc, hang
        self._release = threading.Event()
        self.killed = False
        self.stdout = self

    def read(self):
        if self._hang:
            self._release.wait(30)      # a child stuck in the GPU driver
        return self._out

    def wait(self):
        return self._rc

    def kill(self):
        self.killed = True


class HwDecodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = mock.patch.object(hwdecode, "cache_path", lambda: pathlib.Path(self.tmp.name) / "hwdecode.json")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        k = mock.patch.object(hwdecode, "machine_key", lambda: "i915:0x8086|1.24|6.12")
        k.start()
        self.addCleanup(k.stop)

    def test_probe_ok_is_cached_safe(self):
        v, _ = hwdecode.run_probe(popen=lambda *a, **k: FakeProc())
        self.assertEqual(v, "safe")
        self.assertEqual(hwdecode.verdict(), "safe")
        self.assertEqual(hwdecode.choose("auto"), "va")

    def test_hung_probe_is_abandoned_and_unsafe(self):
        proc = FakeProc(hang=True)
        t0 = time.monotonic()
        v, detail = hwdecode.run_probe(timeout=0.3, popen=lambda *a, **k: proc)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(v, "unsafe")
        self.assertIn("did not finish", detail)
        self.assertTrue(proc.killed)
        self.assertEqual(hwdecode.choose("auto"), "sw")
        proc._release.set()

    def test_failed_probe_unsafe(self):
        v, _ = hwdecode.run_probe(popen=lambda *a, **k: FakeProc(b"ERROR boom\nVA_FAIL\n", 1))
        self.assertEqual(v, "unsafe")
        self.assertEqual(hwdecode.info()["verdict"], "unsafe")

    def test_other_machine_key_ignored(self):
        hwdecode.cache_path().write_text(json.dumps({"key": "other", "verdict": "safe"}))
        self.assertIsNone(hwdecode.verdict())

    def test_stale_pending_means_unsafe(self):
        hwdecode.cache_path().write_text(json.dumps({"key": hwdecode.machine_key(), "verdict": "pending",
                                                     "t": time.time() - 100, "pid": 999999999}))
        self.assertEqual(hwdecode.verdict(), "unsafe")

    def test_auto_unknown_uses_sw_and_probes_in_background(self):
        with mock.patch.object(hwdecode, "start_background_probe") as bg:
            self.assertEqual(hwdecode.choose("auto"), "sw")
            bg.assert_called_once()
        self.assertEqual(hwdecode.choose("sw"), "sw")
        self.assertEqual(hwdecode.choose("va"), "va")

    def test_probe_disabled_in_tests(self):
        self.assertFalse(hwdecode.probe_enabled())
        self.assertFalse(hwdecode.start_background_probe())


def _fake_proc(root, procs):
    """procs: {pid: (comm, state, [paths], [thread comms])}"""
    for pid, (comm, state, paths, threads) in procs.items():
        d = os.path.join(root, str(pid))
        os.makedirs(os.path.join(d, "fd"))
        for i, path in enumerate(paths):
            os.symlink(path, os.path.join(d, "fd", str(i)))
        with open(os.path.join(d, "stat"), "w") as f:
            f.write(f"{pid} ({comm}) {state} 1 1")
        for i, tc in enumerate(threads or [comm]):
            os.makedirs(os.path.join(d, "task", str(i)))
            with open(os.path.join(d, "task", str(i), "comm"), "w") as f:
                f.write(tc + "\n")


class LoopbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.proc = os.path.join(self.tmp.name, "proc")
        self.sysfs = os.path.join(self.tmp.name, "sys")
        os.makedirs(self.proc)
        self.calls = []

    def names(self, **n):
        for nr, name in n.items():
            d = os.path.join(self.sysfs, nr)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "name"), "w") as f:
                f.write(name + "\n")

    def run_cmd(self, cmd, **_):
        self.calls.append(cmd)
        return 0, ""

    def repair(self, existing=("/dev/video10", "/dev/video11"), access=True, caps=loopback.CAP_OUTPUT, **kw):
        return loopback.repair(proc=self.proc, sysfs=self.sysfs, caps_fn=lambda p: caps,
                               exists=lambda p: p in existing or p == loopback.CONTROL,
                               access=lambda p, m: access, which=lambda n: "/usr/bin/v4l2loopback-ctl",
                               run=self.run_cmd, **kw)

    def test_stray_quote_name_is_fine(self):
        self.assertTrue(loopback.name_matches('Phone Camera"', "Phone Camera"))
        self.assertTrue(loopback.name_matches('"PhoneCam internal (do not select)', "PhoneCam internal (do not select)"))
        self.assertFalse(loopback.name_matches("Dummy video device (0x0000)", "Phone Camera"))
        self.names(video10='Phone Camera"', video11='"PhoneCam internal (do not select)"')
        r = self.repair()
        self.assertEqual(r["status"], "ok")
        self.assertEqual(self.calls, [])

    def test_missing_device_is_added(self):
        self.names(video10="Phone Camera")
        r = self.repair(existing=("/dev/video10",))
        self.assertEqual(r["status"], "repaired")
        self.assertEqual(self.calls, [["/usr/bin/v4l2loopback-ctl", "add", "-x", "1", "-n",
                                       "PhoneCam internal (do not select)", "/dev/video11"]])

    def test_capture_only_unused_is_recreated(self):
        self.names(video10="Phone Camera", video11="PhoneCam internal (do not select)")
        r = self.repair(caps=loopback.CAP_CAPTURE, only=["/dev/video10"])
        self.assertEqual(r["status"], "repaired")
        self.assertEqual(self.calls[0], ["/usr/bin/v4l2loopback-ctl", "delete", "/dev/video10"])
        self.assertEqual(self.calls[1][-1], "/dev/video10")
        self.assertIn("Phone Camera", self.calls[1])

    def test_held_device_is_never_deleted(self):
        self.names(video10="Wrong", video11="PhoneCam internal (do not select)")
        _fake_proc(self.proc, {4242: ("zoom", "S", ["/dev/video10"], None)})
        r = self.repair()
        self.assertEqual(r["status"], "busy")
        self.assertEqual(self.calls, [])
        self.assertIn("pid 4242 (zoom", r["message"])

    def test_stuck_holder_means_reboot(self):
        self.names(video10="Wrong", video11="PhoneCam internal (do not select)")
        _fake_proc(self.proc, {777: ("python3", "D", ["/dev/video10"], ["python3", "python3:rcs0"])})
        r = self.repair()
        self.assertEqual(r["status"], "reboot")
        self.assertEqual(self.calls, [])
        self.assertIn("Reboot", loopback.describe(r))
        self.assertEqual(loopback.EXIT[r["status"]], 4)

    def test_no_access_suggests_sudo(self):
        self.names(video10="Phone Camera")
        r = self.repair(existing=("/dev/video10",), access=False)
        self.assertEqual(r["status"], "no_access")
        self.assertIn("sudo modprobe", loopback.describe(r))
        self.assertEqual(self.calls, [])

    def test_ensure_at_start_ignores_foreign_devices(self):
        self.assertIsNone(loopback.ensure_at_start("/dev/video12"))


class DeviceAndShutdownTest(unittest.TestCase):
    def test_save_config_never_rewrites_device(self):
        p = osdeps.config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"device": "/dev/video10"}))
        cfg = config.load_config()
        cfg["device"] = "/dev/video12"       # e.g. a one-off `phonecam start --device /dev/video12`
        cfg["fps"] = 24
        config.save_config(cfg)
        on_disk = json.loads(p.read_text())
        self.assertEqual(on_disk["device"], "/dev/video10")
        self.assertEqual(on_disk["fps"], 24)
        p.unlink()

    def test_missing_foreign_device_falls_back_to_phone_camera(self):
        cfg = {"device": "/dev/video12"}
        with mock.patch.object(loopback, "is_phonecam_device", return_value=True), \
             mock.patch.object(loopback, "ensure_at_start", return_value=None), \
             mock.patch.object(cli.os.path, "exists", side_effect=lambda p: p == "/dev/video10"), \
             mock.patch("sys.stdout", io.StringIO()):
            self.assertIsNone(cli._check_output_device(cfg))
        self.assertEqual(cfg["device"], "/dev/video10")

    def test_missing_device_without_phone_camera_is_an_error(self):
        cfg = {"device": "/dev/video12"}
        with mock.patch.object(loopback, "is_phonecam_device", return_value=False), \
             mock.patch.object(loopback, "ensure_at_start", return_value=None), \
             mock.patch.object(cli.os.path, "exists", return_value=False):
            err = cli._check_output_device(cfg)
        self.assertIn("/dev/video12 not found", err)
        self.assertEqual(cfg["device"], "/dev/video12")

    def test_reboot_needed_blocks_start(self):
        cfg = {"device": "/dev/video10"}
        r = {"status": loopback.REBOOT, "message": "held by a stuck process", "devices": []}
        with mock.patch.object(loopback, "ensure_at_start", return_value=r), \
             mock.patch.object(cli.os.path, "exists", return_value=True), \
             mock.patch("sys.stdout", io.StringIO()):
            self.assertIn("stuck", cli._check_output_device(cfg))

    def test_watchdog_forces_exit_when_stuck(self):
        exited = threading.Event()
        osdeps.runtime_dir().mkdir(parents=True, exist_ok=True)
        osdeps.pid_path().write_text("1")
        cli._exit_watchdog(0.1, exit_fn=lambda rc: exited.set(), log=lambda *a, **k: None)
        self.assertTrue(exited.wait(2))
        self.assertFalse(osdeps.pid_path().exists())

    def test_watchdog_quiet_when_shutdown_finishes(self):
        exited = threading.Event()
        done = cli._exit_watchdog(0.2, exit_fn=lambda rc: exited.set(), log=lambda *a, **k: None)
        done.set()
        self.assertFalse(exited.wait(0.5))


if __name__ == "__main__":
    unittest.main()

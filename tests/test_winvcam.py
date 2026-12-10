"""Windows virtual camera (bundled Unity Capture, OBS fallback), setup-needed web API and the exe launcher.
All Windows boundaries (winreg, UAC/ShellExecute, regsvr32, pyvirtualcam) are mocked."""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

import _util  # noqa: F401

from phonecam_core import winvcam
from phonecam_core.control import SetupNeeded, handle_api

ROOT = Path(__file__).resolve().parent.parent
UNITY = r"SOFTWARE\Classes\CLSID\{5C2CD55C-92AD-4999-8666-912BD3E70010}"
OBS = r"SOFTWARE\Classes\CLSID\{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"


def fake_reg(*keys):
    keys = set(keys)

    def open_key(_h, path):
        if path not in keys:
            raise OSError("no key")
        return path
    return types.SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=open_key, CloseKey=lambda k: None, keys=keys)


class BackendChoice(unittest.TestCase):
    def test_auto_prefers_unity_then_obs(self):
        self.assertEqual(winvcam.choose_backend("auto", fake_reg(UNITY, OBS)), ["unitycapture", "obs"])
        self.assertEqual(winvcam.choose_backend("auto", fake_reg(OBS)), ["obs"])
        self.assertEqual(winvcam.choose_backend("auto", fake_reg()), ["unitycapture", "obs"])
        self.assertEqual(winvcam.choose_backend("obs", fake_reg(UNITY)), ["obs"])

    def test_status_missing_only_when_both_absent(self):
        self.assertTrue(winvcam.status(fake_reg())["missing"])
        self.assertFalse(winvcam.status(fake_reg(OBS))["missing"])
        self.assertFalse(winvcam.status(fake_reg(UNITY))["missing"])

    def test_wow64_key_counts(self):
        self.assertTrue(winvcam.obs_installed(fake_reg(OBS.replace(r"Classes\CLSID", r"Classes\WOW6432Node\CLSID"))))


class Bundled(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="pc-uc-"))
        self.pins = dict(winvcam.UNITY_DLLS)
        (self.dir / "UnityCaptureFilter64.dll").write_bytes(b"good64")
        (self.dir / "UnityCaptureFilter32.dll").write_bytes(b"tampered")
        winvcam.UNITY_DLLS["UnityCaptureFilter64.dll"] = winvcam.sha256(self.dir / "UnityCaptureFilter64.dll")

    def tearDown(self):
        winvcam.UNITY_DLLS.clear()
        winvcam.UNITY_DLLS.update(self.pins)

    def test_only_checksum_matches_are_used(self):
        self.assertEqual([p.name for p in winvcam.bundled_dlls(self.dir)], ["UnityCaptureFilter64.dll"])

    def test_regsvr32_register_names_device_and_unregister(self):
        calls = []
        run = lambda cmd, **kw: (calls.append(cmd), types.SimpleNamespace(returncode=0))[1]
        ok, _ = winvcam.run_regsvr32(directory=self.dir, run=run)
        self.assertTrue(ok)
        self.assertEqual(calls[0][1:3], ["/s", "/i:UnityCaptureName=PhoneCam"])
        self.assertTrue(calls[0][-1].endswith("UnityCaptureFilter64.dll"))
        calls.clear()
        winvcam.run_regsvr32(unregister=True, directory=self.dir, run=run)
        self.assertEqual(calls[0][1:3], ["/s", "/u"])

    def test_regsvr32_failure_reported(self):
        run = lambda cmd, **kw: types.SimpleNamespace(returncode=5)
        ok, msg = winvcam.run_regsvr32(directory=self.dir, run=run)
        self.assertFalse(ok)
        self.assertIn("regsvr32 failed", msg)

    def test_register_elevates_and_handles_decline(self):
        os.environ["PHONECAM_UNITYCAPTURE_DIR"] = str(self.dir)
        try:
            reg = fake_reg()
            seen = []

            def runas(exe, params, cwd):
                seen.append(params)
                reg.keys.add(UNITY)
                return 0
            ok, _ = winvcam.register(runas=runas, winreg=reg)
            self.assertTrue(ok)
            self.assertIn("vcam register --elevated", seen[0])
            ok, msg = winvcam.register(runas=lambda *a: None, winreg=fake_reg())
            self.assertFalse(ok)
            self.assertIn("declined", msg)
        finally:
            del os.environ["PHONECAM_UNITYCAPTURE_DIR"]

    def test_first_run_asks_once(self):
        os.environ["PHONECAM_UNITYCAPTURE_DIR"] = str(self.dir)
        try:
            marker = self.dir / "asked"
            n = []
            runas = lambda *a: n.append(1)       # returns None = declined
            self.assertIsNotNone(winvcam.first_run(marker, runas=runas, winreg=fake_reg()))
            self.assertIsNone(winvcam.first_run(marker, runas=runas, winreg=fake_reg()))
            self.assertEqual(len(n), 1)
            self.assertIsNone(winvcam.first_run(self.dir / "m2", runas=runas, winreg=fake_reg(UNITY)))
        finally:
            del os.environ["PHONECAM_UNITYCAPTURE_DIR"]


class AvOutputFallback(unittest.TestCase):
    def _pv(self, works):
        made = []

        class Camera:
            def __init__(self, w, h, fps, fmt=None, backend=None, **kw):
                if backend not in works:
                    raise RuntimeError(f"{backend} not installed")
                made.append(backend)
        return types.SimpleNamespace(Camera=Camera, PixelFormat=types.SimpleNamespace(NV12="NV12")), made

    def test_falls_back_to_obs_then_reports_both_missing(self):
        from phonecam_core.media import av_backend
        pv, made = self._pv({"obs"})
        sys.modules["pyvirtualcam"] = pv
        try:
            out = av_backend.AvOutput(1280, 720, 30, backend="auto")
            out.open(order=["unitycapture", "obs"])
            self.assertEqual((made, out.backend_used), (["obs"], "obs"))
            sys.modules["pyvirtualcam"], _ = self._pv(set())
            with self.assertRaises(av_backend.VcamMissing) as cm:
                av_backend.AvOutput(1280, 720, 30).open(order=["unitycapture", "obs"])
            self.assertIn("OBS", str(cm.exception))
            self.assertEqual(cm.exception.kind, "no_vcam")
        finally:
            sys.modules.pop("pyvirtualcam", None)


class SetupNeededApi(unittest.TestCase):
    def test_status_settings_register_and_quit(self):
        st = {"unitycapture": False, "obs": False, "bundled": True, "missing": True, "obs_url": winvcam.OBS_URL}
        s = SetupNeeded("No virtual camera", "no_vcam", vcam_status=lambda: st, register=lambda: (True, "ok"))
        code, snap = handle_api(s, "GET", "/v2/status", None)
        self.assertEqual((code, snap["state"], snap["error_kind"], snap["vcam"]["missing"]), (200, "error", "no_vcam", True))
        self.assertEqual(handle_api(s, "POST", "/v2/set", {"fps": 7})[0], 400)
        self.assertEqual(handle_api(s, "POST", "/v2/set", {"adaptive": False})[0], 200)
        self.assertEqual(handle_api(s, "POST", "/v2/app/pair", {"device_id": "ab"})[0], 400)
        code, r = handle_api(s, "POST", "/v2/vcam/register", {})
        self.assertEqual((code, r["ok"], s.retry, s.stopping), (200, True, True, True))
        s2 = SetupNeeded("x", "output", vcam_status=lambda: st)
        handle_api(s2, "POST", "/v2/action", {"action": "quit"})
        self.assertEqual((s2.stopping, s2.retry), (True, False))

    def test_register_path_404_on_normal_daemon(self):
        self.assertEqual(handle_api(types.SimpleNamespace(), "POST", "/v2/vcam/register", {})[0], 404)


class Launcher(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("phonecam_win", ROOT / "packaging/windows/phonecam_win.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def test_no_args_registers_then_starts_with_ui(self):
        calls = []
        rc = self.mod.launch([], lambda a: calls.append(a) or 0, lambda: None, calls.append,
                             lambda: calls.append("first") or None, 7748)
        self.assertEqual((rc, calls), (0, ["first", ["start", "--open-ui"]]))

    def test_second_launch_opens_ui_only(self):
        calls = []
        self.mod.launch([], lambda a: calls.append(a), lambda: 123, calls.append, lambda: 1 / 0, 7750)
        self.assertEqual(calls, ["http://127.0.0.1:7750/"])

    def test_args_pass_through_and_setup_errors_do_not_block(self):
        calls = []
        self.mod.launch(["status"], calls.append, lambda: None, None, None, 1)
        self.mod.launch([], calls.append, lambda: None, None, lambda: 1 / 0, 1)
        self.assertEqual(calls, [["status"], ["start", "--open-ui"]])


if __name__ == "__main__":
    unittest.main()

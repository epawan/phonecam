"""Windows code paths run here with stubbed av / pyvirtualcam / numpy, in a clean subprocess so
the patched platform never leaks into other tests."""
import json
import re
import subprocess
import sys
import unittest

import _util

SCRIPT = r'''
import json, os, pkgutil, sys, types
sys.path.insert(0, ROOT)

class Arr:
    def __init__(self, shape): self.shape = shape
    def __setitem__(self, k, v): pass
    def __getitem__(self, k): return self
np = types.ModuleType("numpy"); np.uint8 = "u8"; np.empty = lambda shape, dtype=None: Arr(shape)

sent = []
class Camera:
    def __init__(self, w, h, fps, fmt=None, **kw): self.args = (w, h, fps, fmt, kw)
    def send(self, f): sent.append(f)
    def close(self): self.closed = True
pv = types.ModuleType("pyvirtualcam"); pv.Camera = Camera
pv.PixelFormat = types.SimpleNamespace(NV12="NV12")
av = types.ModuleType("av")
av.AVError = type("AVError", (Exception,), {})
sys.modules.update(numpy=np, pyvirtualcam=pv, av=av)

from phonecam_core import osdeps
osdeps.IS_WINDOWS = True
import subprocess
for n, v in (("CREATE_NO_WINDOW", 0x08000000), ("DETACHED_PROCESS", 8), ("CREATE_NEW_PROCESS_GROUP", 512)):
    setattr(subprocess, n, v)
os.environ["PHONECAM_MEDIA"] = "av"

import phonecam_core
skip = {"legacy_source", "gst_backend"}          # Linux-only by design
imported = []
for m in pkgutil.walk_packages(phonecam_core.__path__, "phonecam_core."):
    if m.name.split(".")[-1] in skip:
        continue
    __import__(m.name)
    imported.append(m.name)

from phonecam_core.media import get_backend
b = get_backend()
out = b.Output(1280, 720, 30, backend="obs")
out.open()
frame = b.render_card("Paused", 1280, 720)
out.push(frame)
res = {
    "imported": imported, "backend": b.name, "sent": len(sent),
    "cam_fmt": out.cam.args[3], "cam_backend": out.cam.args[4].get("backend"),
    "error": out.poll_error(), "gi_loaded": "gi" in sys.modules,
    "gst_loaded": "phonecam_core.media.gst_backend" in sys.modules,
    "flags": osdeps.popen_flags(),
}
out.close()
print("RESULT" + json.dumps(res))
'''


class WindowsGuards(unittest.TestCase):
    def test_modules_import_and_av_output_runs_on_stubs(self):
        r = subprocess.run([sys.executable, "-I", "-c", SCRIPT.replace("ROOT", repr(str(_util.ROOT)))],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        res = json.loads(r.stdout.split("RESULT", 1)[1])
        self.assertEqual(res["backend"], "av")
        self.assertEqual((res["sent"], res["cam_fmt"], res["cam_backend"], res["error"]), (1, "NV12", "obs", None))
        self.assertEqual(res["flags"], {"creationflags": 0x08000000})
        self.assertFalse(res["gi_loaded"], "GStreamer imported on the Windows path")
        self.assertFalse(res["gst_loaded"])
        self.assertGreater(len(res["imported"]), 5)

    def test_no_linux_only_imports_at_module_top_level(self):
        # fcntl / gi / termios / pwd must only be imported lazily inside functions
        bad = []
        for p in (_util.ROOT / "phonecam_core").rglob("*.py"):
            if p.name in ("legacy_source.py", "gst_backend.py"):
                continue
            for i, line in enumerate(p.read_text().splitlines(), 1):
                if re.match(r"(import|from)\s+(fcntl|gi|termios|pwd|resource)\b", line):
                    bad.append(f"{p.name}:{i}: {line}")
        self.assertEqual(bad, [])

    def test_windows_path_uses_localappdata(self):
        script = ("import sys,os; sys.path.insert(0,%r); os.environ['LOCALAPPDATA']='/x/L';"
                  "from phonecam_core import osdeps; osdeps.IS_WINDOWS=True;"
                  "os.environ.pop('PHONECAM_CONFIG_DIR',None);"
                  "print(osdeps.config_dir())" % str(_util.ROOT))
        r = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=30,
                           env={})
        self.assertEqual(r.stdout.strip().replace("\\", "/"), "/x/L/PhoneCam", r.stderr[-500:])


if __name__ == "__main__":
    unittest.main()

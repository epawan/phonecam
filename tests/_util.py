"""Shared helpers: make `phonecam_core` importable from the repo and keep tests off the real config."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Never touch ~/.config/phonecam or the running daemon's runtime dir.
_TMP = tempfile.mkdtemp(prefix="phonecam-test-")
os.environ["PHONECAM_CONFIG_DIR"] = os.path.join(_TMP, "config")
os.environ["PHONECAM_RUNTIME_DIR"] = os.path.join(_TMP, "run")
os.environ.setdefault("PHONECAM_PORT", "0")
os.environ["PHONECAM_HWPROBE"] = "0"      # tests never run the VA-API probe (it can hang a GPU driver)


def fixture(name):
    return (FIXTURES / name).read_text()


def have(module):
    import importlib
    try:
        importlib.import_module(module)
        return True
    except Exception:
        return False

"""Per-OS paths and subprocess helpers. The only module that knows where things live."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
APP = "PhoneCam" if IS_WINDOWS else "phonecam"


def _local_appdata():
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def config_dir():
    env = os.environ.get("PHONECAM_CONFIG_DIR")      # tests use this; never touches the real config
    if env:
        return Path(env)
    if IS_WINDOWS:
        return _local_appdata() / "PhoneCam"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "phonecam"


def runtime_dir():
    env = os.environ.get("PHONECAM_RUNTIME_DIR")
    if env:
        return Path(env)
    if IS_WINDOWS:
        return _local_appdata() / "PhoneCam" / "run"
    return Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "phonecam"


def control_port():
    try:
        return int(os.environ.get("PHONECAM_PORT", "7748"))
    except ValueError:
        return 7748


def config_path():
    return config_dir() / "config.json"


def pid_path():
    return runtime_dir() / "phonecam.pid"


def log_path():
    return runtime_dir() / "phonecam.log"


def preview_socket():
    return runtime_dir() / "preview.sock"


def frozen():
    return bool(getattr(sys, "frozen", False))


def _scrcpy_home_candidates():
    if frozen():                      # PyInstaller build: adb.exe + scrcpy-server sit next to the exe
        yield Path(sys.executable).parent / "scrcpy"
    if IS_WINDOWS:
        yield _local_appdata() / "PhoneCam" / "scrcpy"
    else:
        yield Path.home() / ".local" / "share" / "scrcpy"


def adb_path():
    if IS_WINDOWS:
        for d in _scrcpy_home_candidates():
            p = d / "adb.exe"
            if p.exists():
                return str(p)
    return shutil.which("adb") or "adb"


def scrcpy_path():
    if IS_WINDOWS:
        for d in _scrcpy_home_candidates():
            p = d / "scrcpy.exe"
            if p.exists():
                return str(p)
    for p in (shutil.which("scrcpy"), str(Path.home() / ".local/bin/scrcpy")):
        if p and os.access(p, os.X_OK):
            return p
    return None


def scrcpy_server_path():
    env = os.environ.get("PHONECAM_SERVER_JAR")
    if env and os.path.exists(env):
        return env
    for d in _scrcpy_home_candidates():
        p = d / "scrcpy-server"
        if p.exists():
            return str(p)
    for p in (Path("/usr/share/phonecam/scrcpy-server"), Path("/usr/local/share/phonecam/scrcpy-server")):
        if not IS_WINDOWS and p.exists():      # shipped by the deb / rpm / Arch packages
            return str(p)
    sp = scrcpy_path()
    if sp:
        for p in (Path(sp).resolve().parent / "scrcpy-server",
                  Path(sp).resolve().parent.parent / "share" / "scrcpy" / "scrcpy-server"):
            if p.exists():
                return str(p)
    return None


def popen_flags():
    """Extra subprocess kwargs: no console window on Windows, own session on Linux."""
    if IS_WINDOWS:
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def detached_flags():
    if IS_WINDOWS:
        return {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def notify_desktop(msg):
    """Desktop notification on Linux; log only elsewhere."""
    if not IS_WINDOWS and shutil.which("notify-send"):
        try:
            subprocess.run(["notify-send", "-a", "PhoneCam", "-i", "camera-web", "PhoneCam", msg],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (subprocess.SubprocessError, OSError):
            pass

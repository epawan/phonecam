"""Windows virtual camera: the bundled Unity Capture DirectShow filter (MIT, github.com/schellingb/UnityCapture),
with OBS Virtual Camera as the fallback.  Importable anywhere; winreg/ctypes are only touched on Windows.

The filter is registered once, elevated (one UAC prompt), with `regsvr32 /s /i:UnityCaptureName=PhoneCam <dll>`
so apps list it as "PhoneCam".  pyvirtualcam's "unitycapture" backend finds it by that registered name.
"""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from . import osdeps

# Pinned: schellingb/UnityCapture master @ 2023-04-14 (keep in step with packaging/versions.env).
UNITY_COMMIT = "3ed54c325e0ad71afcf4f246c07e5e17b3d7f2d2"
UNITY_DLLS = {      # file -> sha256
    "UnityCaptureFilter64.dll": "72812f5363d8ecb45632253f8c8c888844b1b62e27616f3c8cc21064ccde25e5",
    "UnityCaptureFilter32.dll": "aa3ebdf03dea7f3aab3dd7b724751f49ed71672256b57c6a19aa6809cabf30ba",
}
UNITY_CLSID = {"UnityCaptureFilter64.dll": "{5C2CD55C-92AD-4999-8666-912BD3E70010}",
               "UnityCaptureFilter32.dll": "{5C2CD55C-92AD-4999-8666-912BD3E70020}"}
OBS_CLSID = "{A3FCE0F5-3493-419F-958A-ABA1250EC20B}"
DEVICE_NAME = "PhoneCam"
OBS_URL = "https://obsproject.com/download"
BACKENDS = ("auto", "unitycapture", "obs")


def _reg_has_clsid(clsid, winreg=None):
    if winreg is None:
        if not osdeps.IS_WINDOWS:
            return False
        import winreg     # noqa: PLC0415
    for sub in (r"SOFTWARE\Classes\CLSID", r"SOFTWARE\Classes\WOW6432Node\CLSID"):
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub + "\\" + clsid))
            return True
        except OSError:
            continue
    return False


def unity_registered(winreg=None):
    return _reg_has_clsid(UNITY_CLSID["UnityCaptureFilter64.dll"], winreg)


def obs_installed(winreg=None):
    return _reg_has_clsid(OBS_CLSID, winreg)


def choose_backend(setting="auto", winreg=None):
    """Backend order to try.  'auto': Unity Capture when registered, then OBS when present, else both (the
    open errors then explain what is missing)."""
    if setting in ("unitycapture", "obs"):
        return [setting]
    order = []
    if unity_registered(winreg):
        order.append("unitycapture")
    if obs_installed(winreg):
        order.append("obs")
    return order or ["unitycapture", "obs"]


def status(winreg=None):
    """For /v2/status and the web UI."""
    u, o = unity_registered(winreg), obs_installed(winreg)
    return {"unitycapture": u, "obs": o, "bundled": bool(bundled_dlls()), "device_name": DEVICE_NAME,
            "obs_url": OBS_URL, "missing": not (u or o)}


def bundled_dir():
    env = os.environ.get("PHONECAM_UNITYCAPTURE_DIR")
    if env:
        return Path(env)
    base = Path(getattr(sys, "_MEIPASS", "") or Path(sys.executable).parent) if getattr(sys, "frozen", False) \
        else Path(__file__).resolve().parent.parent
    for d in (base / "unitycapture", Path(sys.executable).parent / "unitycapture"):
        if d.is_dir():
            return d
    return base / "unitycapture"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def bundled_dlls(directory=None):
    """Bundled DLLs whose checksum matches the pin (a tampered or wrong file is never registered)."""
    d = Path(directory) if directory else bundled_dir()
    out = []
    for name, want in UNITY_DLLS.items():
        p = d / name
        try:
            if p.is_file() and sha256(p) == want:
                out.append(p)
        except OSError:
            pass
    return out


def regsvr32_commands(dlls, unregister=False):
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "regsvr32.exe")
    if unregister:
        return [[exe, "/s", "/u", str(p)] for p in dlls]
    return [[exe, "/s", f"/i:UnityCaptureName={DEVICE_NAME}", str(p)] for p in dlls]


def run_regsvr32(unregister=False, directory=None, run=subprocess.run):
    """Already elevated: (un)register the bundled filters.  -> (ok, message)."""
    dlls = bundled_dlls(directory)
    if not dlls:
        return False, f"Unity Capture filter not found (or checksum mismatch) in {directory or bundled_dir()}"
    for cmd in regsvr32_commands(dlls, unregister):
        r = run(cmd, capture_output=True, timeout=60)
        if r.returncode:
            return False, f"regsvr32 failed ({r.returncode}) for {Path(cmd[-1]).name}"
    return True, "PhoneCam virtual camera " + ("removed" if unregister else "installed")


def elevate_args(unregister=False):
    """(exe, params) that re-runs this program elevated to do the registration."""
    verb = "unregister" if unregister else "register"
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(["vcam", verb, "--elevated"])
    return sys.executable, subprocess.list2cmdline(["-m", "phonecam_core.cli", "vcam", verb, "--elevated"])


def _shell_runas(exe, params, cwd=None):      # pragma: no cover - Windows only
    """ShellExecuteEx 'runas' and wait.  -> exit code, or None when the user declined the UAC prompt."""
    import ctypes
    from ctypes import wintypes

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    sei = SEI(cbSize=ctypes.sizeof(SEI), fMask=0x40, lpVerb="runas", lpFile=exe, lpParameters=params,
              lpDirectory=cwd, nShow=0)      # SEE_MASK_NOCLOSEPROCESS, SW_HIDE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        return None
    ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 120000)
    code = wintypes.DWORD()
    ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(sei.hProcess)
    return code.value


def register(unregister=False, runas=None, winreg=None):
    """Ask for elevation once and (un)register.  -> (ok, message)."""
    if not osdeps.IS_WINDOWS and runas is None:
        return False, "the PhoneCam virtual camera filter is Windows-only"
    if not unregister and not bundled_dlls():
        return False, "Unity Capture filter is not bundled with this copy of PhoneCam"
    exe, params = elevate_args(unregister)
    code = (runas or _shell_runas)(exe, params, str(Path(__file__).resolve().parent.parent))
    if code is None:
        return False, "Windows did not allow the change (the permission prompt was declined)"
    if code:
        return False, f"registration failed (exit code {code})"
    ok = unity_registered(winreg) != unregister
    return ok, ("PhoneCam virtual camera " + ("removed" if unregister else "installed")) if ok else \
        "registration did not take effect"


def first_run(marker=None, runas=None, winreg=None):
    """PhoneCam.exe start: register the bundled filter once (one UAC prompt, never asked again).
    -> None (nothing to do) or (ok, message)."""
    marker = Path(marker) if marker else osdeps.config_dir() / "unitycapture-asked"
    if unity_registered(winreg) or marker.exists() or not bundled_dlls():
        return None
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(UNITY_COMMIT + "\n")
    except OSError:
        pass
    return register(runas=runas, winreg=winreg)


def missing_message():
    return ("No virtual camera is installed. Select “Install PhoneCam camera” (Windows asks for permission once), "
            f"or install OBS Studio 30+ from {OBS_URL} and click Start Virtual Camera once.")

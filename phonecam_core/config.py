"""Settings, validation and the quality ladder. Pure apart from load/save."""
import json
import re
from . import osdeps

DEFAULTS = {
    "camera": "0",
    "res": "1080p",          # manual resolution / adaptive ceiling
    "fps": 30,
    "bitrate": "8M",
    "adaptive": True,
    "prefer_usb": True,
    "output_res": "720p",    # fixed for the daemon lifetime
    "output_fps": 30,
    "decoder": "auto",       # auto | va | sw
    "device": "/dev/video10",
    "internal_device": "/dev/video11",   # legacy mode only
    "wifi": "",
    "wifi_tcpip_fallback": False,
    "app_wifi": True,            # use the PhoneCam app over Wi-Fi (discovery + app transport)
    "app_addrs": [],             # manual "ip[:port]" phones, probed by unicast
    "adb_wifi_standby": False,   # old wireless-debugging warm standby (adb connect / mdns every 10 s)
    "vcam_backend": "auto",  # Windows: auto (bundled Unity Capture "PhoneCam", else OBS) | unitycapture | obs
    "cameras": [],
    "cameras_phone": "",
    "rotation": 0,           # degrees clockwise applied on the desktop (0/90/180/270); output size never changes
}
RES_TO_SIZE = {"720p": "1280x720", "1080p": "1920x1080"}
OUTPUT_SIZE = {"720p": (1280, 720), "1080p": (1920, 1080)}
ALLOWED_FPS = (15, 24, 30)
ALLOWED_BITRATES = ("2M", "3M", "4M", "6M", "8M", "12M", "16M")
DECODERS = ("auto", "va", "sw")
ROTATIONS = (0, 90, 180, 270)
# index 0 = best.  (size, fps, bitrate)
LADDER = [
    ("1920x1080", 30, "8M"),
    ("1920x1080", 30, "6M"),
    ("1280x720", 30, "4M"),
    ("1280x720", 24, "3M"),
    ("1280x720", 15, "2M"),
]
WIFI_START_CAP = 2
# settings that only take effect after the daemon restarts
RESTART_FIELDS = {"output_res"}


def bitrate_bps(b):
    m = re.fullmatch(r"(\d+)([MK])", str(b))
    return int(m.group(1)) * (1_000_000 if m.group(2) == "M" else 1000) if m else 8_000_000


def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(osdeps.config_path().read_text()))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    cfg.pop("facing", None)
    return cfg


def save_config(cfg):
    p = osdeps.config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    out = dict(cfg)
    # The output device is never rewritten by the program (a one-off `start --device` once got persisted and
    # left the GUI pointing at a device that did not exist).  Keep what is on disk; edit the file to change it.
    try:
        on_disk = json.loads(p.read_text()).get("device")
    except (OSError, ValueError, AttributeError):
        on_disk = None
    out["device"] = on_disk or DEFAULTS["device"]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=2) + "\n")
    tmp.replace(p)


def validate(changes, cameras=()):
    """Check settings. Returns (clean_changes, error, field); error is None when fine."""
    new = {}

    def bad(msg, field):
        return None, msg, field

    if "camera" in changes:
        cam = str(changes["camera"])
        ids = {c["id"] for c in cameras}
        if (ids and cam not in ids) or not re.fullmatch(r"\d{1,3}", cam):
            return bad("unknown camera", "camera")
        new["camera"] = cam
    if "res" in changes:
        if changes["res"] not in RES_TO_SIZE:
            return bad("res must be 720p or 1080p", "res")
        new["res"] = changes["res"]
    if "output_res" in changes:
        if changes["output_res"] not in OUTPUT_SIZE:
            return bad("output_res must be 720p or 1080p", "output_res")
        new["output_res"] = changes["output_res"]
    if "fps" in changes:
        try:
            fps = int(changes["fps"])
        except (TypeError, ValueError):
            return bad("fps must be a number", "fps")
        if fps not in ALLOWED_FPS:
            return bad(f"fps must be one of {ALLOWED_FPS}", "fps")
        new["fps"] = fps
    if "bitrate" in changes:
        if changes["bitrate"] not in ALLOWED_BITRATES:
            return bad(f"bitrate must be one of {ALLOWED_BITRATES}", "bitrate")
        new["bitrate"] = changes["bitrate"]
    if "decoder" in changes:
        if changes["decoder"] not in DECODERS:
            return bad(f"decoder must be one of {DECODERS}", "decoder")
        new["decoder"] = changes["decoder"]
    if "rotation" in changes:
        r = changes["rotation"]
        if isinstance(r, bool) or not isinstance(r, (int, str)) or str(r).strip() not in {str(x) for x in ROTATIONS}:
            return bad(f"rotation must be one of {ROTATIONS}", "rotation")
        new["rotation"] = int(str(r).strip())
    for key in ("adaptive", "prefer_usb", "paused", "adb_wifi_standby", "app_wifi"):
        if key in changes:
            if not isinstance(changes[key], bool):
                return bad(f"{key} must be true or false", key)
            new[key] = changes[key]
    if "app_addrs" in changes:
        addrs = changes["app_addrs"]
        if (not isinstance(addrs, list) or len(addrs) > 8
                or not all(isinstance(a, str) and valid_app_addr(a) for a in addrs)):
            return bad("app_addrs must be a list of up to 8 'ip[:port]' or host names", "app_addrs")
        new["app_addrs"] = list(dict.fromkeys(a.strip() for a in addrs))
    return new, None, None


_IP_ADDR = re.compile(r"^[0-9.]{7,15}(:\d{1,5})?$")
_HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?$")


def valid_app_addr(a):
    a = a.strip()
    if _IP_ADDR.match(a):
        host, _, port = a.partition(":")
        parts = host.split(".")
        return (len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts)
                and (not port or 0 < int(port) < 65536))
    host, _, port = a.partition(":")
    return bool(_HOST.match(a)) and len(host) <= 253 and (not port or 0 < int(port) < 65536)


def pick_fps(want, cameras, camera_id):
    """`want` lowered to what the selected camera supports (30 -> 29 on a {15,24,29} camera)."""
    cam = next((c for c in cameras if c["id"] == camera_id), None)
    if not cam or not cam.get("fps"):
        return int(want)
    ok = [f for f in cam["fps"] if f <= want]
    return max(ok) if ok else min(cam["fps"])


def ceiling_level(cfg):
    """First ladder level whose height fits the manual resolution (fps/bitrate are min()'d later)."""
    h = int(RES_TO_SIZE[cfg["res"]].split("x")[1])
    for i, (size, _fps, _br) in enumerate(LADDER):
        if int(size.split("x")[1]) <= h:
            return i
    return len(LADDER) - 1


def effective_params(cfg, level, cap=0):
    """Final (size, fps, bitrate) for a session.  Manual settings and caps only ever lower quality."""
    cap = max(0, min(int(cap), len(LADDER) - 1))
    size, fps, br = RES_TO_SIZE[cfg["res"]], cfg["fps"], cfg["bitrate"]
    if cfg.get("adaptive", True):
        lsize, lfps, lbr = LADDER[max(ceiling_level(cfg), level, cap)]
        if int(lsize.split("x")[1]) < int(size.split("x")[1]):
            size = lsize
        fps = min(fps, lfps)
        if bitrate_bps(lbr) < bitrate_bps(br):
            br = lbr
    elif cap:
        lsize, lfps, lbr = LADDER[cap]
        if int(lsize.split("x")[1]) < int(size.split("x")[1]):
            size = lsize
        fps = min(fps, lfps)
        if bitrate_bps(lbr) < bitrate_bps(br):
            br = lbr
    fps = pick_fps(fps, cfg.get("cameras", []), cfg["camera"])
    return {"size": size, "fps": fps, "bitrate": br}

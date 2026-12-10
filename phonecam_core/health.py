"""Health status and the event log.  Pure."""
import time
from collections import deque


class EventLog:
    def __init__(self, clock=time.time, size=20):
        self.clock = clock
        self.items = deque(maxlen=size)

    def add(self, code, msg):
        self.items.append({"t": round(self.clock(), 1), "code": code, "msg": msg})

    def list(self):
        return list(self.items)


def compute(s):
    """s keys: has_transport, session ('none'|'starting'|'failing'|'up'), since_live_s (None if never),
    window (last closed metrics window or None), fps_target, cap_reason, extra_reasons (list).
    Returns (status, reasons)."""
    reasons = list(s.get("extra_reasons") or [])
    w = s.get("window")
    degraded = False
    if w and w.get("packets"):
        if (w["latency_ms_p95"] or 0) > 150:
            reasons.append("high_latency")
            degraded = True
        if w["stalls"] >= 3:
            reasons.append("wifi_stalls" if s.get("kind") in ("wifi", "app") else "stalls")
            degraded = True
        if w["drop_ratio"] > 0.25 or (w["decode_ms_p95"] or 0) > 60:
            reasons.append("decoder_drops")
            degraded = True
        tgt = s.get("fps_target") or 30
        if 0 < w["fps_src"] < 0.6 * tgt:
            reasons.append("low_light")
            degraded = True
    if s.get("cap_reason"):
        reasons.append(s["cap_reason"])
        degraded = True
    reasons = list(dict.fromkeys(reasons))
    if not s.get("has_transport") or s.get("session") == "none":
        return "down", reasons
    if s.get("session") in ("starting", "failing"):
        return "reconnecting", reasons
    since = s.get("since_live_s")
    if since is None or since > 1.0:
        if "frozen" not in reasons and s.get("frozen"):
            reasons.append("frozen")
        return "stalled", reasons
    return ("degraded" if degraded else "ok"), reasons

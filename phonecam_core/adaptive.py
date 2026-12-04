"""Adaptive quality controller and phone battery/thermal cap policy.  Pure; the clock is injected."""
from .config import LADDER

MAX_LEVEL = len(LADDER) - 1
RESTART_MIN_GAP_S = 20.0
WARMUP_WINDOWS = 2
CLEAN_WINDOWS_FOR_UP = 12
UP_HOLDOFF_START = 60.0
UP_HOLDOFF_MAX = 600.0
FLAP_S = 120.0


def window_is_bad(w):
    if not w or not w.get("packets"):
        return False
    return bool((w["latency_ms_p95"] or 0) > 150 or w["stalls"] >= 3 or w["drop_ratio"] > 0.25
                or (w["decode_ms_p95"] or 0) > 60)


def window_is_clean(w):
    if not w or not w.get("packets"):
        return False
    return (w["latency_ms_p95"] or 0) < 60 and w["stalls"] == 0 and w["drop_ratio"] < 0.05


class AdaptiveController:
    def __init__(self, level=0, ceiling=0, now=0.0):
        self.ceiling = ceiling
        self.level = max(level, ceiling)
        self.bad = 0
        self.clean = 0
        self.warmup = WARMUP_WINDOWS
        self.last_latency = 0.0
        self.last_change = now
        self.last_restart = -1e9
        self.last_up = None
        self.last_down = None
        self.up_holdoff = UP_HOLDOFF_START

    def reset(self, level=None, ceiling=None, now=0.0):
        """A fresh session starts (settings change, transport change): warm-up applies again."""
        if ceiling is not None:
            self.ceiling = ceiling
        if level is not None:
            self.level = max(level, self.ceiling)
        self.level = max(self.level, self.ceiling)
        self.bad = self.clean = 0
        self.warmup = WARMUP_WINDOWS

    def note_restart(self, now):
        """Any restart (automatic or not) restarts the warm-up and the 20 s clock."""
        self.last_restart = now
        self.bad = self.clean = 0
        self.warmup = WARMUP_WINDOWS

    def restart_allowed(self, now):
        return now - self.last_restart >= RESTART_MIN_GAP_S

    def on_window(self, w):
        if self.warmup > 0:
            self.warmup -= 1
            return
        if window_is_bad(w):
            self.bad += 1
            self.clean = 0
            self.last_latency = w["latency_ms_p95"] or 0
        elif window_is_clean(w):
            self.clean += 1
            self.bad = 0
        else:
            self.bad = self.clean = 0

    def decision(self, now, cap=0):
        """Returns (new_level | None, reason).  The caller performs the restart and calls note_restart."""
        if self.last_down is not None and now - self.last_down > 600:
            self.up_holdoff = UP_HOLDOFF_START
        eff = max(self.level, cap, self.ceiling)
        if self.bad >= 2 and eff < MAX_LEVEL:
            if not self.restart_allowed(now):
                return None, "rate_limited"
            step = 2 if self.last_latency > 400 else 1
            new = min(MAX_LEVEL, eff + step)
            if self.last_up is not None and now - self.last_up <= FLAP_S:
                self.up_holdoff = min(UP_HOLDOFF_MAX, self.up_holdoff * 2)
            self.level, self.last_down, self.last_change = new, now, now
            return new, "down"
        if (self.clean >= CLEAN_WINDOWS_FOR_UP and eff > max(self.ceiling, cap)
                and self.level > max(self.ceiling, cap)
                and now - self.last_change >= self.up_holdoff):
            if not self.restart_allowed(now):
                return None, "rate_limited"
            new = self.level - 1
            self.level, self.last_up, self.last_change = new, now, now
            return new, "up"
        return None, ""


# ---- phone battery / thermal caps ----

BADGES = {None: "", "warm": "Warm", "hot": "Hot - reduced quality", "overheating": "Overheating",
          "battery_low": "Battery low", "battery_critical": "Battery critical"}
RELEASE_CLEAR_S = 120.0
RELEASE_MARGIN_C = 3.0


def _requested(info, margin):
    """Strongest (cap, kind) the phone state asks for.  margin > 0 evaluates the (looser) release test."""
    temp = info.get("battery_temp_c")
    ts = info.get("thermal_status")
    pct = info.get("battery_pct")
    charging = bool(info.get("charging"))
    best = (0, None)

    def hit(cond, cap, kind):
        nonlocal best
        if cond and cap >= best[0]:
            best = (cap, kind)

    hit((ts is not None and ts >= 2) or (temp is not None and temp >= 42 - margin), 2, "warm")
    hit((ts is not None and ts >= 3) or (temp is not None and temp >= 45 - margin), 4, "hot")
    hit((ts is not None and ts >= 4) or (temp is not None and temp >= 48 - margin), 4, "overheating")
    pm = 3 if margin else 0
    hit(pct is not None and pct <= 20 + pm and not charging, 3, "battery_low")
    hit(pct is not None and pct <= 10 + pm and not charging, 4, "battery_critical")
    return best


class CapPolicy:
    """cap 0 = none.  Escalation is immediate; release needs 120 s clear and 3 C of margin."""

    def __init__(self):
        self.cap = 0
        self.kind = None
        self.clear_since = None
        self.notified = set()

    @property
    def reason(self):
        if self.kind in ("warm", "hot", "overheating"):
            return "thermal"
        if self.kind in ("battery_low", "battery_critical"):
            return "battery_low"
        return None

    @property
    def badge(self):
        return BADGES.get(self.kind, "")

    def update(self, info, now):
        """Returns (changed, escalated, notify_message_or_None)."""
        if not info:
            return False, False, None
        req_cap, req_kind = _requested(info, 0)
        notify = None
        if req_cap > self.cap or (req_cap == self.cap and req_kind != self.kind and req_cap > 0
                                  and _sev(req_kind) > _sev(self.kind)):
            prev = self.cap
            self.cap, self.kind, self.clear_since = req_cap, req_kind, None
            if req_kind in ("overheating", "battery_critical") and req_kind not in self.notified:
                self.notified.add(req_kind)
                notify = ("Phone overheating, consider pausing" if req_kind == "overheating"
                          else "Phone battery critical, consider charging")
            return True, req_cap > prev, notify
        if req_cap >= self.cap and self.cap == req_cap:
            self.clear_since = None
            return False, False, None
        # the raw request is lower than the current cap: test the release condition with margin
        rel_cap, rel_kind = _requested(info, RELEASE_MARGIN_C)
        if rel_cap < self.cap:
            if self.clear_since is None:
                self.clear_since = now
            if now - self.clear_since >= RELEASE_CLEAR_S:
                self.cap, self.kind, self.clear_since = rel_cap, rel_kind, None
                self.notified = {k for k in self.notified if k == rel_kind}
                return True, False, None
        else:
            self.clear_since = None
        return False, False, None


def _sev(kind):
    order = [None, "warm", "battery_low", "hot", "battery_critical", "overheating"]
    return order.index(kind) if kind in order else 0

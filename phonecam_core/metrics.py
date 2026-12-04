"""Stream metrics in 5-second windows.  Pure: every method takes `now` (monotonic seconds)."""
import statistics
import time
from collections import deque

WINDOW_S = 5.0
KEEP_WINDOWS = 12
BASELINE_S = 10.0
STALL_ARRIVAL_S = 0.250
STALL_PTS_MAX_S = 0.150


def percentile(values, p):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


class StreamMetrics:
    def __init__(self, clock=time.monotonic, window_s=WINDOW_S):
        self.clock = clock
        self.window_s = window_s
        self.windows = deque(maxlen=KEEP_WINDOWS)
        self.reset()

    def reset(self, now=None):
        now = self.clock() if now is None else now
        self.start = now
        self._delays = deque()          # (arrival, delay) for the 10 s baseline
        self._cur = self._new_bucket()
        self._prev_arrival = None
        self._prev_pts = None
        self._pending = []
        self.windows.clear()

    @staticmethod
    def _new_bucket():
        return {"delays": [], "pts_deltas": [], "stalls": 0, "packets": 0, "frames": 0, "decode": []}

    def on_packet(self, pts_s, now=None):
        now = self.clock() if now is None else now
        self.roll(now)
        delay = now - pts_s
        self._delays.append((now, delay))
        while self._delays and self._delays[0][0] < now - BASELINE_S:
            self._delays.popleft()
        baseline = min(d for _, d in self._delays)
        b = self._cur
        b["delays"].append(delay - baseline)
        b["packets"] += 1
        if self._prev_arrival is not None:
            gap = now - self._prev_arrival
            pgap = pts_s - self._prev_pts
            if pgap > 0:
                b["pts_deltas"].append(pgap)
            if gap > STALL_ARRIVAL_S and pgap < STALL_PTS_MAX_S:
                b["stalls"] += 1
        self._prev_arrival, self._prev_pts = now, pts_s

    def on_frame_out(self, now=None):
        now = self.clock() if now is None else now
        self.roll(now)
        self._cur["frames"] += 1

    def on_decode_ms(self, ms, now=None):
        self._cur["decode"].append(ms)

    def roll(self, now=None):
        """Close finished windows.  Returns the list of newly closed windows."""
        now = self.clock() if now is None else now
        closed = []
        while now >= self.start + self.window_s:
            closed.append(self._close(self.start))
            self.start += self.window_s
        self._pending.extend(closed)
        return closed

    def drain(self):
        """Windows closed since the last drain, including ones closed implicitly by on_packet()/on_frame_out()."""
        out, self._pending = self._pending, []
        return out

    def provisional(self, now=None, min_s=1.5):
        """Stats of the still-open window (for live display), or None before `min_s` seconds of data."""
        now = self.clock() if now is None else now
        el = now - self.start
        if el < min_s or not self._cur["packets"]:
            return None
        return self._stats(self._cur, self.start, el)

    def _close(self, start):
        b = self._cur
        self._cur = self._new_bucket()
        return self._stats(b, start, self.window_s, record=True)

    def _stats(self, b, start, w, record=False):
        med = statistics.median(b["pts_deltas"]) if b["pts_deltas"] else 0
        fps_src = (1.0 / med) if med > 0 else 0.0
        fps_out = b["frames"] / w
        drop = max(0.0, 1.0 - fps_out / fps_src) if fps_src > 0 and b["packets"] else 0.0
        lat = [d * 1000 for d in b["delays"]]
        win = {
            "start": start, "packets": b["packets"], "stalls": b["stalls"],
            "latency_ms_p50": percentile(lat, 50), "latency_ms_p95": percentile(lat, 95),
            "fps_src": fps_src, "fps_in": b["packets"] / w, "fps_out": fps_out,
            "drop_ratio": drop, "decode_ms_p95": percentile(b["decode"], 95),
        }
        if record:
            self.windows.append(win)
        return win

    @property
    def last_window(self):
        return self.windows[-1] if self.windows else None

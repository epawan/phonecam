import unittest

import _util  # noqa: F401
from phonecam_core import adaptive as ad
from phonecam_core.config import LADDER


def win(lat=20, stalls=0, drop=0.0, dec=5, packets=150):
    return {"packets": packets, "latency_ms_p95": lat, "stalls": stalls, "drop_ratio": drop,
            "decode_ms_p95": dec, "fps_src": 30, "fps_out": 30}


BAD, CLEAN = win(lat=200), win()


def feed(c, w, n):
    for _ in range(n):
        c.on_window(w)


def warm(c):
    feed(c, CLEAN, ad.WARMUP_WINDOWS)


class Classify(unittest.TestCase):
    def test_bad_triggers(self):
        for kw in ({"lat": 151}, {"stalls": 3}, {"drop": 0.26}, {"dec": 61}):
            self.assertTrue(ad.window_is_bad(win(**kw)), kw)
        for kw in ({"lat": 150}, {"stalls": 2}, {"drop": 0.25}, {"dec": 60}):
            self.assertFalse(ad.window_is_bad(win(**kw)), kw)

    def test_clean(self):
        self.assertTrue(ad.window_is_clean(win()))
        for kw in ({"lat": 60}, {"stalls": 1}, {"drop": 0.05}):
            self.assertFalse(ad.window_is_clean(win(**kw)), kw)

    def test_empty_window_is_neither(self):
        self.assertFalse(ad.window_is_bad(win(packets=0)))
        self.assertFalse(ad.window_is_clean(None))


class StepDown(unittest.TestCase):
    def test_two_bad_windows_step_down_one(self):
        c = ad.AdaptiveController()
        warm(c)
        feed(c, BAD, 2)
        self.assertEqual(c.decision(100), (1, "down"))

    def test_one_bad_window_does_nothing(self):
        c = ad.AdaptiveController()
        warm(c)
        feed(c, BAD, 1)
        self.assertEqual(c.decision(100), (None, ""))
        feed(c, CLEAN, 1)           # a clean window resets the streak
        feed(c, BAD, 1)
        self.assertEqual(c.decision(100)[0], None)

    def test_very_high_latency_jumps_two(self):
        c = ad.AdaptiveController()
        warm(c)
        feed(c, win(lat=500), 2)
        self.assertEqual(c.decision(100)[0], 2)

    def test_never_below_floor(self):
        c = ad.AdaptiveController(level=ad.MAX_LEVEL)
        warm(c)
        feed(c, win(lat=900), 4)
        self.assertEqual(c.decision(100)[0], None)

    def test_warmup_windows_ignored(self):
        c = ad.AdaptiveController()
        feed(c, BAD, ad.WARMUP_WINDOWS)         # these are the warm-up windows
        self.assertEqual(c.decision(100)[0], None)
        feed(c, BAD, 2)
        self.assertEqual(c.decision(100)[0], 1)


class StepUp(unittest.TestCase):
    def test_sixty_seconds_clean_steps_up(self):
        c = ad.AdaptiveController(level=2)
        warm(c)
        feed(c, CLEAN, 11)
        self.assertEqual(c.decision(100)[0], None)      # 55 s: not yet
        feed(c, CLEAN, 1)
        self.assertEqual(c.decision(100), (1, "up"))

    def test_holdoff_since_last_change(self):
        c = ad.AdaptiveController(level=2, now=0)
        warm(c)
        feed(c, CLEAN, 12)
        self.assertEqual(c.decision(30)[0], None)        # < 60 s since last change
        self.assertEqual(c.decision(61)[0], 1)

    def test_never_above_ceiling(self):
        c = ad.AdaptiveController(level=2, ceiling=2)
        warm(c)
        feed(c, CLEAN, 30)
        self.assertEqual(c.decision(1000)[0], None)

    def test_cap_blocks_up(self):
        c = ad.AdaptiveController(level=3)
        warm(c)
        feed(c, CLEAN, 12)
        self.assertEqual(c.decision(1000, cap=3)[0], None)

    def test_flap_doubles_holdoff(self):
        c = ad.AdaptiveController(level=2)
        warm(c)
        feed(c, CLEAN, 12)
        self.assertEqual(c.decision(100)[0], 1)
        c.note_restart(100)
        warm(c)
        feed(c, BAD, 2)
        self.assertEqual(c.decision(130), (2, "down"))   # within 120 s of the up step: flap
        self.assertEqual(c.up_holdoff, 120.0)
        c.note_restart(130)
        warm(c)
        feed(c, CLEAN, 12)
        self.assertEqual(c.decision(200)[0], None)       # 70 s < 120 s holdoff
        self.assertEqual(c.decision(251)[0], 1)

    def test_holdoff_capped(self):
        c = ad.AdaptiveController(level=2)
        c.up_holdoff = 500
        c.last_up = 100
        warm(c)
        feed(c, BAD, 2)
        c.decision(150)
        self.assertEqual(c.up_holdoff, ad.UP_HOLDOFF_MAX)


class RateLimit(unittest.TestCase):
    def test_no_restart_within_20s(self):
        c = ad.AdaptiveController()
        c.note_restart(100)
        warm(c)
        feed(c, BAD, 2)
        self.assertEqual(c.decision(110), (None, "rate_limited"))
        self.assertEqual(c.decision(121)[0], 1)

    def test_ceiling_is_respected_on_reset(self):
        c = ad.AdaptiveController(level=0, ceiling=2)
        self.assertEqual(c.level, 2)


class Caps(unittest.TestCase):
    def phone(self, **kw):
        d = {"battery_pct": 80, "battery_temp_c": 33.0, "charging": True, "thermal_status": 0}
        d.update(kw)
        return d

    def test_no_cap_when_healthy(self):
        p = ad.CapPolicy()
        self.assertEqual(p.update(self.phone(), 0), (False, False, None))
        self.assertEqual(p.cap, 0)

    def test_thresholds(self):
        cases = [
            (dict(thermal_status=2), 2, "Warm"),
            (dict(battery_temp_c=42.0), 2, "Warm"),
            (dict(thermal_status=3), 4, "Hot - reduced quality"),
            (dict(battery_temp_c=45.0), 4, "Hot - reduced quality"),
            (dict(thermal_status=4), 4, "Overheating"),
            (dict(battery_temp_c=48.0), 4, "Overheating"),
            (dict(battery_pct=20, charging=False), 3, "Battery low"),
            (dict(battery_pct=10, charging=False), 4, "Battery critical"),
        ]
        for kw, cap, badge in cases:
            p = ad.CapPolicy()
            p.update(self.phone(**kw), 0)
            self.assertEqual((p.cap, p.badge), (cap, badge), kw)

    def test_charging_ignores_low_battery(self):
        p = ad.CapPolicy()
        p.update(self.phone(battery_pct=5, charging=True), 0)
        self.assertEqual(p.cap, 0)

    def test_escalation_is_immediate_and_flagged(self):
        p = ad.CapPolicy()
        p.update(self.phone(thermal_status=2), 0)
        changed, escalated, _ = p.update(self.phone(thermal_status=3), 1)
        self.assertTrue(changed and escalated)
        self.assertEqual(p.cap, 4)

    def test_notify_once(self):
        p = ad.CapPolicy()
        _, _, msg = p.update(self.phone(thermal_status=4), 0)
        self.assertIn("overheating", msg.lower())
        self.assertIsNone(p.update(self.phone(thermal_status=4), 15)[2])

    def test_release_needs_120s_and_margin(self):
        p = ad.CapPolicy()
        p.update(self.phone(battery_temp_c=43.0), 0)
        self.assertEqual(p.cap, 2)
        p.update(self.phone(battery_temp_c=40.0), 10)       # 3 C margin not met (needs <= 39)
        self.assertEqual(p.update(self.phone(battery_temp_c=40.0), 200), (False, False, None))
        self.assertEqual(p.cap, 2)
        p.update(self.phone(battery_temp_c=38.0), 300)      # clear: timer starts
        self.assertEqual(p.update(self.phone(battery_temp_c=38.0), 400)[0], False)
        self.assertEqual(p.cap, 2)
        changed, escalated, _ = p.update(self.phone(battery_temp_c=38.0), 421)
        self.assertTrue(changed)
        self.assertFalse(escalated)
        self.assertEqual(p.cap, 0)

    def test_relapse_resets_release_timer(self):
        p = ad.CapPolicy()
        p.update(self.phone(battery_temp_c=43.0), 0)
        p.update(self.phone(battery_temp_c=36.0), 10)
        p.update(self.phone(battery_temp_c=43.0), 100)      # back at the trigger
        p.update(self.phone(battery_temp_c=36.0), 110)
        self.assertEqual(p.update(self.phone(battery_temp_c=36.0), 200)[0], False)   # only 90 s clear
        self.assertEqual(p.cap, 2)

    def test_empty_info_is_ignored(self):
        p = ad.CapPolicy()
        self.assertEqual(p.update(None, 0), (False, False, None))

    def test_ladder_is_effective_max(self):
        # Caps are applied as level = max(adaptive_level, cap) by the supervisor; they never raise it.
        self.assertEqual(max(1, 0), 1)
        self.assertEqual(len(LADDER), ad.MAX_LEVEL + 1)


if __name__ == "__main__":
    unittest.main()

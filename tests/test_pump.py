import unittest

import _util  # noqa: F401
from phonecam_core import pump as pm


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


class Out:
    def __init__(self):
        self.frames = []

    def push(self, f):
        self.frames.append(f)


def make():
    clk, out = Clock(), Out()
    p = pm.FramePump(out, lambda text: "CARD:" + text, clock=clk)
    return p, out, clk


class Pump(unittest.TestCase):
    def test_live_frames_pushed_immediately(self):
        p, out, clk = make()
        self.assertTrue(p.on_live("f1", 0))
        self.assertEqual(out.frames, ["f1"])
        self.assertEqual(p.frame_source, "live")

    def test_live_to_hold_after_250ms(self):
        p, out, clk = make()
        p.on_live("f1", 0)
        clk.t += 0.2
        self.assertEqual(p.tick(), "live")
        self.assertEqual(len(out.frames), 1)
        clk.t += 0.1
        self.assertEqual(p.tick(), "hold")
        self.assertEqual(out.frames[-1], "f1")           # last frame repeated
        n = len(out.frames)
        clk.t += 0.05
        p.tick()
        self.assertEqual(len(out.frames), n)             # hold repeats at 10 fps, not on every tick
        clk.t += 0.06
        p.tick()
        self.assertEqual(len(out.frames), n + 1)

    def test_card_after_3s(self):
        p, out, clk = make()
        p.set_hint(pm.UP, "Reconnecting…")
        p.on_live("f1", 0)
        clk.t += 3.1
        self.assertEqual(p.tick(), "card")
        self.assertEqual(out.frames[-1], "CARD:Reconnecting…")
        self.assertEqual(p.card, "Reconnecting…")

    def test_waiting_hint_goes_straight_to_card(self):
        p, out, clk = make()
        p.on_live("f1", 0)
        p.set_hint(pm.WAITING)
        clk.t += 0.3
        self.assertEqual(p.tick(), "card")
        self.assertEqual(out.frames[-1], "CARD:Waiting for phone…")

    def test_live_resumes_after_hold(self):
        p, out, clk = make()
        p.on_live("f1", 0)
        clk.t += 1
        p.tick()
        p.on_live("f2", 0)
        self.assertEqual((p.frame_source, out.frames[-1]), ("live", "f2"))

    def test_pause_shows_card_immediately_and_never_repeats_frame(self):
        p, out, clk = make()
        p.on_live("secret", 0)
        p.set_paused(True)
        self.assertEqual(out.frames[-1], "CARD:Paused")
        for _ in range(60):
            clk.t += 0.05
            p.tick()
        self.assertNotIn("secret", out.frames[1:])
        self.assertFalse(p.on_live("secret2", 0))        # frames are dropped while paused
        self.assertNotIn("secret2", out.frames)
        p.set_paused(False)
        clk.t += 1
        p.tick()
        self.assertNotIn("secret", out.frames[1:])       # still no stale frame after resume

    def test_generation_filter(self):
        p, out, clk = make()
        p.set_gen(2)
        self.assertFalse(p.on_live("old", 1))
        self.assertTrue(p.on_live("new", 2))
        self.assertEqual(out.frames, ["new"])

    def test_output_error_does_not_kill_pump(self):
        class Bad:
            def push(self, f):
                raise RuntimeError("boom")
        p = pm.FramePump(Bad(), lambda t: t, clock=Clock())
        p.on_live("x", 0)
        p.tick()

    def test_no_frames_at_all_shows_card(self):
        p, out, clk = make()
        clk.t += 1
        self.assertEqual(p.tick(), "card")
        self.assertEqual(p.card, "Starting…")


if __name__ == "__main__":
    unittest.main()

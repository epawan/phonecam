import unittest

import _util  # noqa: F401
from phonecam_core.metrics import StreamMetrics, percentile


def run(arrivals, seconds=5.0):
    """arrivals: iterable of (pts_s, arrival_s). Returns closed windows."""
    m = StreamMetrics(clock=lambda: 0.0)
    m.reset(0.0)
    closed = []
    for pts, now in arrivals:
        closed += m.roll(now)
        m.on_packet(pts, now)
    closed += m.roll(seconds + 0.01)
    return closed


def steady(fps=30, seconds=5, jitter=lambda i: 0.0, offset=0.0):
    n = int(fps * seconds)
    return [(i / fps, i / fps + offset + jitter(i)) for i in range(n)]


class Percentile(unittest.TestCase):
    def test_values(self):
        self.assertIsNone(percentile([], 95))
        self.assertEqual(percentile([5], 95), 5)
        self.assertAlmostEqual(percentile(list(range(101)), 95), 95)
        self.assertAlmostEqual(percentile([0, 10], 50), 5)


class Windows(unittest.TestCase):
    def test_steady_stream(self):
        w = run(steady())[0]
        self.assertEqual(w["packets"], 150)
        self.assertEqual(w["stalls"], 0)
        self.assertAlmostEqual(w["fps_src"], 30, places=0)
        self.assertAlmostEqual(w["fps_in"], 30, places=0)
        self.assertLess(w["latency_ms_p95"], 1)      # constant offset is the baseline, not delay

    def test_p95_excess_delay(self):
        # 20 of 150 packets arrive 100 ms late -> p95 = 100 ms.
        late = lambda i: 0.1 if 120 <= i < 140 else 0.0
        w = run(steady(jitter=late))[0]
        self.assertAlmostEqual(w["latency_ms_p95"], 100, delta=1)
        self.assertLess(w["latency_ms_p50"], 1)

    def test_network_burst_is_a_stall(self):
        # packet 50 and everything after arrives 300 ms late
        w = run(steady(jitter=lambda i: 0.3 if i >= 50 else 0.0))[0]
        self.assertEqual(w["stalls"], 1)

    def test_low_light_spacing_is_not_a_stall(self):
        # camera produces 3 fps: arrival gaps of 333 ms, but device PTS gaps are the same
        arr = [(i / 3.0, i / 3.0 + 0.2) for i in range(15)]
        w = run(arr)[0]
        self.assertEqual(w["stalls"], 0)
        self.assertAlmostEqual(w["fps_src"], 3, places=0)

    def test_stall_threshold_is_250ms(self):
        arr = []
        t = 0.0
        for i in range(100):
            t += 0.2 if i == 40 else 1 / 30.0       # 200 ms gap with 33 ms pts gap? pts must stay 1/30
            arr.append((i / 30.0, t))
        self.assertEqual(run(arr)[0]["stalls"], 0)   # 200 ms < 250 ms

    def test_drop_ratio_from_frames_out(self):
        m = StreamMetrics(clock=lambda: 0.0)
        m.reset(0.0)
        for pts, now in steady():
            m.on_packet(pts, now)
            if int(pts * 30) % 2 == 0:               # only half the frames reach the output
                m.on_frame_out(now)
        w = m.roll(5.01)[0]
        self.assertAlmostEqual(w["drop_ratio"], 0.5, delta=0.05)
        self.assertAlmostEqual(w["fps_out"], 15, delta=1)

    def test_decode_p95(self):
        m = StreamMetrics(clock=lambda: 0.0)
        m.reset(0.0)
        for pts, now in steady():
            m.on_packet(pts, now)
        for ms in list(range(1, 101)):
            m.on_decode_ms(ms)
        self.assertAlmostEqual(m.roll(5.01)[0]["decode_ms_p95"], 95, delta=1)

    def test_ring_keeps_12_windows(self):
        m = StreamMetrics(clock=lambda: 0.0)
        m.reset(0.0)
        m.roll(5 * 20 + 0.01)
        self.assertEqual(len(m.windows), 12)

    def test_reset_clears(self):
        m = StreamMetrics(clock=lambda: 0.0)
        m.reset(0.0)
        m.roll(11)
        m.reset(11)
        self.assertIsNone(m.last_window)


if __name__ == "__main__":
    unittest.main()

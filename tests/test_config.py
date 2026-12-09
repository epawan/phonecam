import unittest

import _util  # noqa: F401
from phonecam_core import config as c


def cfg(**kw):
    d = dict(c.DEFAULTS)
    d.update(kw)
    return d


class Validate(unittest.TestCase):
    CAMS = [{"id": "0"}, {"id": "1"}]

    def test_good(self):
        new, err, field = c.validate({"res": "720p", "fps": "24", "bitrate": "6M", "adaptive": False,
                                      "prefer_usb": True, "decoder": "sw", "camera": "1",
                                      "output_res": "1080p"}, self.CAMS)
        self.assertIsNone(err)
        self.assertEqual(new["fps"], 24)

    def test_errors_name_the_field(self):
        bad = [({"res": "4k"}, "res"), ({"fps": 60}, "fps"), ({"fps": "x"}, "fps"),
               ({"bitrate": "99M"}, "bitrate"), ({"adaptive": "yes"}, "adaptive"),
               ({"camera": "7"}, "camera"), ({"decoder": "gpu"}, "decoder"),
               ({"output_res": "480p"}, "output_res")]
        for body, field in bad:
            _, err, f = c.validate(body, self.CAMS)
            self.assertTrue(err, body)
            self.assertEqual(f, field)

    def test_ignores_unknown_keys(self):
        new, err, _ = c.validate({"nope": 1})
        self.assertEqual((new, err), ({}, None))


class Params(unittest.TestCase):
    def test_adaptive_follows_level(self):
        for lvl, (size, fps, br) in enumerate(c.LADDER):
            p = c.effective_params(cfg(), lvl)
            self.assertEqual((p["size"], p["fps"], p["bitrate"]), (size, fps, br))

    def test_manual_resolution_is_ceiling(self):
        self.assertEqual(c.effective_params(cfg(res="720p"), 0)["size"], "1280x720")

    def test_cap_only_lowers(self):
        p = c.effective_params(cfg(), 0, cap=3)
        self.assertEqual((p["size"], p["fps"], p["bitrate"]), c.LADDER[3])
        p = c.effective_params(cfg(), 4, cap=2)       # cap does not raise a worse level
        self.assertEqual(p["fps"], 15)

    def test_manual_mode_uses_settings_and_cap_lowers(self):
        m = cfg(adaptive=False, res="1080p", fps=30, bitrate="12M")
        self.assertEqual(c.effective_params(m, 4)["bitrate"], "12M")
        self.assertEqual(c.effective_params(m, 0, cap=4)["fps"], 15)

    def test_fps_clamped_to_camera(self):
        cams = [{"id": "1", "fps": [15, 24, 29]}]
        self.assertEqual(c.pick_fps(30, cams, "1"), 29)
        self.assertEqual(c.pick_fps(30, cams, "9"), 30)
        self.assertEqual(c.effective_params(cfg(camera="1", cameras=cams), 0)["fps"], 29)

    def test_bitrate_bps(self):
        self.assertEqual(c.bitrate_bps("8M"), 8_000_000)
        self.assertEqual(c.bitrate_bps("500K"), 500_000)


class Store(unittest.TestCase):
    def test_roundtrip_uses_temp_dir(self):
        from phonecam_core import osdeps
        self.assertIn("phonecam-test-", str(osdeps.config_dir()))
        c.save_config(cfg(fps=24))
        self.assertEqual(c.load_config()["fps"], 24)


if __name__ == "__main__":
    unittest.main()

import unittest

from _util import fixture
from phonecam_core import phoneinfo as pi


class Battery(unittest.TestCase):
    def test_charging_usb(self):
        b = pi.parse_battery(fixture("battery_aosp15.txt"))
        self.assertEqual(b["battery_pct"], 81)
        self.assertAlmostEqual(b["battery_temp_c"], 34.2)
        self.assertTrue(b["charging"])

    def test_discharging(self):
        b = pi.parse_battery(fixture("battery_discharging.txt"))
        self.assertEqual(b["battery_pct"], 17)
        self.assertFalse(b["charging"])

    def test_status_full_counts_as_charging(self):
        self.assertTrue(pi.parse_battery("status: 5\nlevel: 100\n")["charging"])

    def test_empty_and_garbage(self):
        for text in ("", None, fixture("garbage.txt")):
            b = pi.parse_battery(text)
            self.assertIsNone(b["battery_pct"])
            self.assertIsNone(b["battery_temp_c"])
            self.assertIsNone(b["charging"])


class Thermal(unittest.TestCase):
    def test_aosp15(self):
        t = pi.parse_thermal(fixture("thermal_aosp15.txt"))
        self.assertEqual(t["thermal_status"], 2)
        self.assertEqual(t["thermal_label"], "moderate")
        self.assertEqual(t["temp_c"], 41.2)      # max of CPU/skin; the 300 C bogus value is ignored

    def test_lineage_minimal(self):
        t = pi.parse_thermal(fixture("thermal_lineage.txt"))
        self.assertEqual(t["thermal_status"], 0)
        self.assertIsNone(t["temp_c"])

    def test_empty_and_garbage(self):
        for text in ("", None, fixture("garbage.txt")):
            t = pi.parse_thermal(text)
            self.assertIsNone(t["thermal_status"])
            self.assertIsNone(t["temp_c"])

    def test_out_of_range_status(self):
        self.assertIsNone(pi.parse_thermal("Thermal Status: 99")["thermal_status"])


class Poller(unittest.TestCase):
    def test_poll_once_merges_and_sets_interval(self):
        got = []

        def shell(cmd):
            return fixture("battery_discharging.txt") if "battery" in cmd else fixture("thermal_aosp15.txt")
        p = pi.PhoneInfoPoller(shell, got.append)
        info = p.poll_once()
        self.assertEqual(info["battery_pct"], 17)
        self.assertEqual(info["thermal_status"], 2)
        self.assertEqual(p.interval, 30.0)      # battery < 20 % -> slower polling
        self.assertEqual(len(got), 1)

    def test_no_battery_data_means_no_callback(self):
        got = []
        p = pi.PhoneInfoPoller(lambda c: "", got.append)
        self.assertIsNone(p.poll_once())
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()

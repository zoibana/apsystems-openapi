"""Offline regression tests for the QS2 and quota changes."""
import importlib.util
from datetime import datetime
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / "apsystems_openapi"


def load(name):
    spec = importlib.util.spec_from_file_location(name, PACKAGE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


p = load("polling")
c = load("const")


class PollingTests(unittest.TestCase):
    def test_amsterdam_quad_hourly_within_budget(self):
        interval = c.recommended_scan_interval(52.37, 1)
        self.assertEqual(interval, 3600)
        self.assertLessEqual(c.estimate_monthly_calls(interval, 52.37, 1), 850)

    def test_southern_hemisphere_budget(self):
        self.assertAlmostEqual(c.max_daylight_hours(-52.37), c.max_daylight_hours(52.37))

    def test_larger_system_increases_interval(self):
        self.assertGreater(c.recommended_scan_interval(52.37, 6), 3600)

    def test_qs2_has_four_inputs_and_ds3_two(self):
        self.assertEqual(list(p.dc_channels("QS2")), [1, 2, 3, 4])
        self.assertEqual(list(p.dc_channels("DS3")), [1, 2])

    def test_zero_initial_and_invalid_or_decreasing_lifetime(self):
        self.assertEqual(p.lifetime_value(None, "0"), 0)
        for missing in (None, "", "nan", "inf", "-1", "99"):
            self.assertEqual(p.lifetime_value(100, missing), 100)
        self.assertEqual(p.lifetime_value(100, "101.25"), 101.25)

    def test_documented_ac_power_and_old_schema(self):
        self.assertEqual(p.last_number(p.ac_power_series({"ac_p": [10, 20, None]})), 20)
        self.assertEqual(p.last_number(p.ac_power_series({"ac_p1": [5]})), 5)
        self.assertIsNone(p.last_number([None, "nan", "inf"]))

    def test_first_boot_daytime_final_and_night(self):
        evening = datetime(2026, 12, 20, 19)
        noon = evening.replace(hour=12)
        self.assertTrue(p.summary_due(evening, False, True, None, None))
        self.assertTrue(p.summary_due(noon, True, False, noon, None))
        self.assertTrue(p.summary_due(evening, False, True, noon, None))
        self.assertFalse(p.summary_due(evening, False, True, evening, evening.date()))
        self.assertFalse(p.summary_due(noon.replace(hour=2), False, False, evening, None))


if __name__ == "__main__":
    unittest.main()

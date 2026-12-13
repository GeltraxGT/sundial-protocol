import json
import unittest

from sundial import POLICIES, SCENARIOS, generate_trace, run_simulation
from sundial.solar import (
    equation_of_time_minutes,
    gnomon_noise_sigma_deg,
    hour_angle_deg,
    inferred_apparent_solar_time_hours,
    shadow_angle_deg,
    solar_altitude_deg,
    solar_declination_deg,
)

CONTRACT_KEYS = {
    "mean_abs_error_min",
    "p95_abs_error_min",
    "max_abs_error_min",
    "schedule_miss_rate",
    "availability",
    "readings",
    "corrections",
}


class SolarModelTest(unittest.TestCase):
    def test_declination_solstices_and_equinox(self):
        self.assertAlmostEqual(solar_declination_deg(172), 23.44, delta=0.5)
        self.assertAlmostEqual(solar_declination_deg(355), -23.44, delta=0.5)
        self.assertAlmostEqual(solar_declination_deg(80), 0.0, delta=1.5)

    def test_equation_of_time_peak_and_trough(self):
        # Early November peak ~ +16 min, mid-February trough ~ -14 min.
        self.assertGreater(equation_of_time_minutes(307), 14.0)
        self.assertLess(equation_of_time_minutes(42), -12.0)

    def test_shadow_round_trip(self):
        for hour in (8.0, 12.0, 16.5):
            shadow = shadow_angle_deg(hour_angle_deg(hour))
            self.assertAlmostEqual(inferred_apparent_solar_time_hours(shadow), hour)

    def test_altitude_noon_summer_beats_winter_high_latitude(self):
        summer = solar_altitude_deg(40.0, solar_declination_deg(172), 0.0)
        winter = solar_altitude_deg(62.0, solar_declination_deg(355), 0.0)
        self.assertGreater(summer, 60.0)
        self.assertLess(winter, 6.0)
        self.assertLess(solar_altitude_deg(40.0, 0.0, 180.0), 0.0)  # midnight

    def test_gnomon_noise_grows_near_horizon(self):
        self.assertGreater(gnomon_noise_sigma_deg(3.0), gnomon_noise_sigma_deg(40.0))


class ApiShapeTest(unittest.TestCase):
    def test_all_policies_and_scenarios_run(self):
        self.assertEqual(set(POLICIES), {"sundial", "sundial_raw", "ntp", "clock"})
        self.assertEqual(
            set(SCENARIOS),
            {"clear", "cloudy", "overcast_week", "clock_drift", "ntp_outage",
             "high_latitude_winter", "equation_of_time_peak"},
        )
        for scenario in SCENARIOS:
            for policy in POLICIES:
                result = run_simulation(policy, scenario, seed=7)
                self.assertTrue(CONTRACT_KEYS <= set(result), (policy, scenario))
                json.dumps(result)  # JSON-serialisable

    def test_unknown_policy_and_scenario_raise(self):
        with self.assertRaises(ValueError):
            run_simulation("atomic", "clear")
        with self.assertRaises(ValueError):
            run_simulation("sundial", "monsoon")

    def test_bounds_and_conservation(self):
        for scenario in SCENARIOS:
            for policy in POLICIES:
                r = run_simulation(policy, scenario, seed=3)
                self.assertGreaterEqual(r["mean_abs_error_min"], 0.0)
                self.assertLessEqual(r["mean_abs_error_min"], r["max_abs_error_min"])
                self.assertLessEqual(r["p95_abs_error_min"], r["max_abs_error_min"])
                self.assertTrue(0.0 <= r["availability"] <= 1.0)
                self.assertTrue(0.0 <= r["schedule_miss_rate"] <= 1.0)
                self.assertLessEqual(r["readings"], r["ticks"])
                self.assertLessEqual(r["corrections"], r["readings"])
                self.assertEqual(r["jobs"], 27)
                self.assertLessEqual(r["missed_jobs"], r["jobs"])
                self.assertAlmostEqual(
                    r["schedule_miss_rate"], r["missed_jobs"] / r["jobs"], places=3
                )


class DeterminismTest(unittest.TestCase):
    def test_same_seed_same_result(self):
        self.assertEqual(
            run_simulation("sundial", "cloudy", seed=42),
            run_simulation("sundial", "cloudy", seed=42),
        )

    def test_different_seed_different_trace(self):
        self.assertNotEqual(
            run_simulation("sundial", "cloudy", seed=1)["trace_hash"],
            run_simulation("sundial", "cloudy", seed=2)["trace_hash"],
        )

    def test_identical_trace_across_policies(self):
        for scenario in SCENARIOS:
            hashes = {run_simulation(p, scenario, seed=42)["trace_hash"] for p in POLICIES}
            self.assertEqual(len(hashes), 1, scenario)
            offsets = {run_simulation(p, scenario, seed=42)["initial_offset_min"] for p in POLICIES}
            self.assertEqual(len(offsets), 1, scenario)

    def test_trace_cloud_bounded(self):
        trace = generate_trace("overcast_week", seed=42)
        self.assertTrue(all(0.0 <= c <= 1.0 for c in trace.cloud_cover))
        self.assertGreater(sum(trace.cloud_cover) / len(trace.cloud_cover), 0.8)


class BehaviourTest(unittest.TestCase):
    def test_eot_correction_beats_raw_at_peak(self):
        corrected = run_simulation("sundial", "equation_of_time_peak", seed=42)
        raw = run_simulation("sundial_raw", "equation_of_time_peak", seed=42)
        self.assertGreater(raw["mean_abs_error_min"], 12.0)
        self.assertLess(corrected["mean_abs_error_min"], 2.0)
        self.assertGreater(raw["mean_abs_error_min"] - corrected["mean_abs_error_min"], 10.0)
        self.assertEqual(raw["schedule_miss_rate"], 1.0)
        self.assertEqual(corrected["schedule_miss_rate"], 0.0)
        self.assertEqual(corrected["readings"], raw["readings"])  # same trace, ablation only

    def test_cloud_hurts_availability_and_accuracy(self):
        clear = run_simulation("sundial", "clear", seed=42)
        cloudy = run_simulation("sundial", "cloudy", seed=42)
        overcast = run_simulation("sundial", "overcast_week", seed=42)
        self.assertGreater(clear["availability"], cloudy["availability"])
        self.assertGreater(cloudy["availability"], overcast["availability"])
        self.assertLess(overcast["availability"], 0.1)
        self.assertLess(overcast["readings"], cloudy["readings"])
        self.assertGreater(overcast["mean_abs_error_min"], clear["mean_abs_error_min"])
        self.assertGreater(overcast["schedule_miss_rate"], clear["schedule_miss_rate"])

    def test_ntp_wins_in_clear_conditions(self):
        # Honest loss: with a working network, NTP is far more accurate.
        ntp = run_simulation("ntp", "clear", seed=42)
        sundial = run_simulation("sundial", "clear", seed=42)
        self.assertLess(ntp["mean_abs_error_min"], sundial["mean_abs_error_min"])
        self.assertLess(ntp["mean_abs_error_min"], 0.2)
        self.assertEqual(ntp["availability"], 1.0)

    def test_ntp_outage_hurts_ntp_and_sundial_wins(self):
        outage = run_simulation("ntp", "ntp_outage", seed=42)
        healthy = run_simulation("ntp", "clear", seed=42)
        sundial = run_simulation("sundial", "ntp_outage", seed=42)
        self.assertLess(outage["availability"], healthy["availability"])
        self.assertLess(outage["corrections"], healthy["corrections"])
        self.assertGreater(outage["mean_abs_error_min"], healthy["mean_abs_error_min"] + 3.0)
        self.assertLess(sundial["mean_abs_error_min"], outage["mean_abs_error_min"])
        self.assertGreater(outage["schedule_miss_rate"], sundial["schedule_miss_rate"])

    def test_clock_drift_grows_and_sundial_corrects_it(self):
        drift = run_simulation("clock", "clock_drift", seed=42)
        clear_clock = run_simulation("clock", "clear", seed=42)
        sundial = run_simulation("sundial", "clock_drift", seed=42)
        self.assertGreater(drift["max_abs_error_min"], clear_clock["max_abs_error_min"] + 10.0)
        self.assertGreater(abs(drift["final_error_min"]), 20.0)  # a week at 3000 ppm
        self.assertLess(sundial["mean_abs_error_min"], drift["mean_abs_error_min"] / 5.0)
        self.assertEqual(drift["readings"], 0)
        self.assertEqual(drift["corrections"], 0)
        self.assertEqual(drift["availability"], 1.0)  # always shows something

    def test_high_latitude_winter_availability_collapses(self):
        winter = run_simulation("sundial", "high_latitude_winter", seed=42)
        clear = run_simulation("sundial", "clear", seed=42)
        self.assertLess(winter["availability"], 0.2)
        self.assertLess(winter["daylight_fraction"], clear["daylight_fraction"] / 2.0)
        self.assertLess(winter["readings"], clear["readings"] / 3.0)

    def test_sundial_availability_never_beats_daylight(self):
        for scenario in SCENARIOS:
            r = run_simulation("sundial", scenario, seed=42)
            self.assertLessEqual(r["availability"], r["daylight_fraction"] + 1e-9, scenario)


if __name__ == "__main__":
    unittest.main()

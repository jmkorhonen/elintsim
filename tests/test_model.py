import copy
import json
import unittest
from pathlib import Path

from elintsim.model import (
    activity_overlap_probability,
    evaluate_sensor_network,
    evaluate_scenario,
    free_space_path_loss_db,
    maximum_range_km,
    knife_edge_loss_db,
    terrain_profile_diffraction,
    thermal_noise_dbm,
)
from elintsim.coverage import (
    destination_point,
    generate_terrain_coverage,
    haversine_distance_km,
)
from elintsim.geolocation import (
    confidence_ellipse,
    geographic_to_local_m,
    geolocation_covariance,
    local_to_geographic,
)


ROOT = Path(__file__).resolve().parents[1]


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT / "examples" / "scenarios.json").open(encoding="utf-8") as handle:
            cls.scenarios = {item["id"]: item for item in json.load(handle)["scenarios"]}
        with (ROOT / "data" / "sensor_profiles.json").open(encoding="utf-8") as handle:
            cls.sensors = {item["id"]: item for item in json.load(handle)["profiles"]}

    def test_fspl_known_value(self):
        self.assertAlmostEqual(free_space_path_loss_db(1.0, 1000.0), 92.45, places=2)

    def test_thermal_noise(self):
        self.assertAlmostEqual(thermal_noise_dbm(1_000_000, 0.0), -113.98, places=2)

    def test_periodic_overlap_accounts_for_dwell(self):
        activity = {"model": "periodic", "burst_s": 0.1, "interval_s": 10.0}
        self.assertAlmostEqual(activity_overlap_probability(activity, 0.9), 0.1)

    def test_probability_falls_with_distance(self):
        scenario = self.scenarios["pmr446_rural_ptt"]
        near = evaluate_scenario(scenario, 1.0).probability_detection
        far = evaluate_scenario(scenario, 100.0).probability_detection
        self.assertGreater(near, far)

    def test_narrow_sensor_captures_fraction_of_wide_signal(self):
        scenario = copy.deepcopy(self.scenarios["dji_aircraft_video_ce"])
        full = evaluate_scenario(scenario)
        scenario["sensor"]["analysis_bandwidth_hz"] /= 10
        narrow = evaluate_scenario(scenario)
        self.assertAlmostEqual(full.snr_db, narrow.snr_db, places=8)

    def test_impossible_target_due_to_activity(self):
        scenario = copy.deepcopy(self.scenarios["pmr446_rural_ptt"])
        scenario["observation"]["independent_looks"] = 1
        self.assertIsNone(maximum_range_km(scenario, 0.99))

    def test_independent_sensor_network_combines_detection_probability(self):
        single = copy.deepcopy(self.scenarios["pmr446_rural_ptt"])
        single["observation"]["independent_looks"] = 1
        one_sensor = evaluate_scenario(single).probability_detection
        single["observation"]["sensor_count"] = 3
        three_sensors = evaluate_scenario(single).probability_detection
        self.assertAlmostEqual(three_sensors, 1.0 - (1.0 - one_sensor) ** 3)
        self.assertGreater(three_sensors, one_sensor)

    def test_positioned_sensor_network_uses_each_distance(self):
        scenario = copy.deepcopy(self.scenarios["pmr446_rural_ptt"])
        scenario["observation"]["sensor_count"] = 99
        network = evaluate_sensor_network(scenario, [1.0, 20.0, 100.0])
        probabilities = [result.probability_detection for result in network.sensor_results]
        expected = 1.0
        for probability in probabilities:
            expected *= 1.0 - probability
        self.assertAlmostEqual(network.probability_detection, 1.0 - expected)
        self.assertEqual(network.nearest_sensor_distance_km, 1.0)
        self.assertEqual(network.strongest_sensor_index, 0)
        self.assertGreater(probabilities[0], probabilities[2])

    def test_military_catalogue_separates_published_and_assumed_radar_values(self):
        with (ROOT / "data" / "emitter_profiles.json").open(encoding="utf-8") as handle:
            emitters = {item["id"]: item for item in json.load(handle)["profiles"]}
        self.assertEqual(emitters["ru_r168_5ute2"]["published_envelope"]["output_power_w"][-1], 8.0)
        radar = emitters["ru_p18_2_prima_radar"]
        self.assertEqual(radar["published_envelope"]["frequency_band"], "meter wave")
        self.assertIn("active_eirp_dbm", radar["modelled_defaults"])
        self.assertIn("low_for_rf_link_budget", radar["confidence"])

    def test_sensor_catalogue_separates_published_and_assumed_values(self):
        modern = self.sensors["crfs_rfeye_array150"]
        historical = self.sensors["soviet_r381t1_taran"]
        self.assertEqual(modern["published_specs"]["maximum_realtime_bandwidth_hz"], 100_000_000)
        self.assertIn("antenna_gain_dbi", modern["model_defaults"])
        self.assertIn("low_for_link_budget", historical["confidence"])
        for profile in self.sensors.values():
            self.assertTrue(profile["sources"])
            self.assertTrue(all(low < high for low, high in profile["frequency_ranges_mhz"]))

    def test_symmetric_aoa_network_has_nearly_circular_error_ellipse(self):
        covariance = geolocation_covariance(
            [(1000.0, 0.0), (-1000.0, 0.0), (0.0, 1000.0), (0.0, -1000.0)],
            method="aoa",
            bearing_sigma_deg=1.0,
        )
        self.assertIsNotNone(covariance)
        ellipse = confidence_ellipse(covariance, 0.9)
        self.assertAlmostEqual(ellipse.semi_major_m, ellipse.semi_minor_m, places=6)
        self.assertAlmostEqual(ellipse.semi_major_m, 26.48, places=1)

    def test_tdoa_geometry_detects_degenerate_and_valid_networks(self):
        degenerate = geolocation_covariance(
            [(-1000.0, 0.0), (1000.0, 0.0), (2000.0, 0.0)], method="tdoa"
        )
        valid = geolocation_covariance(
            [(1000.0, 0.0), (-500.0, 866.0), (-500.0, -866.0)],
            method="tdoa",
            timing_sigma_ns=100.0,
        )
        self.assertIsNone(degenerate)
        self.assertIsNotNone(valid)
        self.assertLess(confidence_ellipse(valid, 0.9).semi_major_m, 100.0)

    def test_local_geographic_round_trip(self):
        latitude, longitude = local_to_geographic(2500.0, -1250.0, 60.0, 25.0)
        east, north = geographic_to_local_m(latitude, longitude, 60.0, 25.0)
        self.assertAlmostEqual(east, 2500.0, places=3)
        self.assertAlmostEqual(north, -1250.0, places=3)

    def test_range_solution_hits_target(self):
        scenario = self.scenarios["dji_aircraft_video_ce"]
        solved = maximum_range_km(scenario, 0.5)
        self.assertIsNotNone(solved)
        result = evaluate_scenario(scenario, solved)
        self.assertAlmostEqual(result.probability_detection, 0.5, places=6)

    def test_knife_edge_reference_shape(self):
        self.assertEqual(knife_edge_loss_db(-1.0), 0.0)
        self.assertAlmostEqual(knife_edge_loss_db(0.0), 6.03, places=2)
        self.assertGreater(knife_edge_loss_db(2.0), knife_edge_loss_db(1.0))

    def test_clear_and_obstructed_terrain_profiles(self):
        clear = [
            {"distance_km": 0.0, "elevation_m": 0.0},
            {"distance_km": 5.0, "elevation_m": 0.0},
            {"distance_km": 10.0, "elevation_m": 0.0},
        ]
        ridge = copy.deepcopy(clear)
        ridge[1]["elevation_m"] = 100.0
        clear_result = terrain_profile_diffraction(clear, 1000.0, 30.0, 30.0)
        ridge_result = terrain_profile_diffraction(ridge, 1000.0, 30.0, 30.0)
        self.assertEqual(clear_result["loss_db"], 0.0)
        self.assertGreater(ridge_result["loss_db"], 20.0)

    def test_scenario_applies_terrain_loss(self):
        scenario = copy.deepcopy(self.scenarios["pmr446_rural_ptt"])
        scenario["distance_km"] = 10.0
        scenario["propagation"]["terrain_profile"] = [
            {"distance_km": 0.0, "elevation_m": 20.0},
            {"distance_km": 5.0, "elevation_m": 120.0},
            {"distance_km": 10.0, "elevation_m": 20.0},
        ]
        result = evaluate_scenario(scenario)
        self.assertGreater(result.terrain_diffraction_loss_db, 20.0)
        self.assertEqual(result.dominant_obstacle_distance_km, 5.0)

    def test_destination_point_preserves_requested_distance(self):
        latitude, longitude = destination_point(60.0, 25.0, 90.0, 25.0)
        self.assertAlmostEqual(haversine_distance_km(60.0, 25.0, latitude, longitude), 25.0, places=6)

    def test_terrain_coverage_is_asymmetric_behind_ridge(self):
        origin_latitude, origin_longitude = 60.0, 25.0

        class RidgeSource:
            def sample_points(self, coordinates):
                values = []
                for latitude, longitude in coordinates:
                    distance = haversine_distance_km(
                        origin_latitude, origin_longitude, latitude, longitude
                    )
                    eastward = longitude > origin_longitude
                    values.append(220.0 if eastward and 4.0 <= distance <= 6.0 else 20.0)
                return values

        scenario = copy.deepcopy(self.scenarios["pmr446_ridge_profile"])
        scenario["propagation"].pop("terrain_profile")
        scenario["emitter"]["active_eirp_dbm"] = 5.0
        scenario["propagation"]["extra_loss_db"] = 10.0
        scenario["uncertainty_sigma_db"] = 3.0
        coverage = generate_terrain_coverage(
            scenario,
            RidgeSource(),
            origin_latitude,
            origin_longitude,
            thresholds=[0.5],
            maximum_range_km=20.0,
            azimuth_step_deg=90.0,
            radial_step_km=1.0,
            dem_label="synthetic ridge",
        )
        radial = {
            item["bearing_deg"]: item["range_km"]
            for item in coverage["features"][0]["properties"]["radial_ranges_km"]
        }
        self.assertIsNotNone(radial[90.0])
        self.assertIsNotNone(radial[270.0])
        self.assertLess(radial[90.0], radial[270.0])


if __name__ == "__main__":
    unittest.main()

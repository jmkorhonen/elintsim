"""Transparent first-order RF intercept calculations for ELINTsim.

The model deliberately exposes every important assumption. It is not an
equipment-performance claim and does not replace a terrain-aware propagation
model or a waveform-specific detector model.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, asdict
from math import erf, exp, log10, pi, sqrt
from typing import Any


K_BOLTZMANN_DBM_HZ = -173.98
LIGHT_SPEED_M_S = 299_792_458.0


def free_space_path_loss_db(distance_km: float, frequency_mhz: float) -> float:
    """Return free-space path loss in dB."""
    if distance_km <= 0 or frequency_mhz <= 0:
        raise ValueError("distance_km and frequency_mhz must be positive")
    distance_m = distance_km * 1000.0
    wavelength_m = LIGHT_SPEED_M_S / (frequency_mhz * 1e6)
    return 20.0 * log10(4.0 * pi * distance_m / wavelength_m)


def radio_horizon_km(
    emitter_height_m: float, sensor_height_m: float, k_factor: float = 4.0 / 3.0
) -> float:
    """Approximate smooth-Earth radio horizon for two antenna heights."""
    if emitter_height_m < 0 or sensor_height_m < 0 or k_factor <= 0:
        raise ValueError("heights must be non-negative and k_factor positive")
    earth_radius_m = 6_371_000.0 * k_factor
    return (
        sqrt(2.0 * earth_radius_m * emitter_height_m)
        + sqrt(2.0 * earth_radius_m * sensor_height_m)
    ) / 1000.0


def thermal_noise_dbm(bandwidth_hz: float, noise_figure_db: float) -> float:
    if bandwidth_hz <= 0:
        raise ValueError("bandwidth_hz must be positive")
    return K_BOLTZMANN_DBM_HZ + 10.0 * log10(bandwidth_hz) + noise_figure_db


def activity_overlap_probability(activity: dict[str, Any], dwell_s: float) -> float:
    """Probability that at least part of an emission overlaps a sensor dwell.

    Models:
      always: continuously transmitting
      occupancy: Bernoulli occupancy at a randomly selected dwell
      periodic: one burst per interval with unknown phase
      poisson: Poisson burst starts, each with a fixed duration
    """
    if dwell_s <= 0:
        raise ValueError("dwell_s must be positive")
    model = activity.get("model", "always")
    if model == "always":
        return 1.0
    if model == "occupancy":
        return _clamp_probability(float(activity["duty_fraction"]))
    if model == "periodic":
        burst_s = float(activity["burst_s"])
        interval_s = float(activity["interval_s"])
        if burst_s < 0 or interval_s <= 0 or burst_s > interval_s:
            raise ValueError("periodic activity requires 0 <= burst_s <= interval_s")
        return min(1.0, (burst_s + dwell_s) / interval_s)
    if model == "poisson":
        burst_s = float(activity["mean_burst_s"])
        rate_per_s = float(activity["burst_rate_per_s"])
        if burst_s < 0 or rate_per_s < 0:
            raise ValueError("poisson activity parameters must be non-negative")
        return 1.0 - exp(-rate_per_s * (dwell_s + burst_s))
    raise ValueError(f"unsupported activity model: {model}")


def _clamp_probability(value: float) -> float:
    if not 0.0 <= value <= 1.0:
        raise ValueError("probability must be between zero and one")
    return value


def _normal_cdf(value: float) -> float:
    return 0.5 * (1.0 + erf(value / sqrt(2.0)))


@dataclass(frozen=True)
class DetectionResult:
    profile_id: str
    distance_km: float
    frequency_mhz: float
    fspl_db: float
    path_loss_db: float
    terrain_diffraction_loss_db: float
    dominant_obstacle_distance_km: float | None
    dominant_obstacle_clearance_m: float | None
    received_total_power_dbm: float
    captured_signal_power_dbm: float
    noise_power_dbm: float
    snr_db: float
    required_snr_db: float
    snr_margin_db: float
    probability_active_overlap: float
    probability_detection_if_active: float
    probability_detection: float
    radio_horizon_km: float | None
    beyond_smooth_earth_horizon: bool | None


@dataclass(frozen=True)
class SensorNetworkDetectionResult:
    """Detection results for non-coincident independent sensor nodes."""

    sensor_results: tuple[DetectionResult, ...]
    probability_detection: float
    nearest_sensor_distance_km: float
    strongest_sensor_index: int


def knife_edge_loss_db(v_parameter: float) -> float:
    """Approximate isolated knife-edge diffraction loss from ITU-R P.526.

    The approximation is zero below v=-0.78 and follows the standard J(v)
    expression above that value.
    """
    if v_parameter <= -0.78:
        return 0.0
    return 6.9 + 20.0 * log10(
        sqrt((v_parameter - 0.1) ** 2 + 1.0) + v_parameter - 0.1
    )


def terrain_profile_diffraction(
    terrain_profile: list[dict[str, float]],
    frequency_mhz: float,
    emitter_height_m: float,
    sensor_height_m: float,
    k_factor: float = 4.0 / 3.0,
) -> dict[str, float | None]:
    """Estimate loss from the dominant terrain obstruction.

    Profile elevations are ground height above a common datum. Antenna heights
    are above local ground. Earth curvature is applied using an effective-Earth
    radius. This is a single dominant knife-edge approximation, suitable for
    exploration but not a replacement for the full P.526 multi-obstacle method.
    """
    if len(terrain_profile) < 2:
        raise ValueError("terrain_profile requires at least two points")
    points = sorted(terrain_profile, key=lambda item: float(item["distance_km"]))
    distances_m = [float(item["distance_km"]) * 1000.0 for item in points]
    elevations_m = [float(item["elevation_m"]) for item in points]
    total_m = distances_m[-1]
    if distances_m[0] != 0.0 or total_m <= 0:
        raise ValueError("terrain_profile must start at 0 km and end at a positive distance")
    if any(right <= left for left, right in zip(distances_m, distances_m[1:])):
        raise ValueError("terrain_profile distances must be strictly increasing")
    if frequency_mhz <= 0 or emitter_height_m < 0 or sensor_height_m < 0 or k_factor <= 0:
        raise ValueError("frequency and k-factor must be positive; heights non-negative")

    start_height = elevations_m[0] + emitter_height_m
    end_height = elevations_m[-1] + sensor_height_m
    wavelength_m = LIGHT_SPEED_M_S / (frequency_mhz * 1e6)
    effective_radius_m = 6_371_000.0 * k_factor
    best_v = float("-inf")
    best_distance_km: float | None = None
    best_clearance_m: float | None = None

    for distance_m, terrain_m in zip(distances_m[1:-1], elevations_m[1:-1]):
        d1 = distance_m
        d2 = total_m - distance_m
        line_height_m = start_height + (end_height - start_height) * d1 / total_m
        curvature_bulge_m = d1 * d2 / (2.0 * effective_radius_m)
        clearance_m = terrain_m + curvature_bulge_m - line_height_m
        v_parameter = clearance_m * sqrt(2.0 * total_m / (wavelength_m * d1 * d2))
        if v_parameter > best_v:
            best_v = v_parameter
            best_distance_km = distance_m / 1000.0
            best_clearance_m = clearance_m

    if best_distance_km is None:
        return {
            "loss_db": 0.0,
            "v_parameter": None,
            "obstacle_distance_km": None,
            "obstacle_clearance_m": None,
        }
    return {
        "loss_db": knife_edge_loss_db(best_v),
        "v_parameter": best_v,
        "obstacle_distance_km": best_distance_km,
        "obstacle_clearance_m": best_clearance_m,
    }


def evaluate_scenario(scenario: dict[str, Any], distance_km: float | None = None) -> DetectionResult:
    """Evaluate a single sensor dwell against one emitter scenario."""
    emitter = scenario["emitter"]
    sensor = scenario["sensor"]
    propagation = scenario.get("propagation", {})
    observation = scenario.get("observation", {})

    actual_distance_km = float(distance_km if distance_km is not None else scenario["distance_km"])
    frequency_mhz = float(emitter["frequency_mhz"])
    emitted_eirp_dbm = float(emitter["active_eirp_dbm"])
    pattern_loss_db = float(emitter.get("directional_pattern_loss_db", 0.0))
    polarization_loss_db = float(propagation.get("polarization_loss_db", 0.0))
    extra_loss_db = float(propagation.get("extra_loss_db", 0.0))
    sensor_gain_dbi = float(sensor.get("antenna_gain_dbi", 0.0))
    cable_loss_db = float(sensor.get("cable_loss_db", 0.0))
    implementation_loss_db = float(sensor.get("implementation_loss_db", 0.0))

    fspl_db = free_space_path_loss_db(actual_distance_km, frequency_mhz)
    terrain_loss_db = 0.0
    obstacle_distance_km: float | None = None
    obstacle_clearance_m: float | None = None
    terrain_profile = propagation.get("terrain_profile")
    if terrain_profile:
        profile_end_km = float(terrain_profile[-1]["distance_km"])
        if abs(profile_end_km - actual_distance_km) > max(1e-6, actual_distance_km * 1e-6):
            raise ValueError("terrain profile endpoint must equal evaluated distance")
        terrain = terrain_profile_diffraction(
            terrain_profile,
            frequency_mhz,
            float(emitter.get("height_m", 0.0)),
            float(sensor.get("height_m", 0.0)),
            float(propagation.get("earth_k_factor", 4.0 / 3.0)),
        )
        terrain_loss_db = float(terrain["loss_db"])
        obstacle_distance_km = terrain["obstacle_distance_km"]
        obstacle_clearance_m = terrain["obstacle_clearance_m"]
    path_loss_db = fspl_db + polarization_loss_db + extra_loss_db + terrain_loss_db
    received_total_dbm = (
        emitted_eirp_dbm
        - pattern_loss_db
        + sensor_gain_dbi
        - cable_loss_db
        - path_loss_db
    )

    signal_bw_hz = float(emitter["occupied_bandwidth_hz"])
    analysis_bw_hz = float(sensor["analysis_bandwidth_hz"])
    captured_fraction = min(1.0, analysis_bw_hz / signal_bw_hz)
    captured_signal_dbm = received_total_dbm + 10.0 * log10(captured_fraction)
    noise_dbm = thermal_noise_dbm(analysis_bw_hz, float(sensor["noise_figure_db"]))
    snr_db = captured_signal_dbm - noise_dbm - implementation_loss_db
    required_snr_db = float(sensor["required_snr_db"])
    margin_db = snr_db - required_snr_db

    uncertainty_db = float(scenario.get("uncertainty_sigma_db", 0.0))
    if uncertainty_db < 0:
        raise ValueError("uncertainty_sigma_db cannot be negative")
    conditional_pd = 1.0 if uncertainty_db == 0 and margin_db >= 0 else 0.0
    if uncertainty_db > 0:
        conditional_pd = _normal_cdf(margin_db / uncertainty_db)

    dwell_s = float(observation.get("dwell_s", 1.0))
    overlap = activity_overlap_probability(emitter.get("activity", {"model": "always"}), dwell_s)
    looks = int(observation.get("independent_looks", 1))
    if looks <= 0:
        raise ValueError("independent_looks must be positive")
    single_look_pd = overlap * conditional_pd
    single_sensor_pd = 1.0 - (1.0 - single_look_pd) ** looks
    sensor_count = int(observation.get("sensor_count", 1))
    if sensor_count <= 0:
        raise ValueError("sensor_count must be positive")
    total_pd = 1.0 - (1.0 - single_sensor_pd) ** sensor_count

    horizon_km: float | None = None
    beyond_horizon: bool | None = None
    if "height_m" in emitter and "height_m" in sensor:
        horizon_km = radio_horizon_km(
            float(emitter["height_m"]),
            float(sensor["height_m"]),
            float(propagation.get("earth_k_factor", 4.0 / 3.0)),
        )
        beyond_horizon = actual_distance_km > horizon_km

    return DetectionResult(
        profile_id=str(scenario["profile_id"]),
        distance_km=actual_distance_km,
        frequency_mhz=frequency_mhz,
        fspl_db=fspl_db,
        path_loss_db=path_loss_db,
        terrain_diffraction_loss_db=terrain_loss_db,
        dominant_obstacle_distance_km=obstacle_distance_km,
        dominant_obstacle_clearance_m=obstacle_clearance_m,
        received_total_power_dbm=received_total_dbm,
        captured_signal_power_dbm=captured_signal_dbm,
        noise_power_dbm=noise_dbm,
        snr_db=snr_db,
        required_snr_db=required_snr_db,
        snr_margin_db=margin_db,
        probability_active_overlap=overlap,
        probability_detection_if_active=conditional_pd,
        probability_detection=total_pd,
        radio_horizon_km=horizon_km,
        beyond_smooth_earth_horizon=beyond_horizon,
    )


def evaluate_sensor_network(
    scenario: dict[str, Any], sensor_distances_km: list[float] | tuple[float, ...]
) -> SensorNetworkDetectionResult:
    """Evaluate independent sensor nodes at their individual ranges.

    A single directional terrain profile cannot describe several map bearings,
    so it is intentionally omitted here. Supply separate scenarios to model
    node-specific terrain rays. The scenario receiver parameters are otherwise
    shared by every node, and each node is forced to one sensor before the
    independent miss probabilities are multiplied.
    """
    if not sensor_distances_km:
        raise ValueError("sensor_distances_km requires at least one distance")
    node_scenario = deepcopy(scenario)
    node_scenario.setdefault("observation", {})["sensor_count"] = 1
    node_scenario.setdefault("propagation", {}).pop("terrain_profile", None)
    results = tuple(evaluate_scenario(node_scenario, float(distance)) for distance in sensor_distances_km)
    network_miss_probability = 1.0
    for result in results:
        network_miss_probability *= 1.0 - result.probability_detection
    strongest_index = max(
        range(len(results)), key=lambda index: results[index].captured_signal_power_dbm
    )
    return SensorNetworkDetectionResult(
        sensor_results=results,
        probability_detection=1.0 - network_miss_probability,
        nearest_sensor_distance_km=min(result.distance_km for result in results),
        strongest_sensor_index=strongest_index,
    )


def maximum_range_km(
    scenario: dict[str, Any],
    target_probability: float,
    minimum_km: float = 0.001,
    maximum_km: float = 100_000.0,
    iterations: int = 80,
) -> float | None:
    """Return the greatest free-space distance meeting a target probability.

    Returns None if the requested probability is not achievable even at the
    minimum range, commonly because the activity-overlap probability is lower
    than the requested detection probability.
    """
    _clamp_probability(target_probability)
    if target_probability == 0:
        return maximum_km
    if evaluate_scenario(scenario, minimum_km).probability_detection < target_probability:
        return None
    if evaluate_scenario(scenario, maximum_km).probability_detection >= target_probability:
        return maximum_km

    low, high = minimum_km, maximum_km
    for _ in range(iterations):
        middle = (low * high) ** 0.5
        if evaluate_scenario(scenario, middle).probability_detection >= target_probability:
            low = middle
        else:
            high = middle
    return low


def result_as_dict(result: DetectionResult) -> dict[str, Any]:
    return asdict(result)

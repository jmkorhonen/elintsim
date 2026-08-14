"""ELINTsim terrain-aware radial coverage generation and GeoJSON export."""

from __future__ import annotations

from dataclasses import dataclass
from math import asin, atan2, cos, degrees, radians, sin, sqrt
from pathlib import Path
from typing import Any, Iterable, Protocol, Sequence

from .model import evaluate_scenario


EARTH_RADIUS_KM = 6371.0088


class ElevationSource(Protocol):
    def sample_points(self, coordinates: Sequence[tuple[float, float]]) -> list[float | None]:
        """Return elevations for (latitude, longitude) coordinates."""


def destination_point(
    latitude: float, longitude: float, bearing_deg: float, distance_km: float
) -> tuple[float, float]:
    """Spherical-Earth destination point as (latitude, longitude)."""
    angular = distance_km / EARTH_RADIUS_KM
    bearing = radians(bearing_deg)
    lat1 = radians(latitude)
    lon1 = radians(longitude)
    lat2 = asin(
        sin(lat1) * cos(angular)
        + cos(lat1) * sin(angular) * cos(bearing)
    )
    lon2 = lon1 + atan2(
        sin(bearing) * sin(angular) * cos(lat1),
        cos(angular) - sin(lat1) * sin(lat2),
    )
    normalized_lon = (degrees(lon2) + 540.0) % 360.0 - 180.0
    return degrees(lat2), normalized_lon


def haversine_distance_km(
    latitude1: float, longitude1: float, latitude2: float, longitude2: float
) -> float:
    lat1, lat2 = radians(latitude1), radians(latitude2)
    delta_lat = lat2 - lat1
    delta_lon = radians(longitude2 - longitude1)
    a = sin(delta_lat / 2.0) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * asin(sqrt(a))


@dataclass(frozen=True)
class RaySample:
    bearing_deg: float
    profile: list[dict[str, float]]
    coordinates: list[tuple[float, float]]


def sample_terrain_ray(
    source: ElevationSource,
    latitude: float,
    longitude: float,
    bearing_deg: float,
    maximum_range_km: float,
    radial_step_km: float,
) -> RaySample:
    """Sample a DEM ray, stopping at the first unavailable cell."""
    if maximum_range_km <= 0 or radial_step_km <= 0:
        raise ValueError("maximum_range_km and radial_step_km must be positive")
    distances: list[float] = [0.0]
    next_distance = radial_step_km
    while next_distance < maximum_range_km:
        distances.append(next_distance)
        next_distance += radial_step_km
    if distances[-1] != maximum_range_km:
        distances.append(maximum_range_km)
    coordinates = [
        destination_point(latitude, longitude, bearing_deg, distance)
        for distance in distances
    ]
    elevations = source.sample_points(coordinates)
    profile: list[dict[str, float]] = []
    valid_coordinates: list[tuple[float, float]] = []
    for distance, coordinate, elevation in zip(distances, coordinates, elevations):
        if elevation is None:
            break
        profile.append({"distance_km": distance, "elevation_m": float(elevation)})
        valid_coordinates.append(coordinate)
    return RaySample(bearing_deg, profile, valid_coordinates)


def range_for_probability_along_ray(
    scenario: dict[str, Any], ray: RaySample, target_probability: float
) -> float | None:
    """Find the first outward crossing of a target probability along one ray."""
    if not 0.0 <= target_probability <= 1.0:
        raise ValueError("target_probability must be between zero and one")
    if len(ray.profile) < 2:
        return None
    best_distance: float | None = None
    for endpoint in range(1, len(ray.profile)):
        profile = ray.profile[: endpoint + 1]
        candidate = {
            **scenario,
            "distance_km": profile[-1]["distance_km"],
            "propagation": {
                **scenario.get("propagation", {}),
                "terrain_profile": profile,
            },
        }
        probability = evaluate_scenario(candidate).probability_detection
        if probability >= target_probability:
            best_distance = profile[-1]["distance_km"]
        else:
            break
    return best_distance


def generate_terrain_coverage(
    scenario: dict[str, Any],
    source: ElevationSource,
    latitude: float,
    longitude: float,
    thresholds: Iterable[float] = (0.1, 0.5, 0.9),
    maximum_range_km: float = 50.0,
    azimuth_step_deg: float = 10.0,
    radial_step_km: float = 0.5,
    dem_label: str | None = None,
) -> dict[str, Any]:
    """Generate terrain-aware probability polygons as a GeoJSON FeatureCollection."""
    if not 0 < azimuth_step_deg <= 180:
        raise ValueError("azimuth_step_deg must be in (0, 180]")
    threshold_values = sorted({float(value) for value in thresholds})
    if any(value <= 0 or value >= 1 for value in threshold_values):
        raise ValueError("coverage thresholds must be strictly between zero and one")

    bearings: list[float] = []
    bearing = 0.0
    while bearing < 360.0 - 1e-9:
        bearings.append(bearing)
        bearing += azimuth_step_deg
    rays = [
        sample_terrain_ray(
            source,
            latitude,
            longitude,
            bearing_value,
            maximum_range_km,
            radial_step_km,
        )
        for bearing_value in bearings
    ]

    features: list[dict[str, Any]] = []
    for threshold in threshold_values:
        radial_ranges: list[dict[str, float | None]] = []
        ring: list[list[float]] = []
        for ray in rays:
            solved_range = range_for_probability_along_ray(scenario, ray, threshold)
            radial_ranges.append({"bearing_deg": ray.bearing_deg, "range_km": solved_range})
            boundary_range = solved_range or 0.0
            boundary_lat, boundary_lon = destination_point(
                latitude, longitude, ray.bearing_deg, boundary_range
            )
            ring.append([boundary_lon, boundary_lat])
        if ring:
            ring.append(ring[0])
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "kind": "terrain_probability_contour",
                    "scenario_id": scenario["id"],
                    "profile_id": scenario["profile_id"],
                    "probability": threshold,
                    "dem": dem_label,
                    "maximum_range_km": maximum_range_km,
                    "azimuth_step_deg": azimuth_step_deg,
                    "radial_step_km": radial_step_km,
                    "radial_ranges_km": radial_ranges,
                    "model": "effective-Earth plus dominant knife-edge",
                },
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        )

    return {
        "type": "FeatureCollection",
        "name": f"{scenario['id']}_terrain_coverage",
        "properties": {
            "origin": {"latitude": latitude, "longitude": longitude},
            "terrain_source": dem_label,
            "warning": "Educational dominant-knife-edge approximation; not a full ITU-R P.1812 coverage prediction.",
        },
        "features": features,
    }


class RasterDem:
    """GeoTIFF-backed elevation source. Rasterio and pyproj are optional dependencies."""

    def __init__(self, path: str | Path):
        try:
            import rasterio
            from pyproj import Transformer
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise RuntimeError("RasterDem requires rasterio and pyproj") from exc
        self.path = Path(path)
        self.dataset = rasterio.open(self.path)
        if self.dataset.crs is None:
            self.dataset.close()
            raise ValueError("DEM must have a coordinate reference system")
        self.transformer = Transformer.from_crs("EPSG:4326", self.dataset.crs, always_xy=True)

    def close(self) -> None:
        self.dataset.close()

    def __enter__(self) -> "RasterDem":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def sample_points(self, coordinates: Sequence[tuple[float, float]]) -> list[float | None]:
        projected = [
            self.transformer.transform(longitude, latitude)
            for latitude, longitude in coordinates
        ]
        bounds = self.dataset.bounds
        nodata = self.dataset.nodata
        output: list[float | None] = []
        for (x_coord, y_coord), sample in zip(projected, self.dataset.sample(projected, masked=True)):
            if not (bounds.left <= x_coord <= bounds.right and bounds.bottom <= y_coord <= bounds.top):
                output.append(None)
                continue
            value = sample[0]
            if getattr(value, "mask", False) or (nodata is not None and float(value) == nodata):
                output.append(None)
            else:
                output.append(float(value))
        return output

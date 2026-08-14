"""ELINTsim first-order AOA/TDOA geometry and confidence ellipses.

The functions use a local east/north tangent plane. They describe uncertainty
from idealized independent measurement errors and network geometry; they do not
model multipath, clock bias, terrain masking, waveform ambiguity or calibration.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, pi, radians, sin, sqrt
from typing import Iterable


LIGHT_SPEED_M_S = 299_792_458.0
EARTH_RADIUS_M = 6_371_000.0
CHI_SQUARE_2D = {0.5: 1.386294, 0.9: 4.605170, 0.95: 5.991465, 0.99: 9.210340}


@dataclass(frozen=True)
class ErrorEllipse:
    semi_major_m: float
    semi_minor_m: float
    orientation_deg_from_north: float
    confidence: float
    covariance_m2: tuple[tuple[float, float], tuple[float, float]]


def geographic_to_local_m(
    latitude: float,
    longitude: float,
    origin_latitude: float,
    origin_longitude: float,
) -> tuple[float, float]:
    """Approximate WGS84 coordinates as east/north metres near an origin."""
    mean_latitude = radians((latitude + origin_latitude) / 2.0)
    east_m = radians(longitude - origin_longitude) * EARTH_RADIUS_M * cos(mean_latitude)
    north_m = radians(latitude - origin_latitude) * EARTH_RADIUS_M
    return east_m, north_m


def local_to_geographic(
    east_m: float,
    north_m: float,
    origin_latitude: float,
    origin_longitude: float,
) -> tuple[float, float]:
    """Convert local east/north metres back to approximate WGS84 coordinates."""
    latitude = origin_latitude + degrees(north_m / EARTH_RADIUS_M)
    longitude = origin_longitude + degrees(
        east_m / (EARTH_RADIUS_M * cos(radians((latitude + origin_latitude) / 2.0)))
    )
    return latitude, longitude


def _add_information(
    information: list[list[float]], gradient: tuple[float, float], variance: float
) -> None:
    gx, gy = gradient
    weight = 1.0 / variance
    information[0][0] += gx * gx * weight
    information[0][1] += gx * gy * weight
    information[1][0] += gx * gy * weight
    information[1][1] += gy * gy * weight


def _inverse_2x2(matrix: list[list[float]]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    determinant = matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0]
    scale = max(abs(matrix[0][0] * matrix[1][1]), abs(matrix[0][1] * matrix[1][0]), 1e-30)
    if determinant <= scale * 1e-12:
        return None
    return (
        (matrix[1][1] / determinant, -matrix[0][1] / determinant),
        (-matrix[1][0] / determinant, matrix[0][0] / determinant),
    )


def geolocation_covariance(
    sensors_xy_m: Iterable[tuple[float, float]],
    method: str = "hybrid",
    bearing_sigma_deg: float = 2.5,
    timing_sigma_ns: float = 100.0,
    target_xy_m: tuple[float, float] = (0.0, 0.0),
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Return local x/y covariance for idealized AOA, TDOA or hybrid data.

    TDOA observations are range differences relative to the first sensor. For
    simplicity they are treated as independent even though a shared reference
    introduces correlation; the caller should interpret the result as a
    geometry illustration rather than calibrated accuracy.
    """
    sensors = list(sensors_xy_m)
    if method not in {"aoa", "tdoa", "hybrid"}:
        raise ValueError("method must be 'aoa', 'tdoa' or 'hybrid'")
    if bearing_sigma_deg <= 0 or timing_sigma_ns <= 0:
        raise ValueError("measurement sigmas must be positive")
    target_x, target_y = target_xy_m
    information = [[0.0, 0.0], [0.0, 0.0]]

    if method in {"aoa", "hybrid"} and len(sensors) >= 2:
        variance = radians(bearing_sigma_deg) ** 2
        for sensor_x, sensor_y in sensors:
            dx, dy = target_x - sensor_x, target_y - sensor_y
            range_squared = dx * dx + dy * dy
            if range_squared <= 1.0:
                continue
            _add_information(information, (dy / range_squared, -dx / range_squared), variance)

    if method in {"tdoa", "hybrid"} and len(sensors) >= 3:
        reference_x, reference_y = sensors[0]
        ref_dx, ref_dy = target_x - reference_x, target_y - reference_y
        ref_range = hypot(ref_dx, ref_dy)
        range_sigma_m = LIGHT_SPEED_M_S * timing_sigma_ns * 1e-9
        if ref_range > 1.0:
            for sensor_x, sensor_y in sensors[1:]:
                dx, dy = target_x - sensor_x, target_y - sensor_y
                distance = hypot(dx, dy)
                if distance <= 1.0:
                    continue
                gradient = (
                    dx / distance - ref_dx / ref_range,
                    dy / distance - ref_dy / ref_range,
                )
                _add_information(information, gradient, range_sigma_m**2)

    return _inverse_2x2(information)


def confidence_ellipse(
    covariance_m2: tuple[tuple[float, float], tuple[float, float]],
    confidence: float = 0.9,
) -> ErrorEllipse:
    """Convert a 2D covariance matrix to a confidence ellipse."""
    if confidence not in CHI_SQUARE_2D:
        raise ValueError(f"confidence must be one of {sorted(CHI_SQUARE_2D)}")
    a, b = covariance_m2[0]
    _, d = covariance_m2[1]
    trace = a + d
    root = sqrt(max(0.0, ((a - d) / 2.0) ** 2 + b * b))
    major_variance = trace / 2.0 + root
    minor_variance = trace / 2.0 - root
    if minor_variance < 0:
        raise ValueError("covariance matrix must be positive semidefinite")

    if abs(b) > 1e-15:
        east_component = b
        north_component = major_variance - a
    elif a >= d:
        east_component, north_component = 1.0, 0.0
    else:
        east_component, north_component = 0.0, 1.0
    orientation = degrees(atan2(east_component, north_component)) % 180.0
    scale = CHI_SQUARE_2D[confidence]
    return ErrorEllipse(
        semi_major_m=sqrt(max(0.0, major_variance) * scale),
        semi_minor_m=sqrt(max(0.0, minor_variance) * scale),
        orientation_deg_from_north=orientation,
        confidence=confidence,
        covariance_m2=covariance_m2,
    )


def ellipse_points_geographic(
    ellipse: ErrorEllipse,
    center_latitude: float,
    center_longitude: float,
    point_count: int = 72,
) -> list[tuple[float, float]]:
    """Return a closed WGS84 polygon approximating an error ellipse."""
    if point_count < 12:
        raise ValueError("point_count must be at least 12")
    bearing = radians(ellipse.orientation_deg_from_north)
    major_east, major_north = sin(bearing), cos(bearing)
    minor_east, minor_north = cos(bearing), -sin(bearing)
    points = []
    for index in range(point_count + 1):
        angle = 2.0 * pi * index / point_count
        east = ellipse.semi_major_m * cos(angle) * major_east + ellipse.semi_minor_m * sin(angle) * minor_east
        north = ellipse.semi_major_m * cos(angle) * major_north + ellipse.semi_minor_m * sin(angle) * minor_north
        points.append(local_to_geographic(east, north, center_latitude, center_longitude))
    return points

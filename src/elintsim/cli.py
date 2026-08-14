"""Command-line interface for ELINTsim."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .model import evaluate_scenario, maximum_range_km, result_as_dict


SOURCE_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_PARENT = Path(__file__).resolve().parents[1]


def _resource_path(relative_path: str) -> Path:
    """Locate repository data or the wheel-installed shared copy."""
    candidates = [
        SOURCE_ROOT / relative_path,
        PACKAGE_PARENT / "share" / "elintsim" / relative_path,
        Path(sys.prefix) / "share" / "elintsim" / relative_path,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


DEFAULT_SCENARIOS = _resource_path("examples/scenarios.json")
DEFAULT_CATALOGUE = _resource_path("data/emitter_profiles.json")
DEFAULT_SENSOR_CATALOGUE = _resource_path("data/sensor_profiles.json")


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _find_scenario(document: dict[str, Any], scenario_id: str) -> dict[str, Any]:
    for scenario in document["scenarios"]:
        if scenario["id"] == scenario_id:
            return scenario
    available = ", ".join(item["id"] for item in document["scenarios"])
    raise SystemExit(f"unknown scenario {scenario_id!r}; available: {available}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="ELINTsim public-source RF modelling workbench")
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="list emitter profiles and scenarios")
    list_parser.add_argument("--catalogue", type=Path, default=DEFAULT_CATALOGUE)
    list_parser.add_argument("--sensors", type=Path, default=DEFAULT_SENSOR_CATALOGUE)
    list_parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)

    evaluate_parser = subparsers.add_parser("evaluate", help="evaluate one scenario")
    evaluate_parser.add_argument("scenario_id")
    evaluate_parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    evaluate_parser.add_argument("--distance-km", type=float)

    range_parser = subparsers.add_parser("range", help="solve maximum free-space detection range")
    range_parser.add_argument("scenario_id")
    range_parser.add_argument("--probability", type=float, default=0.5)
    range_parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)

    coverage_parser = subparsers.add_parser("coverage", help="export terrain-aware GeoJSON contours from a DEM")
    coverage_parser.add_argument("scenario_id")
    coverage_parser.add_argument("--dem", type=Path, required=True, help="georeferenced elevation GeoTIFF")
    coverage_parser.add_argument("--output", type=Path, required=True, help="output GeoJSON path")
    coverage_parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    coverage_parser.add_argument("--latitude", type=float)
    coverage_parser.add_argument("--longitude", type=float)
    coverage_parser.add_argument("--thresholds", type=float, nargs="+", default=[0.1, 0.5, 0.9])
    coverage_parser.add_argument("--max-range-km", type=float, default=50.0)
    coverage_parser.add_argument("--azimuth-step-deg", type=float, default=10.0)
    coverage_parser.add_argument("--radial-step-km", type=float, default=0.5)
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    if args.command == "list":
        profiles = _load_json(args.catalogue)["profiles"]
        sensors = _load_json(args.sensors)["profiles"]
        scenarios = _load_json(args.scenarios)["scenarios"]
        print("Emitter profiles:")
        for profile in profiles:
            print(f"  {profile['id']:<28} {profile['label']}")
        print("\nSensor profiles:")
        for profile in sensors:
            print(f"  {profile['id']:<34} {profile['label']}")
        print("\nExample scenarios:")
        for scenario in scenarios:
            print(f"  {scenario['id']:<28} {scenario['label']}")
        return

    document = _load_json(args.scenarios)
    scenario = _find_scenario(document, args.scenario_id)
    if args.command == "coverage":
        from .coverage import RasterDem, generate_terrain_coverage

        default_origin = scenario.get("map_origin", {})
        latitude = args.latitude if args.latitude is not None else default_origin.get("latitude")
        longitude = args.longitude if args.longitude is not None else default_origin.get("longitude")
        if latitude is None or longitude is None:
            raise SystemExit("coverage requires --latitude and --longitude or a scenario map_origin")
        coverage_scenario = {
            **scenario,
            "propagation": {
                key: value
                for key, value in scenario.get("propagation", {}).items()
                if key != "terrain_profile"
            },
        }
        with RasterDem(args.dem) as dem:
            geojson = generate_terrain_coverage(
                coverage_scenario,
                dem,
                latitude,
                longitude,
                thresholds=args.thresholds,
                maximum_range_km=args.max_range_km,
                azimuth_step_deg=args.azimuth_step_deg,
                radial_step_km=args.radial_step_km,
                dem_label=str(args.dem),
            )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(geojson, indent=2), encoding="utf-8")
        print(json.dumps({
            "scenario_id": args.scenario_id,
            "dem": str(args.dem),
            "output": str(args.output),
            "features": len(geojson["features"]),
        }, indent=2))
        return
    if args.command == "evaluate":
        result = evaluate_scenario(scenario, args.distance_km)
        print(json.dumps(result_as_dict(result), indent=2))
        return

    solved_range = maximum_range_km(scenario, args.probability)
    output = {
        "scenario_id": args.scenario_id,
        "target_probability": args.probability,
        "maximum_range_km": solved_range,
        "note": "Free-space result; horizon and terrain losses are not imposed automatically.",
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()

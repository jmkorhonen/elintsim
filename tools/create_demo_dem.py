"""Create a small synthetic Helsinki-area GeoTIFF for coverage-pipeline testing."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path, nargs="?", default=Path("examples/demo_synthetic_dem.tif"))
    args = parser.parse_args()

    latitude, longitude = 60.2360, 24.8170
    to_tm35 = Transformer.from_crs("EPSG:4326", "EPSG:3067", always_xy=True)
    center_x, center_y = to_tm35.transform(longitude, latitude)
    pixel_size = 100.0
    width = height = 500
    left = center_x - width * pixel_size / 2
    top = center_y + height * pixel_size / 2
    y_index, x_index = np.mgrid[0:height, 0:width]
    x = left + (x_index + 0.5) * pixel_size
    y = top - (y_index + 0.5) * pixel_size

    base = 24.0 + 0.00008 * (y - center_y)
    east_ridge = 125.0 * np.exp(-((x - (center_x + 5000.0)) / 900.0) ** 2)
    north_hill = 75.0 * np.exp(
        -(((x - (center_x - 2000.0)) / 2200.0) ** 2 + ((y - (center_y + 7000.0)) / 1800.0) ** 2)
    )
    terrain = (base + east_ridge + north_hill).astype("float32")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        args.output,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="float32",
        crs="EPSG:3067",
        transform=from_origin(left, top, pixel_size, pixel_size),
        compress="deflate",
        predictor=3,
        nodata=-9999.0,
    ) as dataset:
        dataset.write(terrain, 1)
        dataset.update_tags(
            title="Synthetic DEM for Civilian Emitter Lab",
            warning="Not real terrain; generated for software verification",
        )
    print(args.output.resolve())


if __name__ == "__main__":
    main()


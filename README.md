# ELINTsim

[![CI](https://github.com/jmkorhonen/elintsim/actions/workflows/ci.yml/badge.svg)](https://github.com/jmkorhonen/elintsim/actions/workflows/ci.yml)
[![Deploy dashboard](https://github.com/jmkorhonen/elintsim/actions/workflows/pages.yml/badge.svg)](https://github.com/jmkorhonen/elintsim/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

ELINTsim contains source-traceable catalogues of civilian and military RF emitters
and public or explicitly inferred monitoring sensors, plus a deliberately
simple probability-of-intercept calculator. It is an educational first-order
model, not a claim about the capabilities of any intelligence system.

All equipment parameters are drawn from cited public sources or labelled as
modelling assumptions. See [METHODOLOGY.md](METHODOLOGY.md) before interpreting
or extending the results.

## What is included

- `data/emitter_profiles.json`: published equipment or regulatory envelopes,
  source URLs, confidence labels and modelling cautions.
- `data/sensor_profiles.json`: Soviet-era historical models, published modern
  receiver envelopes and transparent modern tactical/airborne inferences.
- `examples/scenarios.json`: explicit assumptions for civilian emitters and
  military radios, relay terminals, electronic-attack transmitters and radar.
- `src/elintsim/model.py`: link budget, activity overlap, uncertainty,
  terrain-profile diffraction and probability-of-detection calculations.
- `src/elintsim/geolocation.py`: local AOA/TDOA information matrices and
  confidence-ellipse generation.
- `src/elintsim/cli.py`: commands to list, evaluate and solve range.
- `tests/test_model.py`: numerical and behavioural checks.
- `.github/workflows/`: automated tests and a GitHub Pages deployment.
- `CONTRIBUTING.md`: source, confidence, and responsible-contribution policy.

The core calculator has no third-party runtime dependency. GeoTIFF terrain
coverage uses the optional geospatial dependencies described below.

## Run it

From PowerShell in the repository:

```powershell
python -m pip install -e .
elintsim list
elintsim evaluate pmr446_rural_ptt
elintsim evaluate starlink_terrestrial_sidelobe --distance-km 25
elintsim range dji_aircraft_video_ce --probability 0.5
python -m unittest discover -s tests -v
```

Terrain-aware coverage from a georeferenced elevation GeoTIFF requires the
optional `geo` dependencies (`rasterio` and `pyproj`):

```powershell
$env:PYTHONPATH = "src"
python -m elintsim.cli coverage pmr446_ridge_profile `
  --dem path\to\elevation.tif `
  --output output\pmr446_coverage.geojson `
  --thresholds 0.1 0.5 0.9 `
  --max-range-km 30 `
  --azimuth-step-deg 5 `
  --radial-step-km 0.25
```

The command transforms WGS84 map coordinates into the DEM's declared CRS,
samples one elevation ray per azimuth, evaluates each outward range step, and
writes one GeoJSON polygon per probability threshold. The DEM must cover the
origin and requested range in every desired direction. Rays stop when they
leave the raster or encounter NoData.

For a real Finnish input, the National Land Survey publishes an open 10 m
elevation model as GeoTIFF in EPSG:3067 with N2000 heights. It can be downloaded
through [MapSite](https://www.maanmittauslaitos.fi/en/e-services/mapsite); see the
[dataset description](https://www.maanmittauslaitos.fi/en/maps-and-spatial-data/datasets-and-interfaces/product-descriptions/elevation-model-10-m)
for coverage, accuracy and licence details.

For the interactive browser view, start a local static server from the repository:

```powershell
python -m http.server 8000
```

Then open `http://localhost:8000/web/`. The page reads the same catalogues and
scenario files used by the Python calculator. Emitters and sensor models can be
selected independently. The nearest-node distance is calculated from the map;
emitter height, sensor altitude and number of
cooperating sensors remain visible; detailed RF, propagation and observation
parameters are grouped under three **Advanced settings** menus. An incompatible
frequency pairing is identified and its detection probability is forced to zero.

The dashboard provides headline link-budget results, a probability-versus-range
curve, separate emitter/sensor provenance links and a smooth-Earth horizon
warning. It also displays an OpenStreetMap-based
geographic view with 10%, 50% and 90% radial probability contours, and plots any
terrain ray contained in the selected scenario. Leaflet and map tiles require an
internet connection; the calculator continues to work if they are unavailable.
Use **Load coverage GeoJSON** to display output from the coverage command.

## Publish the dashboard with GitHub Pages

The included Pages workflow assembles only `web/`, `data/`, `examples/`, and
the root redirect page. After pushing the repository to GitHub:

1. Open **Settings → Pages**.
2. Set the publishing source to **GitHub Actions**.
3. Run **Deploy dashboard to GitHub Pages**, or push to `main`.

The repository root redirects to the dashboard under `/web/`. The deployment
uses GitHub's official Pages actions and does not publish the Python source,
tests, local reports, or generated working files.

Once Pages is enabled, the expected public address is
<https://jmkorhonen.github.io/elintsim/>.

Each cooperating sensor also has its own editable latitude and longitude, a
draggable numbered map marker, and a map-derived range and detection result.
The headline probability combines the different node probabilities as
`1 - product(1 - Pd_node)`. **Arrange around emitter** creates a regular
starting geometry; **Fit network** shows all receivers and **Fit ellipse** zooms
to the calculated uncertainty region. AOA, TDOA and hybrid modes are available.
The AOA bearing error, TDOA timing error and ellipse confidence are assumptions
under **Advanced geolocation assumptions**.

The `range` command gives the distance at which the selected scenario reaches
the requested total probability across its configured number of independent
looks and sensors. It is a free-space-derived result with only the additional
losses stated in the scenario.

The `pmr446_ridge_profile` example includes an elevation profile. Its reported
path loss adds effective-Earth curvature and the loss from the dominant
knife-edge obstruction. The method follows the isolated-obstacle approximation
in [ITU-R P.526-16](https://www.itu.int/dms_pubrec/itu-r/rec/p/R-REC-P.526-16-202511-I%21%21PDF-E.pdf).

`examples/demo_synthetic_dem.tif` and
`examples/demo_terrain_coverage.geojson` are generated test artifacts, not real
terrain. The synthetic raster contains a deliberate ridge east of the emitter;
the 90% polygon demonstrates the resulting RF shadow. Regenerate them with:

```powershell
python tools\create_demo_dem.py examples\demo_synthetic_dem.tif
python -m elintsim.cli coverage pmr446_ridge_profile `
  --dem examples\demo_synthetic_dem.tif `
  --output examples\demo_terrain_coverage.geojson `
  --max-range-km 20 --azimuth-step-deg 10 --radial-step-km 0.5
```

## Calculation

For one observation, the calculator uses:

```text
received total power
  = active EIRP - emitter pattern loss + sensor gain
    - cable loss - free-space loss - explicit propagation losses

captured signal power
  = received total power
    + 10 log10(min(1, analysis bandwidth / occupied bandwidth))

noise power
  = -173.98 dBm/Hz + 10 log10(analysis bandwidth) + noise figure

SNR margin
  = captured signal - noise - implementation loss - required SNR
```

The active-state detection probability is the normal CDF of the SNR margin
using `uncertainty_sigma_db`. The total result also includes the probability
that an emission overlaps the sensor dwell. For multiple independent looks and
equivalent independent sensors:

```text
Pd_one_sensor = 1 - (1 - P_overlap * Pd_if_active) ^ number_of_looks
Pd_network = 1 - product(1 - Pd_sensor_i)
```

Activity models currently supported are continuous, fixed occupancy, periodic
bursts with unknown phase, and Poisson-distributed burst starts.

## Geolocation geometry

The reusable implementation is in `src/elintsim/geolocation.py`. Sensor
coordinates are projected onto a local east/north tangent plane. AOA contributes
the derivative of bearing with respect to target position. TDOA contributes the
derivative of each sensor-to-reference range difference; timing uncertainty is
converted to metres with the speed of light. The inverse summed information
matrix is treated as a local position covariance, then scaled by the two-degree-
of-freedom chi-square value for the selected confidence.

This follows the first-order geometry principles discussed in
[ITU-R Report SM.2211](https://www.itu.int/en/publications/ITU-R/pages/publications.aspx?parent=R-REP-SM.2211-2-2018)
and the public [CRFS 3D TDOA discussion](https://pages.crfs.com/hubfs/whitepapers/Passive%20Geolocation%20with%203D%20TDOA.pdf).
The confidence-ellipse treatment is consistent with the statistical line-of-
position model in [NBSIR 78-1457](https://nvlpubs.nist.gov/nistpubs/Legacy/IR/nbsir78-1457.pdf).

Important simplifications: TDOA differences sharing a reference are treated as
independent, the target is evaluated at its entered location, and the ellipse
does not include clock bias, multipath, calibration error, terrain masking,
waveform ambiguity, sensor-position error or missed detections. It illustrates
geometry dilution and measurement assumptions; it is not an operational CEP.
In the browser dashboard each sensor-to-emitter geodesic distance drives a
separate link budget. A matching terrain ray can apply to a one-node layout.
Because one elevation profile cannot represent several bearings, multi-node
layouts use the stated free-space and extra-loss terms; node-specific terrain
rays remain a future extension.

## Interpret the output carefully

The catalogue separates published data from scenario assumptions. In
particular:

- A cellular handset's 23 dBm class is a maximum conducted power. Network
  power control often makes active power much lower.
- Starlink's cited 38.2 dBW value is for the filed high-performance terminal
  and its satellite-pointing main beam. Terrestrial interception normally
  depends on poorly documented sidelobes.
- The drone example uses a published CE-region EIRP ceiling, while bandwidth
  and activity are assumptions.
- ADS-B power is instantaneous pulse power, not time-averaged power.
- Russian military profiles retain manufacturer-published bands and conducted
  powers separately from assumed antennas, bandwidths and activity.
- The P-18-2 radar sheet publishes only a meter-band role and detection-range
  envelope. Its center frequency, EIRP, bandwidth and scan activity are visibly
  low-confidence modelling defaults, not equipment specifications.
- Regulatory limits vary with jurisdiction and sometimes with sub-band.
- The CRFS, Rohde & Schwarz and thinkRF entries use public receiver envelopes;
  antenna installation and detection-threshold defaults remain assumptions.
- R-381T receiver sensitivity is not public. Its link-budget values are a
  low-confidence model, while published band and system-composition claims are
  retained separately.
- The modern tactical and airborne entries are explicit inferences from
  commercially published receiver technology, not profiles of named military
  platforms.

The smooth-Earth radio horizon is reported when antenna heights are provided.
When a terrain profile is explicitly present, the model applies effective-Earth
curvature and a single dominant knife-edge calculation. It does not infer
terrain around radial map contours, and it labels those contours accordingly.

## Sources, licensing, and citation

The project's original code, documentation, catalogue structure, and modelling
assumptions are available under the [MIT License](LICENSE). Cited standards,
manufacturer documents, maps, and reports retain their publishers' terms; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

The ICDS report *Russia's Electronic Warfare Capabilities to 2025* is useful
background material but is not redistributed by this repository. Download it
from the [International Centre for Defence and Security](https://icds.ee/en/russias-electronic-warfare-capabilities-to-2025-challenging-nato-in-the-electromagnetic-spectrum/).

Citation metadata is provided in [CITATION.cff](CITATION.cff). Contributions
are welcome under the provenance and safety requirements in
[CONTRIBUTING.md](CONTRIBUTING.md). Software vulnerabilities should be handled
according to [SECURITY.md](SECURITY.md).

## Sensible next extensions

1. Replace the dominant-obstacle approximation with full ITU-R P.1812/P.526
   multi-obstacle and clutter calculations.
2. Add antenna azimuth/elevation patterns and moving satellite geometry.
3. Replace the generic SNR threshold with waveform-specific detectors.
4. Correlate TDOA measurements sharing a reference and solve a noisy target
   estimate rather than evaluating covariance at the known emitter point.
5. Add sensor-specific detection gates, terrain paths and measurement errors.

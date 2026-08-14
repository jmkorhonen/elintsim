"use strict";

const ids = [
  "scenario", "emitterProfile", "sensorProfile", "distance", "emitterHeight", "sensorHeight", "sensorCount",
  "geoMethod", "bearingSigma", "timingSigma", "ellipseConfidence", "networkRadius",
  "frequency", "eirp", "patternLoss", "signalBw",
  "analysisBw", "extraLoss", "polarizationLoss", "sensorGain", "noiseFigure",
  "cableLoss", "implementationLoss", "requiredSnr", "uncertainty", "dwell", "looks", "mapLat", "mapLon"
];
const el = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
let scenarioDocument;
let catalogue;
let sensorCatalogue;
let activeScenario;
let baseScenario;
let currentSensorProfile = null;
let map;
let mapLayers;
let terrainCoverageLayers;
let sensorNetworkLayers;
let sensorPositions = [];
let geolocationEllipseLayer = null;

const EARTH_RADIUS_M = 6371000;
const LIGHT_SPEED_M_S = 299792458;
const CHI_SQUARE_2D = {"0.5": 1.386294, "0.9": 4.605170, "0.95": 5.991465, "0.99": 9.210340};

const number = input => Number(input.value);
const clamp = value => Math.max(0, Math.min(1, value));

function erf(x) {
  const sign = x < 0 ? -1 : 1;
  const a = Math.abs(x);
  const t = 1 / (1 + 0.3275911 * a);
  const y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-a * a);
  return sign * y;
}

function normalCdf(x) { return 0.5 * (1 + erf(x / Math.sqrt(2))); }

function overlapProbability(activity, dwell) {
  if (!activity || activity.model === "always") return 1;
  if (activity.model === "occupancy") return clamp(activity.duty_fraction);
  if (activity.model === "periodic") return Math.min(1, (activity.burst_s + dwell) / activity.interval_s);
  if (activity.model === "poisson") return 1 - Math.exp(-activity.burst_rate_per_s * (dwell + activity.mean_burst_s));
  throw new Error(`Unsupported activity model: ${activity.model}`);
}

function horizonKm(emitterHeight, sensorHeight, k = 4 / 3) {
  const radius = 6371000 * k;
  return (Math.sqrt(2 * radius * emitterHeight) + Math.sqrt(2 * radius * sensorHeight)) / 1000;
}

function knifeEdgeLoss(v) {
  if (v <= -0.78) return 0;
  return 6.9 + 20 * Math.log10(Math.sqrt((v - 0.1) ** 2 + 1) + v - 0.1);
}

function terrainDiffraction(distanceKm) {
  const profile = activeScenario.propagation?.terrain_profile;
  if (!profile || profile.length < 3) return null;
  const profileEnd = profile.at(-1).distance_km;
  if (Math.abs(profileEnd - distanceKm) > Math.max(1e-6, distanceKm * 1e-6)) return null;
  const total = distanceKm * 1000;
  const start = profile[0].elevation_m + number(el.emitterHeight);
  const end = profile.at(-1).elevation_m + number(el.sensorHeight);
  const wavelength = 299792458 / (number(el.frequency) * 1e6);
  const radius = 6371000 * 4 / 3;
  let best = null;
  for (const point of profile.slice(1, -1)) {
    const d1 = point.distance_km * 1000;
    const d2 = total - d1;
    const lineHeight = start + (end - start) * d1 / total;
    const curvature = d1 * d2 / (2 * radius);
    const clearance = point.elevation_m + curvature - lineHeight;
    const v = clearance * Math.sqrt(2 * total / (wavelength * d1 * d2));
    if (!best || v > best.v) best = {v, clearance, distanceKm: point.distance_km};
  }
  return {...best, loss: knifeEdgeLoss(best.v)};
}

function evaluate(distanceKm, {useTerrain = true} = {}) {
  const frequency = number(el.frequency);
  const fspl = 20 * Math.log10(4 * Math.PI * distanceKm * 1000 / (299792458 / (frequency * 1e6)));
  const terrain = useTerrain ? terrainDiffraction(distanceKm) : null;
  const terrainLoss = terrain?.loss || 0;
  const receivedTotal = number(el.eirp) - number(el.patternLoss) + number(el.sensorGain)
    - number(el.cableLoss) - fspl - number(el.extraLoss) - number(el.polarizationLoss) - terrainLoss;
  const captured = receivedTotal + 10 * Math.log10(Math.min(1, number(el.analysisBw) / number(el.signalBw)));
  const noise = -173.98 + 10 * Math.log10(number(el.analysisBw)) + number(el.noiseFigure);
  const snr = captured - noise - number(el.implementationLoss);
  const margin = snr - number(el.requiredSnr);
  const sigma = number(el.uncertainty);
  const conditional = sigma === 0 ? (margin >= 0 ? 1 : 0) : normalCdf(margin / sigma);
  const overlap = overlapProbability(activeScenario.emitter.activity, number(el.dwell));
  const pdOne = overlap * conditional;
  const perSensorPd = 1 - Math.pow(1 - pdOne, Math.max(1, Math.round(number(el.looks))));
  const supported = sensorSupportsFrequency(currentSensorProfile, frequency);
  const pd = supported ? perSensorPd : 0;
  return {fspl, receivedTotal, captured, noise, snr, margin, conditional, overlap, perSensorPd, pd, supported, terrain, terrainLoss};
}

function formatPercent(value) { return `${(100 * value).toFixed(value < 0.01 ? 2 : 1)}%`; }
function formatDb(value) { return `${value >= 0 ? "+" : ""}${value.toFixed(1)} dB`; }

function sensorSupportsFrequency(profile, frequencyMhz) {
  if (!profile) return true;
  return profile.frequency_ranges_mhz.some(([minimum, maximum]) => frequencyMhz >= minimum && frequencyMhz <= maximum);
}

function noiseFigureFor(profile, frequencyMhz) {
  const bands = profile?.published_specs?.noise_figure_by_band_db || [];
  const band = bands.find(item => frequencyMhz >= item.minimum_mhz && frequencyMhz <= item.maximum_mhz);
  return band?.value_db ?? profile?.model_defaults?.noise_figure_db ?? 10;
}

function geographicToLocal(latitude, longitude, originLatitude, originLongitude) {
  const meanLatitude = (latitude + originLatitude) / 2 * Math.PI / 180;
  return {
    x: (longitude - originLongitude) * Math.PI / 180 * EARTH_RADIUS_M * Math.cos(meanLatitude),
    y: (latitude - originLatitude) * Math.PI / 180 * EARTH_RADIUS_M
  };
}

function localToGeographic(x, y, originLatitude, originLongitude) {
  const latitude = originLatitude + y / EARTH_RADIUS_M * 180 / Math.PI;
  const meanLatitude = (latitude + originLatitude) / 2 * Math.PI / 180;
  const longitude = originLongitude + x / (EARTH_RADIUS_M * Math.cos(meanLatitude)) * 180 / Math.PI;
  return {latitude, longitude};
}

function haversineDistanceKm(latitude1, longitude1, latitude2, longitude2) {
  const toRadians = value => value * Math.PI / 180;
  const deltaLatitude = toRadians(latitude2 - latitude1);
  const deltaLongitude = toRadians(longitude2 - longitude1);
  const a = Math.sin(deltaLatitude / 2) ** 2
    + Math.cos(toRadians(latitude1)) * Math.cos(toRadians(latitude2)) * Math.sin(deltaLongitude / 2) ** 2;
  return 2 * EARTH_RADIUS_M / 1000 * Math.asin(Math.min(1, Math.sqrt(a)));
}

function sensorNetworkEvaluation() {
  ensureSensorPositions();
  const emitterLatitude = number(el.mapLat), emitterLongitude = number(el.mapLon);
  const useTerrain = sensorPositions.length === 1;
  const nodes = sensorPositions.map((position, index) => {
    const distanceKm = Math.max(0.001, haversineDistanceKm(
      emitterLatitude, emitterLongitude, position.latitude, position.longitude
    ));
    return {index, position, distanceKm, result: evaluate(distanceKm, {useTerrain})};
  });
  const bestNode = nodes.reduce((best, node) => !best || node.result.margin > best.result.margin ? node : best, null);
  const nearestNode = nodes.reduce((nearest, node) => !nearest || node.distanceKm < nearest.distanceKm ? node : nearest, null);
  const probability = nodes.reduce((missProbability, node) => missProbability * (1 - node.result.pd), 1);
  return {nodes, bestNode, nearestNode, probability: 1 - probability};
}

function addInformation(matrix, gradientX, gradientY, variance) {
  const weight = 1 / variance;
  matrix.a += gradientX * gradientX * weight;
  matrix.b += gradientX * gradientY * weight;
  matrix.d += gradientY * gradientY * weight;
}

function geolocationEllipse() {
  const method = el.geoMethod.value;
  if (method === "none") return {error: "Detection-only mode: no geolocation ellipse."};
  const minimumSensors = method === "tdoa" ? 3 : 2;
  if (sensorPositions.length < minimumSensors) {
    return {error: `${method.toUpperCase()} requires at least ${minimumSensors} separately positioned sensors.`};
  }
  const originLatitude = number(el.mapLat), originLongitude = number(el.mapLon);
  const sensors = sensorPositions.map(position => geographicToLocal(
    position.latitude, position.longitude, originLatitude, originLongitude
  ));
  const information = {a: 0, b: 0, d: 0};

  if (method === "aoa" || method === "hybrid") {
    const variance = (number(el.bearingSigma) * Math.PI / 180) ** 2;
    for (const sensor of sensors) {
      const dx = -sensor.x, dy = -sensor.y;
      const rangeSquared = dx * dx + dy * dy;
      if (rangeSquared > 1) addInformation(information, dy / rangeSquared, -dx / rangeSquared, variance);
    }
  }
  if ((method === "tdoa" || method === "hybrid") && sensors.length >= 3) {
    const reference = sensors[0];
    const referenceDx = -reference.x, referenceDy = -reference.y;
    const referenceRange = Math.hypot(referenceDx, referenceDy);
    const rangeSigma = LIGHT_SPEED_M_S * number(el.timingSigma) * 1e-9;
    if (referenceRange > 1) {
      for (const sensor of sensors.slice(1)) {
        const dx = -sensor.x, dy = -sensor.y, distance = Math.hypot(dx, dy);
        if (distance > 1) addInformation(
          information,
          dx / distance - referenceDx / referenceRange,
          dy / distance - referenceDy / referenceRange,
          rangeSigma ** 2
        );
      }
    }
  }

  const determinant = information.a * information.d - information.b * information.b;
  const scaleCheck = Math.max(Math.abs(information.a * information.d), information.b ** 2, 1e-30);
  if (!(determinant > scaleCheck * 1e-12)) return {error: "Sensor geometry is degenerate; move nodes to improve crossing angles."};
  const covariance = {
    a: information.d / determinant,
    b: -information.b / determinant,
    d: information.a / determinant
  };
  const trace = covariance.a + covariance.d;
  const root = Math.sqrt(Math.max(0, ((covariance.a - covariance.d) / 2) ** 2 + covariance.b ** 2));
  const majorVariance = trace / 2 + root;
  const minorVariance = trace / 2 - root;
  let majorEast, majorNorth;
  if (Math.abs(covariance.b) > 1e-15) {
    majorEast = covariance.b;
    majorNorth = majorVariance - covariance.a;
  } else if (covariance.a >= covariance.d) {
    majorEast = 1; majorNorth = 0;
  } else {
    majorEast = 0; majorNorth = 1;
  }
  const confidence = el.ellipseConfidence.value;
  const ellipseScale = CHI_SQUARE_2D[confidence];
  return {
    semiMajor: Math.sqrt(Math.max(0, majorVariance) * ellipseScale),
    semiMinor: Math.sqrt(Math.max(0, minorVariance) * ellipseScale),
    orientation: (Math.atan2(majorEast, majorNorth) * 180 / Math.PI + 180) % 180,
    confidence: Number(confidence)
  };
}

function populateEmitterInputs(scenario) {
  const emitter = scenario.emitter;
  const propagation = scenario.propagation || {};
  el.distance.value = scenario.distance_km;
  el.networkRadius.value = scenario.distance_km;
  el.emitterHeight.value = emitter.height_m || 0;
  el.frequency.value = emitter.frequency_mhz;
  el.eirp.value = emitter.active_eirp_dbm;
  el.patternLoss.value = emitter.directional_pattern_loss_db || 0;
  el.signalBw.value = emitter.occupied_bandwidth_hz;
  el.extraLoss.value = propagation.extra_loss_db || 0;
  el.polarizationLoss.value = propagation.polarization_loss_db || 0;
  el.uncertainty.value = scenario.uncertainty_sigma_db || 0;
  el.mapLat.value = scenario.map_origin?.latitude ?? 60.1699;
  el.mapLon.value = scenario.map_origin?.longitude ?? 24.9384;
  document.getElementById("activityDescription").textContent = JSON.stringify(emitter.activity || {model: "always"}, null, 2);
}

function populateSensorInputs(sensor, observation = {}, sensorCount = 1) {
  el.analysisBw.value = sensor.analysis_bandwidth_hz;
  el.sensorGain.value = sensor.antenna_gain_dbi || 0;
  el.sensorHeight.value = sensor.height_m || 0;
  el.noiseFigure.value = sensor.noise_figure_db;
  el.cableLoss.value = sensor.cable_loss_db || 0;
  el.implementationLoss.value = sensor.implementation_loss_db || 0;
  el.requiredSnr.value = sensor.required_snr_db;
  el.dwell.value = observation.dwell_s || 1;
  el.looks.value = observation.independent_looks || 1;
  el.sensorCount.value = sensorCount;
}

function sensorFromProfile(profile) {
  const defaults = profile.model_defaults;
  return {
    analysis_bandwidth_hz: Math.min(number(el.signalBw), defaults.maximum_analysis_bandwidth_hz),
    noise_figure_db: noiseFigureFor(profile, number(el.frequency)),
    antenna_gain_dbi: defaults.antenna_gain_dbi,
    height_m: defaults.height_m,
    cable_loss_db: defaults.cable_loss_db,
    implementation_loss_db: defaults.implementation_loss_db,
    required_snr_db: defaults.required_snr_db
  };
}

function selectSensorProfile(profileId, updateView = true) {
  sensorPositions = [];
  if (profileId === "scenario_default") {
    currentSensorProfile = null;
    activeScenario.sensor = structuredClone(baseScenario.sensor);
    populateSensorInputs(activeScenario.sensor, baseScenario.observation || {}, baseScenario.observation?.sensor_count || 1);
  } else {
    currentSensorProfile = sensorCatalogue.profiles.find(item => item.id === profileId);
    if (!currentSensorProfile) throw new Error(`Unknown sensor profile: ${profileId}`);
    activeScenario.sensor = sensorFromProfile(currentSensorProfile);
    const defaults = currentSensorProfile.model_defaults;
    populateSensorInputs(activeScenario.sensor, {
      dwell_s: defaults.dwell_s,
      independent_looks: defaults.independent_looks
    }, defaults.sensor_count);
  }
  updateProvenance();
  if (updateView) update();
}

function selectEmitterProfile(profileId) {
  const template = scenarioDocument.scenarios.find(item => item.profile_id === profileId);
  if (!template) throw new Error(`No modelling scenario for emitter profile: ${profileId}`);
  const retainedSensor = structuredClone(activeScenario.sensor);
  const retainedObservation = {dwell_s: number(el.dwell), independent_looks: number(el.looks)};
  baseScenario = structuredClone(template);
  activeScenario = structuredClone(template);
  activeScenario.sensor = retainedSensor;
  activeScenario.observation = retainedObservation;
  sensorPositions = [];
  el.scenario.value = template.id;
  populateEmitterInputs(activeScenario);
  if (currentSensorProfile) selectSensorProfile(currentSensorProfile.id, false);
  else populateSensorInputs(retainedSensor, retainedObservation, number(el.sensorCount));
  updateProvenance();
  update();
  updateMap(true);
}

function setScenario(scenario, recenter = true) {
  baseScenario = structuredClone(scenario);
  activeScenario = structuredClone(scenario);
  currentSensorProfile = null;
  sensorPositions = [];
  if (terrainCoverageLayers) terrainCoverageLayers.clearLayers();
  const coverageStatus = document.getElementById("coverageStatus");
  if (coverageStatus) coverageStatus.textContent = "No terrain polygon loaded";
  el.emitterProfile.value = activeScenario.profile_id;
  el.sensorProfile.value = "scenario_default";
  populateEmitterInputs(activeScenario);
  populateSensorInputs(activeScenario.sensor, activeScenario.observation || {}, activeScenario.observation?.sensor_count || 1);
  updateProvenance();
  update();
  updateMap(recenter);
}

function updateProvenance() {
  const profile = catalogue.profiles.find(item => item.id === activeScenario.profile_id);
  document.getElementById("profileName").textContent = profile.label;
  document.getElementById("confidence").textContent = `Confidence: ${profile.confidence.replaceAll("_", " ")}`;
  const list = document.getElementById("sources");
  list.replaceChildren(...profile.sources.map(source => {
    const li = document.createElement("li");
    const link = document.createElement("a");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.textContent = source.title;
    li.append(link);
    return li;
  }));

  const sensorName = document.getElementById("sensorProfileName");
  const sensorConfidence = document.getElementById("sensorConfidence");
  const sensorSources = document.getElementById("sensorSources");
  const sensorNotes = document.getElementById("sensorNotes");
  if (!currentSensorProfile) {
    sensorName.textContent = "Scenario-defined receiver";
    sensorConfidence.textContent = "Confidence: educational assumptions";
    sensorSources.replaceChildren();
    sensorNotes.textContent = "Choose a catalogued sensor to apply a source-traceable receiver envelope.";
    return;
  }
  sensorName.textContent = currentSensorProfile.label;
  sensorConfidence.textContent = `Confidence: ${currentSensorProfile.confidence.replaceAll("_", " ")}`;
  sensorSources.replaceChildren(...currentSensorProfile.sources.map(source => {
    const li = document.createElement("li");
    const link = document.createElement("a");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.textContent = source.title;
    li.append(link);
    return li;
  }));
  sensorNotes.textContent = currentSensorProfile.modelling_notes.join(" ");
}

function drawChart(network) {
  const svg = document.getElementById("chart");
  const width = 760, height = 350;
  const margin = {left: 58, right: 22, top: 16, bottom: 45};
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const selectedDistance = Math.max(0.001, number(el.distance));
  const horizon = horizonKm(number(el.emitterHeight), number(el.sensorHeight));
  const minRange = Math.max(0.001, selectedDistance / 100);
  const maxRange = Math.max(selectedDistance * 100, horizon * 3, 1);
  const minLog = Math.log10(minRange), maxLog = Math.log10(maxRange);
  const x = d => margin.left + (Math.log10(d) - minLog) / (maxLog - minLog) * plotW;
  const y = p => margin.top + (1 - p) * plotH;
  const points = Array.from({length: 180}, (_, index) => {
    const d = Math.pow(10, minLog + index / 179 * (maxLog - minLog));
    return [x(d), y(evaluate(d, {useTerrain: false}).pd)];
  });
  const path = points.map((point, index) => `${index ? "L" : "M"}${point[0].toFixed(2)},${point[1].toFixed(2)}`).join(" ");
  const current = network.nearestNode.result;

  const yGrid = [0, .25, .5, .75, 1].map(p => `
    <line x1="${margin.left}" x2="${width - margin.right}" y1="${y(p)}" y2="${y(p)}" stroke="#29383e"/>
    <text x="${margin.left - 11}" y="${y(p) + 4}" text-anchor="end" fill="#71868d" font-size="11">${Math.round(p * 100)}%</text>`).join("");
  const xTicks = Array.from({length: 5}, (_, i) => Math.pow(10, minLog + i / 4 * (maxLog - minLog)));
  const xGrid = xTicks.map(d => `
    <line x1="${x(d)}" x2="${x(d)}" y1="${margin.top}" y2="${height - margin.bottom}" stroke="#1f2d32"/>
    <text x="${x(d)}" y="${height - 18}" text-anchor="middle" fill="#71868d" font-size="11">${d < 1 ? d.toFixed(2) : d.toFixed(d < 10 ? 1 : 0)} km</text>`).join("");
  const horizonLine = horizon >= minRange && horizon <= maxRange
    ? `<line x1="${x(horizon)}" x2="${x(horizon)}" y1="${margin.top}" y2="${height - margin.bottom}" stroke="#f0c36a" stroke-dasharray="5 5"/>`
    : "";
  svg.innerHTML = `${yGrid}${xGrid}${horizonLine}
    <path d="${path}" fill="none" stroke="#79e2b8" stroke-width="3"/>
    <circle cx="${x(selectedDistance)}" cy="${y(current.pd)}" r="6" fill="#091014" stroke="#79e2b8" stroke-width="3"/>
    <text x="${margin.left + plotW / 2}" y="${height - 1}" text-anchor="middle" fill="#8fa3aa" font-size="12">Logarithmic range</text>`;

  const warning = document.getElementById("horizonWarning");
  warning.textContent = selectedDistance > horizon
    ? `Beyond the approximate ${horizon.toFixed(1)} km smooth-Earth radio horizon. The plotted free-space result is optimistic unless diffraction or elevated paths are modelled.`
    : `Approximate smooth-Earth radio horizon: ${horizon.toFixed(1)} km.`;
}

function solveRange(targetProbability, maxKm = 5000) {
  const minKm = 0.001;
  if (evaluate(minKm, {useTerrain: false}).pd < targetProbability) return null;
  if (evaluate(maxKm, {useTerrain: false}).pd >= targetProbability) return maxKm;
  let low = minKm, high = maxKm;
  for (let i = 0; i < 70; i++) {
    const middle = Math.sqrt(low * high);
    if (evaluate(middle, {useTerrain: false}).pd >= targetProbability) low = middle;
    else high = middle;
  }
  return low;
}

function initializeMap() {
  const container = document.getElementById("map");
  if (!window.L) {
    container.innerHTML = "<p class='map-note'>Leaflet could not load. The calculator remains available, but the geographic view requires access to the Leaflet and OpenStreetMap CDNs.</p>";
    return;
  }
  map = L.map(container, {zoomControl: true}).setView([60.1699, 24.9384], 10);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors"
  }).addTo(map);
  mapLayers = L.layerGroup().addTo(map);
  terrainCoverageLayers = L.featureGroup().addTo(map);
  sensorNetworkLayers = L.featureGroup().addTo(map);
  map.on("click", event => {
    el.mapLat.value = event.latlng.lat.toFixed(5);
    el.mapLon.value = event.latlng.lng.toFixed(5);
    update();
  });
}

function arrangeSensorPositions({fit = false} = {}) {
  if (!activeScenario) return;
  const count = Math.max(1, Math.round(number(el.sensorCount)));
  const radiusM = Math.max(50, number(el.networkRadius) * 1000);
  const originLatitude = number(el.mapLat), originLongitude = number(el.mapLon);
  sensorPositions = Array.from({length: count}, (_, index) => {
    const bearing = 2 * Math.PI * index / count;
    return localToGeographic(radiusM * Math.sin(bearing), radiusM * Math.cos(bearing), originLatitude, originLongitude);
  });
  renderSensorPositionList();
  drawSensorNetwork();
  if (fit) fitSensorNetwork();
}

function ensureSensorPositions() {
  const count = Math.max(1, Math.round(number(el.sensorCount)));
  if (sensorPositions.length !== count) {
    arrangeSensorPositions();
    return false;
  }
  return true;
}

function renderSensorPositionList(nodes = []) {
  const nodeByIndex = new Map(nodes.map(node => [node.index, node]));
  const list = document.getElementById("sensorPositionList");
  list.replaceChildren(...sensorPositions.map((position, index) => {
    const row = document.createElement("div");
    row.className = "sensor-position-row";
    const badge = document.createElement("span");
    badge.className = "sensor-number";
    badge.textContent = String(index + 1);
    row.append(badge);
    for (const [key, labelText] of [["latitude", "Lat"], ["longitude", "Lon"]]) {
      const label = document.createElement("label");
      label.textContent = labelText;
      const input = document.createElement("input");
      input.type = "number";
      input.step = "0.00001";
      input.value = position[key].toFixed(5);
      input.setAttribute("aria-label", `Sensor ${index + 1} ${labelText}`);
      input.addEventListener("input", () => {
        const value = Number(input.value);
        if (Number.isFinite(value)) {
          sensorPositions[index][key] = value;
          update({renderPositions: false});
        }
      });
      label.append(input);
      row.append(label);
    }
    const node = nodeByIndex.get(index);
    const result = document.createElement("div");
    result.className = "sensor-node-result";
    result.dataset.sensorResult = String(index);
    result.textContent = node ? formatSensorNodeResult(node) : "Range and Pd calculated from map";
    row.append(result);
    return row;
  }));
}

function formatSensorNodeResult(node) {
  return `${node.distanceKm.toFixed(node.distanceKm < 10 ? 2 : 1)} km · Pd ${formatPercent(node.result.pd)} · ${formatDb(node.result.margin)}`;
}

function updateSensorPositionResults(nodes) {
  for (const node of nodes) {
    const result = document.querySelector(`[data-sensor-result="${node.index}"]`);
    if (result) result.textContent = formatSensorNodeResult(node);
  }
}

function ellipsePolygon(ellipse, originLatitude, originLongitude) {
  const bearing = ellipse.orientation * Math.PI / 180;
  const majorEast = Math.sin(bearing), majorNorth = Math.cos(bearing);
  const minorEast = Math.cos(bearing), minorNorth = -Math.sin(bearing);
  return Array.from({length: 73}, (_, index) => {
    const angle = 2 * Math.PI * index / 72;
    const east = ellipse.semiMajor * Math.cos(angle) * majorEast + ellipse.semiMinor * Math.sin(angle) * minorEast;
    const north = ellipse.semiMajor * Math.cos(angle) * majorNorth + ellipse.semiMinor * Math.sin(angle) * minorNorth;
    const point = localToGeographic(east, north, originLatitude, originLongitude);
    return [point.latitude, point.longitude];
  });
}

function formatDistanceMetres(value) {
  return value >= 1000 ? `${(value / 1000).toFixed(value >= 10000 ? 0 : 1)} km` : `${value.toFixed(value >= 100 ? 0 : 1)} m`;
}

function drawSensorNetwork(network = null) {
  if (!map || !sensorNetworkLayers || !activeScenario) return;
  if (!ensureSensorPositions()) return;
  sensorNetworkLayers.clearLayers();
  geolocationEllipseLayer = null;
  const origin = [number(el.mapLat), number(el.mapLon)];
  const method = el.geoMethod.value;

  if (method === "aoa" || method === "hybrid") {
    for (const position of sensorPositions) {
      L.polyline([[position.latitude, position.longitude], origin], {
        color: "#f0c36a", weight: 1.5, opacity: 0.72, dashArray: "7 5", interactive: false
      }).addTo(sensorNetworkLayers);
    }
  }
  if ((method === "tdoa" || method === "hybrid") && sensorPositions.length >= 2) {
    const reference = sensorPositions[0];
    for (const position of sensorPositions.slice(1)) {
      L.polyline([
        [reference.latitude, reference.longitude], [position.latitude, position.longitude]
      ], {color: "#4eb3d3", weight: 1.5, opacity: 0.7, dashArray: "3 6", interactive: false})
        .addTo(sensorNetworkLayers);
    }
  }

  sensorPositions.forEach((position, index) => {
    const node = network?.nodes.find(item => item.index === index);
    const resultLabel = node ? ` · ${node.distanceKm.toFixed(2)} km · Pd ${formatPercent(node.result.pd)}` : "";
    const icon = L.divIcon({className: "sensor-map-icon", html: String(index + 1), iconSize: [25, 25]});
    const marker = L.marker([position.latitude, position.longitude], {
      icon, draggable: true, bubblingMouseEvents: false, title: `Sensor ${index + 1}`
    }).bindTooltip(index === 0 && (method === "tdoa" || method === "hybrid")
      ? `Sensor ${index + 1} · TDOA reference${resultLabel}`
      : `Sensor ${index + 1}${resultLabel}`, {className: "geo-tooltip"});
    marker.on("dragend", event => {
      const point = event.target.getLatLng();
      sensorPositions[index] = {latitude: point.lat, longitude: point.lng};
      update();
    });
    marker.addTo(sensorNetworkLayers);
  });

  const ellipse = geolocationEllipse();
  const status = document.getElementById("geoStatus");
  if (ellipse.error) {
    status.textContent = ellipse.error;
    return;
  }
  geolocationEllipseLayer = L.polygon(ellipsePolygon(ellipse, origin[0], origin[1]), {
    color: "#df77ff", weight: 2.5, fillColor: "#b65bd3", fillOpacity: 0.18
  }).bindTooltip(`${Math.round(ellipse.confidence * 100)}% idealized error ellipse`, {className: "geo-tooltip"});
  geolocationEllipseLayer.addTo(sensorNetworkLayers);
  const hybridNote = method === "hybrid" && sensorPositions.length < 3 ? " · AOA only until a third sensor is added" : "";
  status.textContent = `${Math.round(ellipse.confidence * 100)}% ellipse: ${formatDistanceMetres(ellipse.semiMajor)} × ${formatDistanceMetres(ellipse.semiMinor)}, major axis ${ellipse.orientation.toFixed(0)}°${hybridNote}`;
}

function fitSensorNetwork() {
  if (!map || !sensorNetworkLayers) return;
  const bounds = sensorNetworkLayers.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds, {padding: [35, 35], maxZoom: 14});
}

function fitErrorEllipse() {
  if (!map || !geolocationEllipseLayer) return;
  const bounds = geolocationEllipseLayer.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds, {padding: [55, 55], maxZoom: 17});
}

function coverageColor(probability) {
  if (probability >= 0.9) return "#f0c36a";
  if (probability >= 0.5) return "#79e2b8";
  return "#4eb3d3";
}

function loadCoverageGeojson(geojson, label = "coverage GeoJSON") {
  if (!map || !terrainCoverageLayers) return;
  if (geojson?.type !== "FeatureCollection" || !Array.isArray(geojson.features)) {
    throw new Error("Coverage file must be a GeoJSON FeatureCollection");
  }
  const validFeatures = geojson.features.filter(feature =>
    feature?.geometry?.type === "Polygon" &&
    feature?.properties?.kind === "terrain_probability_contour"
  );
  if (!validFeatures.length) throw new Error("No terrain_probability_contour polygons found");
  terrainCoverageLayers.clearLayers();
  const ordered = [...validFeatures].sort((a, b) => a.properties.probability - b.properties.probability);
  for (const feature of ordered) {
    const probability = Number(feature.properties.probability);
    const color = coverageColor(probability);
    L.geoJSON(feature, {
      style: {color, weight: 3, fillColor: color, fillOpacity: 0.18, dashArray: "3 3"}
    }).bindTooltip(`Terrain-aware ${(probability * 100).toFixed(0)}% contour`).addTo(terrainCoverageLayers);
  }
  const status = document.getElementById("coverageStatus");
  status.textContent = `${label}: ${validFeatures.length} terrain contour${validFeatures.length === 1 ? "" : "s"}`;
  const bounds = terrainCoverageLayers.getBounds();
  if (bounds.isValid()) {
    map.stop();
    map.fitBounds(bounds, {padding: [30, 30], maxZoom: 12, animate: false});
  }
}

async function loadDemoCoverage() {
  const demoScenario = scenarioDocument.scenarios.find(item => item.id === "pmr446_ridge_profile");
  if (demoScenario && activeScenario.id !== demoScenario.id) {
    el.scenario.value = demoScenario.id;
    setScenario(demoScenario, false);
  }
  const response = await fetch("../examples/demo_terrain_coverage.geojson");
  if (!response.ok) throw new Error(`Demo coverage request failed: ${response.status}`);
  loadCoverageGeojson(await response.json(), "Synthetic DEM example");
}

function updateMap(recenter = false, network = null) {
  if (!map || !activeScenario) return;
  const origin = [number(el.mapLat), number(el.mapLon)];
  if (!origin.every(Number.isFinite)) return;
  mapLayers.clearLayers();
  const definitions = [
    {p: 0.1, label: "10%", color: "#4eb3d3"},
    {p: 0.5, label: "50%", color: "#79e2b8"},
    {p: 0.9, label: "90%", color: "#f0c36a"}
  ];
  const results = definitions.map(item => ({...item, range: solveRange(item.p)}));
  for (const position of sensorPositions) {
    for (const item of [...results].reverse()) {
      if (item.range === null) continue;
      L.circle([position.latitude, position.longitude], {
        radius: item.range * 1000,
        color: item.color,
        weight: 1.5,
        fillColor: item.color,
        fillOpacity: 0.035,
        interactive: false
      }).addTo(mapLayers);
    }
  }
  const radioHorizon = horizonKm(number(el.emitterHeight), number(el.sensorHeight));
  for (const position of sensorPositions) {
    L.circle([position.latitude, position.longitude], {
      radius: radioHorizon * 1000,
      color: "#f0c36a",
      weight: 1.5,
      dashArray: "6 6",
      fill: false,
      interactive: false
    }).addTo(mapLayers);
  }
  const emitterLabel = catalogue.profiles.find(item => item.id === activeScenario.profile_id)?.label || activeScenario.label;
  L.circleMarker(origin, {radius: 7, color: "#ffffff", weight: 2, fillColor: "#0d4438", fillOpacity: 1})
    .bindPopup(`<strong>${emitterLabel}</strong><br>${origin[0].toFixed(4)}, ${origin[1].toFixed(4)}`)
    .addTo(mapLayers);
  const legend = document.getElementById("contourLegend");
  legend.innerHTML = results.map(item => `<span><i style="background:${item.color}"></i>Per sensor ${item.label}: ${item.range === null ? "not achievable" : `${item.range.toFixed(item.range < 10 ? 1 : 0)} km`}</span>`).join("")
    + `<span><i style="background:transparent;border:2px dashed #f0c36a"></i>Per-sensor horizon: ${radioHorizon.toFixed(1)} km</span>`;
  drawSensorNetwork(network);
  if (recenter) {
    const bounds = L.latLngBounds([origin, ...sensorPositions.map(position => [position.latitude, position.longitude])]);
    map.fitBounds(bounds, {padding: [45, 45], maxZoom: 12});
  }
}

function drawTerrain(result) {
  const svg = document.getElementById("terrainChart");
  const profile = activeScenario.propagation?.terrain_profile;
  const lossLabel = document.getElementById("terrainLoss");
  const note = document.getElementById("terrainNote");
  if (!profile) {
    svg.innerHTML = `<text x="380" y="125" text-anchor="middle" fill="#71868d" font-size="14">No terrain profile in this scenario</text>`;
    lossLabel.textContent = "No profile";
    note.textContent = "Select “PMR446 across a terrain ridge” to see the directional terrain model.";
    return;
  }
  if (!result.terrain) {
    const multiNode = sensorPositions.length > 1;
    svg.innerHTML = `<text x="380" y="125" text-anchor="middle" fill="#f0c36a" font-size="14">${multiNode ? "Shared terrain ray disabled for multi-node layout" : "Profile endpoint does not match the map-derived distance"}</text>`;
    lossLabel.textContent = "Profile inactive";
    note.textContent = multiNode
      ? "One directional elevation ray cannot represent sensors on different bearings; node-specific terrain profiles are not yet implemented."
      : `This profile ends at ${profile.at(-1).distance_km} km. Arrange the sensor at that range to apply it.`;
    return;
  }
  const width = 760, height = 260, margin = {left: 55, right: 20, top: 18, bottom: 38};
  const plotW = width - margin.left - margin.right, plotH = height - margin.top - margin.bottom;
  const maxDistance = profile.at(-1).distance_km;
  const emitterTop = profile[0].elevation_m + number(el.emitterHeight);
  const sensorTop = profile.at(-1).elevation_m + number(el.sensorHeight);
  const values = profile.map(point => point.elevation_m).concat([emitterTop, sensorTop]);
  const minElevation = Math.floor((Math.min(...values) - 10) / 10) * 10;
  const maxElevation = Math.ceil((Math.max(...values) + 10) / 10) * 10;
  const x = d => margin.left + d / maxDistance * plotW;
  const y = h => margin.top + (maxElevation - h) / (maxElevation - minElevation) * plotH;
  const terrainPath = profile.map((point, index) => `${index ? "L" : "M"}${x(point.distance_km)},${y(point.elevation_m)}`).join(" ");
  const areaPath = `${terrainPath} L${x(maxDistance)},${y(minElevation)} L${x(0)},${y(minElevation)} Z`;
  const obstacle = result.terrain;
  svg.innerHTML = `
    <line x1="${margin.left}" x2="${width - margin.right}" y1="${y(minElevation)}" y2="${y(minElevation)}" stroke="#29383e"/>
    <path d="${areaPath}" fill="#25493d" opacity=".8"/>
    <path d="${terrainPath}" fill="none" stroke="#79e2b8" stroke-width="2"/>
    <line x1="${x(0)}" y1="${y(emitterTop)}" x2="${x(maxDistance)}" y2="${y(sensorTop)}" stroke="#d8e6e2" stroke-dasharray="5 5"/>
    <line x1="${x(obstacle.distanceKm)}" x2="${x(obstacle.distanceKm)}" y1="${margin.top}" y2="${y(minElevation)}" stroke="#f0c36a" stroke-dasharray="4 4"/>
    <text x="${margin.left - 10}" y="${y(maxElevation) + 4}" text-anchor="end" fill="#71868d" font-size="11">${maxElevation} m</text>
    <text x="${margin.left - 10}" y="${y(minElevation) + 4}" text-anchor="end" fill="#71868d" font-size="11">${minElevation} m</text>
    <text x="${margin.left}" y="${height - 10}" fill="#71868d" font-size="11">0 km</text>
    <text x="${width - margin.right}" y="${height - 10}" text-anchor="end" fill="#71868d" font-size="11">${maxDistance} km</text>`;
  lossLabel.textContent = `${result.terrainLoss.toFixed(1)} dB loss`;
  note.textContent = `Dominant obstruction at ${obstacle.distanceKm.toFixed(1)} km; ${obstacle.clearance.toFixed(1)} m above the effective line of sight. Single dominant knife-edge approximation.`;
}

function update(options = {}) {
  if (!activeScenario) return;
  const renderPositions = options?.renderPositions !== false;
  const network = sensorNetworkEvaluation();
  const result = network.bestNode.result;
  el.distance.value = network.nearestNode.distanceKm.toFixed(network.nearestNode.distanceKm < 10 ? 3 : 1);
  document.getElementById("pd").textContent = formatPercent(network.probability);
  document.getElementById("margin").textContent = result.supported ? formatDb(result.margin) : "Out of band";
  document.getElementById("marginNote").textContent = result.supported
    ? (result.margin >= 0 ? "Above detection threshold" : "Below detection threshold")
    : "Receiver front end is incompatible";
  document.getElementById("overlap").textContent = formatPercent(result.overlap);
  document.getElementById("received").textContent = `${result.captured.toFixed(1)} dBm`;
  const compatibility = document.getElementById("sensorBandWarning");
  if (!currentSensorProfile) {
    compatibility.textContent = "Scenario-defined receiver: select a catalogue model to check published frequency coverage.";
    compatibility.classList.remove("incompatible");
  } else if (result.supported) {
    compatibility.textContent = `${currentSensorProfile.era} · emitter frequency is inside the published/modelled receiver range.`;
    compatibility.classList.remove("incompatible");
  } else {
    compatibility.textContent = `Out of band: ${number(el.frequency).toLocaleString()} MHz is outside this sensor's stated receiver coverage; probability is forced to zero.`;
    compatibility.classList.add("incompatible");
  }
  if (renderPositions) renderSensorPositionList(network.nodes);
  else updateSensorPositionResults(network.nodes);
  drawChart(network);
  drawTerrain(network.nearestNode.result);
  updateMap(false, network);
}

async function initialize() {
  [scenarioDocument, catalogue, sensorCatalogue] = await Promise.all([
    fetch("../examples/scenarios.json").then(response => response.json()),
    fetch("../data/emitter_profiles.json").then(response => response.json()),
    fetch("../data/sensor_profiles.json").then(response => response.json())
  ]);
  for (const scenario of scenarioDocument.scenarios) {
    const option = document.createElement("option");
    option.value = scenario.id;
    option.textContent = scenario.label;
    el.scenario.append(option);
  }
  const modelledProfileIds = new Set(scenarioDocument.scenarios.map(item => item.profile_id));
  const emitterGroups = [
    ["Civilian and dual-use", profile => !profile.class.startsWith("military_")],
    ["Military — Russia", profile => profile.id.startsWith("ru_")],
    ["Military — other", profile => profile.class.startsWith("military_") && !profile.id.startsWith("ru_")]
  ];
  for (const [label, predicate] of emitterGroups) {
    const group = document.createElement("optgroup");
    group.label = label;
    for (const profile of catalogue.profiles.filter(item => modelledProfileIds.has(item.id) && predicate(item))) {
      const option = document.createElement("option");
      option.value = profile.id;
      option.textContent = profile.label;
      group.append(option);
    }
    if (group.children.length) el.emitterProfile.append(group);
  }
  const scenarioOption = document.createElement("option");
  scenarioOption.value = "scenario_default";
  scenarioOption.textContent = "Scenario-defined receiver";
  el.sensorProfile.append(scenarioOption);
  const eras = [...new Set(sensorCatalogue.profiles.map(item => item.era))];
  for (const era of eras) {
    const group = document.createElement("optgroup");
    group.label = era;
    for (const profile of sensorCatalogue.profiles.filter(item => item.era === era)) {
      const option = document.createElement("option");
      option.value = profile.id;
      option.textContent = profile.label;
      group.append(option);
    }
    el.sensorProfile.append(group);
  }
  el.scenario.addEventListener("change", () => setScenario(scenarioDocument.scenarios.find(item => item.id === el.scenario.value)));
  el.emitterProfile.addEventListener("change", () => selectEmitterProfile(el.emitterProfile.value));
  el.sensorProfile.addEventListener("change", () => selectSensorProfile(el.sensorProfile.value));
  for (const input of ids.filter(id => !["scenario", "emitterProfile", "sensorProfile", "mapLat", "mapLon"].includes(id))) el[input].addEventListener("input", update);
  for (const input of [el.mapLat, el.mapLon]) input.addEventListener("input", update);
  document.getElementById("reset").addEventListener("click", () => setScenario(scenarioDocument.scenarios.find(item => item.id === el.scenario.value)));
  document.getElementById("loadDemoCoverage").addEventListener("click", () => {
    loadDemoCoverage().catch(error => { document.getElementById("coverageStatus").textContent = error.message; });
  });
  document.getElementById("coverageFile").addEventListener("change", event => {
    const file = event.target.files?.[0];
    if (!file) return;
    file.text().then(text => loadCoverageGeojson(JSON.parse(text), file.name))
      .catch(error => { document.getElementById("coverageStatus").textContent = error.message; });
  });
  document.getElementById("arrangeSensors").addEventListener("click", () => { arrangeSensorPositions({fit: true}); update(); });
  document.getElementById("fitNetwork").addEventListener("click", fitSensorNetwork);
  document.getElementById("fitEllipse").addEventListener("click", fitErrorEllipse);
  initializeMap();
  setScenario(scenarioDocument.scenarios[0]);
}

initialize().catch(error => {
  document.body.innerHTML = `<main><section class="card controls-card"><h1>Unable to load data</h1><p>${error.message}</p><p>Serve the repository over HTTP as described in README.md.</p></section></main>`;
});

# ELINTsim methodology and limitations

## Purpose

ELINTsim is an educational, first-order RF modelling workbench.
It is intended to make assumptions visible and testable. It is not a validated
representation of a named intelligence system, operational planning tool, or
claim about classified capabilities.

## Link budget

For each emitter-to-sensor link, the model calculates free-space path loss and
then applies explicitly entered emitter pattern, propagation, polarization,
antenna, cable, and implementation terms. If the receiver analyzes less than
the signal's occupied bandwidth, captured signal power is reduced by the
corresponding bandwidth fraction.

Thermal noise is calculated from analysis bandwidth and receiver noise figure.
The active-state probability of detection is the normal cumulative distribution
of SNR margin divided by the stated uncertainty sigma. Activity overlap,
independent looks, and independent sensors are then combined probabilistically.

These independence assumptions are convenient approximations. Shared fading,
common interference, correlated clocks, common blind intervals, or dependent
processing can make the real network less effective.

## Geography

Browser sensor distances are great-circle distances calculated from the map
coordinates. Each node receives a separate link budget. The network result is:

```text
Pd_network = 1 - product(1 - Pd_sensor_i)
```

Probability rings are single-sensor, free-space-derived contours centered on
each sensor. They are not terrain-aware coverage predictions.

## Terrain

A scenario may contain one directional elevation profile. The model applies
effective-Earth curvature and a single dominant knife-edge approximation. A
single stored ray can be applied only to a one-sensor layout at the matching
distance. Multi-node layouts require separate terrain profiles for each
bearing, which are not yet implemented in the browser.

The command-line coverage generator samples a georeferenced DEM along multiple
radials. It remains a simplified propagation model and does not include full
clutter, vegetation, buildings, atmospheric ducting, multipath, or a complete
ITU-R P.1812/P.526 implementation.

## Geolocation

AOA and TDOA uncertainty ellipses use a local linearized information matrix.
They illustrate geometry dilution and stated measurement errors. They omit
clock bias, calibration error, multipath, waveform ambiguity, target motion,
missed detections, sensor-position error, and non-Gaussian effects. The ellipse
is not an operational CEP guarantee.

## Source and confidence policy

Catalogue entries separate:

- published envelopes: directly supported by cited public sources;
- modelled defaults: assumptions needed to make a scenario runnable; and
- scenario choices: one illustrative operating point within an envelope.

Manufacturer specifications may describe export versions or maximum ratings,
not fielded configurations or typical behavior. Regulatory ceilings are not
typical transmit powers. Where exact military RF parameters are not public,
the catalogue must say so and use an appropriately low confidence label.

## Responsible use

Use the project for education, historical research, spectrum-engineering
experiments, and reproducible discussion of public information. Do not add
non-public capabilities, real operational deployments, personal transmitter
locations, or instructions intended to facilitate harm or evade lawful
monitoring.

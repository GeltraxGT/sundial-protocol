# Sundial Protocol — CONTRACT (binding)

RESEARCH TOY / simulation. Time from shadows: solar time vs clock time,
equation of time, cloudy gaps, gnomon precision; scheduling by environment,
not clocks.

## Slices
- A (core, clone -a): `sundial/` package, Python stdlib, deterministic seeded
  simulation. Policies: `sundial` (shadow-derived solar time, equation-of-time
  correction, interpolation across cloudy gaps), `sundial_raw` (no EoT
  correction ablation), `ntp` (network clock sync model), `clock` (free-running
  local clock with drift). API: `run_simulation(policy, scenario, seed=...) -> dict`
  JSON-serialisable: mean_abs_error_min, p95_abs_error_min, max_abs_error_min,
  schedule_miss_rate (jobs fired >5 min off target), availability (fraction of
  time a usable reading exists), readings, corrections. Identical seeded
  environment/demand trace across policies.
  Scenarios: clear, cloudy, overcast_week, clock_drift, ntp_outage,
  high_latitude_winter, equation_of_time_peak. Solar model: hour angle from
  time of day + seasonal declination/EoT approximation (state formulae),
  shadow angle -> inferred solar time, gnomon angular noise, cloud cover
  process blocking readings. Tests tests/test_core.py.
- B (spec/bench/cli, clone -b): SPEC.md (RFC-style, explicitly not IETF:
  solar vs mean time, EoT, gnomon geometry, cloudy-gap interpolation,
  scheduling semantics, abuse: shadow spoofing/artificial light, latitude
  lying, cloud DoS; honest limits), bench/bench.py writing bench/results.json
  (refuse exit 2 without core), bin/sundial CLI demo|bench|sim exit 0/2/1.
  Tests tests/test_cli.py.
- C (demo, clone -c): web/index.html + web/sundial.js + web/style.css, zero
  external resources, animated sundial shadow across a day, cloud cover,
  policy/scenario toggles, counters in words, simulation label, keyboard +
  reduced-motion. Root index.html redirects to web/.

## Rules
Python stdlib only. Identical seeded traces. Honest losses in README
(integration). No backdating, no credentials, GeltraxGT only.

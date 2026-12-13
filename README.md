# Sundial Protocol

**Time from shadows — scheduling by environment, not clocks.**
Crazy slate 10 research toy / simulation. Not a time standard, not a
replacement for NTP, and not measured against a real sundial.

**Live demo:** https://geltraxgt.github.io/sundial-protocol/
**Spec:** [SPEC.md](SPEC.md) · **Contract:** [CONTRACT.md](CONTRACT.md)

![Demo](docs/screenshots/demo.png)
![Shadow sweeping the dial](docs/screenshots/sundial.gif)
![Cloudy gaps](docs/screenshots/cloudy.png)

## Idea

A scheduler that reads the sun instead of a clock. The gnomon's shadow gives
apparent solar time; the equation of time (up to about ±16 minutes through
the year) converts it to mean clock time; cloudy gaps and night are bridged
by a drifting holdover oscillator that shadow fixes keep correcting. Four
policies run on identical seeded traces: `sundial` (EoT-corrected),
`sundial_raw` (no EoT correction — the ablation), `ntp` (6-hourly network
sync model), `clock` (free-running, drifts, never corrected).

## Benchmark (real run, `bench/results.json`, 4 policies × 7 scenarios × 5 seeds)

Mean absolute error (minutes) / schedule miss rate / reading availability:

| scenario | sundial | sundial_raw | ntp | clock |
|---|---:|---:|---:|---:|
| clear | 0.55 / 0.000 / 0.602 | 2.02 / 0.000 / 0.602 | **0.05 / 0.000 / 1.000** | 7.68 / 0.978 / 1.000 |
| cloudy | 0.80 / 0.007 / 0.401 | 2.13 / 0.007 / 0.401 | **0.05 / 0.000 / 1.000** | 6.20 / 0.793 / 1.000 |
| overcast_week | 2.24 / 0.252 / 0.016 | 3.08 / 0.252 / 0.016 | **0.05 / 0.000 / 1.000** | 6.89 / 0.830 / 1.000 |
| clock_drift | 1.20 / 0.000 / 0.603 | 2.33 / 0.000 / 0.603 | **0.53 / 0.000 / 1.000** | 14.25 / 0.793 / 1.000 |
| ntp_outage | **0.42 / 0.000 / 0.603** | 2.22 / 0.000 / 0.603 | 6.03 / 0.593 / 0.036 | 7.36 / 0.541 / 1.000 |
| high_latitude_winter | 1.05 / 0.000 / 0.120 | 1.32 / 0.000 / 0.120 | **0.06 / 0.000 / 1.000** | 7.14 / 0.859 / 1.000 |
| equation_of_time_peak | 0.49 / 0.000 / 0.402 | 16.58 / 1.000 / 0.402 | **0.06 / 0.000 / 1.000** | 7.16 / 0.778 / 1.000 |

## Honest reading

- **NTP wins almost everywhere, and it is not close** — 0.05 min mean error at
  full availability whenever the network is up. That is why clocks won.
- The sundial's one regime is **network outage**: 0.42 min and zero missed
  jobs while NTP degrades to 6.03 min / 59% missed. The sky is a slow,
  weather-dependent, but infrastructure-free time source.
- **Equation-of-time correction is load-bearing**: without it, error at EoT
  peak is 16.58 min and every job misses. A raw shadow is not clock time.
- Availability is the sundial's tax: readings exist only ~60% of ticks even
  when clear (night), 40% cloudy, **1.6% in an overcast week** (miss rate
  0.252) and 12% in high-latitude winter. Holdover interpolation keeps error
  bounded, but it is coasting on the same drifting oscillator as `clock`.
- The free-running clock misses most jobs in every scenario — initial offset
  plus drift is fatal at a 5-minute tolerance, which is the honest baseline
  the shadow fixes are rescuing.

## Run it

```sh
./bin/sundial demo
./bin/sundial bench   # writes bench/results.json
./bin/sundial sim sundial cloudy
python3 -m unittest discover -s tests
```

## Honest limits

Simulation with invented constants: AR(1) cloud process, gnomon noise and
misalignment, oscillator drift, NTP sync quality — none fitted to a real
instrument or network. Solar formulae are standard approximations (Cooper
declination, EoT series), stated in `sundial/solar.py` and SPEC.md. No
longitude/time-zone handling beyond the model, no refraction, no real
shadow measured. The demo mirrors the model in-browser; the Python benchmark
is authoritative. Abuse (artificial light/shadow spoofing, latitude lying,
cloud denial-of-service) is discussed in SPEC.md, not defended.

Future work: longitude-aware dials, penumbra-limited precision model,
solar-native scheduling targets (fire at solar noon, not 12:00), second
implementation against SPEC.md.

MIT licensed. GeltraxGT only; no backdating, no credentials.

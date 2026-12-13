# Sundial Protocol — Specification

```text
Independent research specification                     Sundial Protocol
Category: Research toy / simulation                    December 2026
```

## Status of this document

This document is written in an RFC-like style for readability only. It is
**explicitly not an IETF document**: it has not been submitted to, reviewed
by, or published by the IETF, it has no RFC number, and it claims no IETF
consensus, endorsement, or standardisation status. The key words "MUST",
"MUST NOT", "SHOULD", and "MAY" below describe what an implementation of
*this toy* needs to do to be comparable with the simulation in this
repository; they impose no obligation on anyone else.

Sundial Protocol is a research toy and simulation. It asks a deliberately
bad question seriously: what if a computer got the time of day from a
shadow instead of from a clock? Nothing here is a proposal to replace
clocks, NTP, or any real timekeeping system. Section 12 explains why
clocks and NTP won, and this specification agrees with that outcome.

## Abstract

A sundial measures apparent solar time: where the Sun actually is in the
local sky. Civil clocks measure mean time: a smoothed, uniform fiction
that ignores the Sun's seasonal wobble. The difference between the two is
the equation of time, up to about ±16 minutes over a year. This
specification defines how a shadow reading is turned into an estimate of
mean time (gnomon geometry, equation-of-time correction, longitude and
latitude handling), how scheduling behaves when clouds remove the signal
(causal interpolation/prediction across gaps, with growing uncertainty
and a staleness bound), how policies are measured against each other on
identical seeded traces, and how the scheme can be attacked (shadow
spoofing, artificial light, latitude lying, cloud denial of service).
Honest limits are stated throughout: night, winter, high latitude, and
weather are not edge cases for this protocol; they are most of the time.

## 1. Terminology

- **Apparent solar time**: time told by the Sun's actual position; solar
  noon is when the Sun crosses the local meridian.
- **Mean solar time**: apparent solar time smoothed over the year so that
  every day is the same length. Local mean time is tied to longitude.
- **Civil / clock time**: mean time at a time-zone meridian, plus
  political adjustments (daylight saving, zone changes). The simulation's
  "true time" is a mean-time reference; a real deployment would also have
  to apply zone and DST rules, which are politics, not astronomy.
- **Equation of time (EoT)**: apparent solar time minus mean solar time
  (sign conventions vary; Section 4 fixes one).
- **Gnomon**: the part of a sundial that casts the shadow. The shadow's
  edge (for a triangular gnomon, the style) is what is read.
- **Reading**: one observation of the shadow, with its inferred time and
  an uncertainty.
- **Gap**: an interval with no usable reading (cloud, night, obstruction).
- **Policy**: a strategy for maintaining a time estimate and firing
  scheduled jobs: `sundial`, `sundial_raw`, `ntp`, or `clock` (Section 8).
- **Schedule miss**: a job fired more than 5 minutes from its target time.

## 2. Solar time versus mean time

The Earth rotates at a nearly constant rate, but the Sun's apparent motion
across the sky is not uniform, for two reasons:

1. The Earth's orbit is elliptical, so its orbital speed varies through
   the year (Kepler's second law); the Sun appears to move faster near
   perihelion in early January.
2. The Earth's axis is tilted ~23.44° to its orbital plane, so the Sun's
   apparent motion along the ecliptic projects unevenly onto the
   equatorial plane in which hour angle is measured.

A sundial therefore disagrees with a perfect clock by an amount that
varies smoothly through the year. This is not measurement error; the
sundial is faithfully reporting a different quantity. Any sundial-based
clock that wants to agree with civil time MUST correct for the equation
of time (Section 4) and for longitude within the time zone (Section 5).
The `sundial_raw` policy exists as an ablation: it skips the EoT
correction so the benchmark can price that omission (errors up to roughly
a quarter of an hour, seasonally).

Mean time also differs from solar time in a second, simpler way: solar
noon happens at different clock times at different longitudes. Four
minutes of time correspond to one degree of longitude. A site 7.5°
west of its zone meridian sees solar noon at about 12:30 mean time,
before any EoT correction.

## 3. Solar position model

The simulation uses closed-form approximations, stated here so results
can be reproduced and their error budget understood. These are
approximations, good to roughly a minute of time, not ephemeris-grade
astronomy:

- Day angle: `gamma = 2*pi*(day_of_year - 1)/365`.
- Solar declination (Cooper's approximation):
  `delta = 23.44° * sin(2*pi*(284 + day_of_year)/365)`.
- Hour angle `H`: zero at apparent solar noon, increasing 15° per hour
  (0.25° per minute of time), negative in the morning.
- Solar altitude `a` at latitude `phi`:
  `sin(a) = sin(phi) sin(delta) + cos(phi) cos(delta) cos(H)`.
  A reading is physically possible only when `a > 0` (Sun above the
  horizon) and, practically, only when `a` is large enough that the
  shadow is short and sharp enough to read; low Sun means long, fuzzy,
  easily obstructed shadows.

Implementations MAY use a more precise solar model, but a benchmark run
MUST state which model it used, because model error and policy error are
otherwise indistinguishable.

## 4. Equation of time

This specification fixes the sign convention:

```text
EoT = apparent solar time - mean solar time
mean solar time = apparent solar time - EoT
```

A common approximation (in minutes) is:

```text
B   = 2*pi*(day_of_year - 81)/364
EoT = 9.87 sin(2B) - 7.53 cos(B) - 1.5 sin(B)
```

This gives the familiar analemma extremes: about −14 minutes in
mid-February (sundial slow; solar noon after clock noon) and about
+16 minutes in early November (sundial fast). The `equation_of_time_peak`
scenario exists to measure policies near these extremes, where
`sundial_raw` should lose by roughly the full EoT amount and `sundial`
should not. If it does not, that is a finding about the correction, and
it MUST be reported as measured, not explained away.

The EoT correction requires knowing the date. A pure shadow gives time
of day, not day of year (declination gives a weak, ambiguous seasonal
signal: the same declination occurs twice a year). A real sundial clock
therefore needs a calendar from somewhere — which, in practice, means it
already has a clock. The simulation grants the policy the date; that
grant is a stated idealisation, not a solved problem.

## 5. Gnomon geometry

For a horizontal sundial at latitude `phi`, the hour lines are laid out
by the angle `theta` of the shadow of a style inclined at angle `phi` to
the horizontal, pointing at the celestial pole:

```text
tan(theta) = sin(phi) * tan(H)
```

where `H` is the hour angle. Inverting a measured shadow angle gives an
inferred hour angle, hence apparent solar time:

```text
H = atan( tan(theta) / sin(phi) )
apparent solar time = 12:00 + H / 15° per hour
```

Consequences that implementations MUST handle rather than hide:

- **Latitude sensitivity.** The `sin(phi)` factor means hour lines crowd
  together near the equator (`phi → 0`: a horizontal dial barely works)
  and the geometry is tuned to one latitude. A dial built or calibrated
  for the wrong latitude reads systematically wrong, by an amount that
  varies through the day. This is the physical basis of the
  latitude-lying attack (Section 10).
- **Angular noise becomes time noise.** A gnomon/shadow angular error of
  `e` degrees maps to roughly `4*e / sin(phi)` minutes of time error
  near noon, worse when the shadow moves slowly. One degree of shadow
  error is about four minutes of time at mid-latitudes: sundials are
  intrinsically minute-scale instruments, and no amount of protocol
  cleverness changes the geometry.
- **Shadow sharpness.** The Sun is not a point (angular diameter ~0.53°),
  so shadow edges have a penumbra. Edge-finding has a floor of a few
  tenths of a degree, i.e. of order a minute of time, before weather,
  dirt, vibration, or a bird sitting on the gnomon.
- **Longitude correction.** Mean time at the site differs from zone time
  by 4 minutes per degree from the zone meridian; the estimate MUST
  state which meridian it reports.
- **Morning/afternoon ambiguity is resolved by the shadow itself**
  (west versus east), but near noon, and at high latitude in summer when
  the Sun can be up at midnight, naive angle-to-time inversion wraps.
  Implementations MUST define behaviour at the wrap rather than emit a
  time 12 hours off.

A reading SHOULD be represented as at least: shadow angle, inferred
apparent solar time, corrections applied (EoT, longitude), resulting
mean-time estimate, an uncertainty in minutes, and a quality flag
(clear / degraded / interpolated). A bare timestamp with no uncertainty
is non-conformant with the spirit of this specification: the honest
output of a sundial is an interval, not an instant.

## 6. Cloudy gaps and interpolation

Cloud cover is the normal failure mode, not an exception. When cloud
blocks the Sun there is no shadow and therefore no reading; the policy
must coast. Rules:

1. **Causality.** Scheduling decisions may only use readings from the
   past. Interpolating *between* a reading before a gap and a reading
   after it is legitimate for retrospective analysis (e.g. reconstructing
   when something happened) but MUST NOT be used to claim a job was fired
   on time: at fire time, the future reading did not exist. Benchmarks
   MUST keep these two uses separate.
2. **Coasting model.** During a gap the estimate advances at the nominal
   rate (the shadow *would* move 15°/hour) from the last reading, i.e.
   the policy free-runs like the `clock` policy but anchored to its last
   solar fix. If a local oscillator model is available, its known drift
   SHOULD be applied.
3. **Uncertainty growth.** The reported uncertainty MUST grow during a
   gap — at minimum with the drift bound of the coasting model times gap
   length, plus the uncertainty of the anchoring reading. A policy that
   reports the same confidence after a week of overcast as in clear sun
   is lying, and the `overcast_week` scenario exists to catch it.
4. **Staleness bound.** Each deployment defines a maximum gap after which
   the estimate is declared *unavailable* rather than merely uncertain.
   Availability (fraction of time a usable reading/estimate exists) is a
   headline metric precisely so that a policy cannot win on accuracy by
   silently giving up, or win on availability by guessing.
5. **Reacquisition.** When the Sun returns, the new reading may disagree
   with the coasted estimate. The policy MUST define whether it steps,
   slews, or blends, and MUST NOT move its reported time backwards in a
   way that re-fires jobs (Section 7). Large steps are evidence about
   drift or spoofing and SHOULD be logged, not silently absorbed.
6. **Night is a gap.** Every night is a scheduled, hours-long outage;
   high-latitude winter (`high_latitude_winter`) is a gap with a brief
   interruption. Any availability claim MUST state whether night counts.

## 7. Scheduling semantics

Jobs are specified by a target time and a tolerance. Semantics:

- A job fires when the policy's estimate reaches the target, subject to
  the monotonicity rule below. The *true* fire error (against the
  simulation's mean-time reference) is what is scored; the policy does
  not get to grade itself by its own estimate.
- **Miss threshold.** A job fired more than 5 minutes from its target
  (early or late) is a schedule miss. The miss rate is reported
  separately from mean error because scheduling cares about tails.
- **Monotonicity / no double-fire.** Reported time used for scheduling
  MUST be non-decreasing. If a correction would move it backwards, jobs
  already fired MUST NOT fire again, and pending jobs MUST NOT be
  skipped because their target was "passed" twice.
- **Unavailable estimate.** If the estimate is past its staleness bound
  at a job's target, the policy MUST choose and document one behaviour:
  fire on the coasted estimate anyway (risking a miss), fire late on
  reacquisition, or drop the job (counted as a miss). Quietly not
  counting such jobs is prohibited by the measurement rules.
- **Solar-native scheduling.** A job MAY be specified in apparent solar
  time ("at solar noon", "one hour after sunrise") rather than mean
  time. This is the one place the sundial is arguably *right* and the
  clock is the approximation — agriculture, prayer times, and
  photography already schedule this way. Benchmarks MUST state which
  time scale each job's target is expressed in; mixing scales without
  labelling invalidates the comparison.

## 8. Policies under test

- `sundial` — shadow-derived apparent solar time, EoT and longitude
  correction applied, coasting/interpolation across cloudy gaps per
  Section 6.
- `sundial_raw` — ablation: identical, but no EoT correction. Exists to
  price the correction.
- `ntp` — network clock synchronisation model: periodic sync to a
  reference with network jitter; free-runs with drift between syncs;
  degrades during `ntp_outage`. This is a model of NTP's shape, not NTP
  itself (real NTP is far better than any toy model, which is part of
  the point).
- `clock` — free-running local clock with drift, never corrected. The
  baseline that shows how much any correction scheme is worth.

## 9. Measurement rules

- **Identical traces.** All policies in a comparison MUST face the
  identical seeded environment and demand trace: same cloud process,
  same job targets, same drift realisation where applicable. A policy
  MUST NOT get luckier weather.
- **Seeds.** Results MUST state the seeds used. Single-seed results are
  anecdotes; the benchmark runs multiple seeds per policy/scenario pair
  and reports aggregates alongside per-run values.
- **Metrics.** Per run: `mean_abs_error_min`, `p95_abs_error_min`,
  `max_abs_error_min` (error of the estimate against true mean time),
  `schedule_miss_rate` (fraction of jobs fired >5 min off target),
  `availability` (fraction of time a usable reading/estimate exists),
  `readings` (usable shadow readings taken, or syncs for `ntp`), and
  `corrections` (times the estimate was corrected/stepped).
- **No fabricated results.** `bench/results.json` MUST be produced by
  actually running the core simulation. If the core is absent, the
  benchmark refuses (exit 2) and writes nothing. Hand-written or
  illustrative numbers MUST be labelled as such and MUST NOT be placed
  in `results.json`.
- **Honest losses.** Where `ntp` or `clock` beat `sundial` — expected in
  most scenarios, by orders of magnitude — that is the result and it is
  reported as-is. The interesting questions are *by how much*, *where
  the sundial degrades gracefully*, and *what the ablations cost*, not
  whether the sundial wins.

## 10. Abuse and security considerations

A sundial has no authentication. Its input is light, and light is easy
to fake. Threats, in increasing order of embarrassment:

- **Shadow spoofing / artificial light.** A lamp, a mirror, a projector,
  or a hand held over the dial can cast a shadow at any angle, hence
  assert any time of day. There is no cryptographic fix: the sensor
  measures photons, not provenance. Mitigations are heuristic only —
  check shadow sharpness/penumbra (a nearby lamp gives a divergent,
  differently-blurred shadow), check consistency of shadow length with
  claimed time and season, check rate of change (the real shadow moves
  0.25°/minute and cannot jump), and cross-check multiple gnomons.
  A determined attacker with a collimated light source wins. Any system
  that schedules something security-relevant from a shadow is broken by
  design; this specification says so plainly.
- **Latitude lying.** The inversion in Section 5 depends on the assumed
  latitude. A device (or a peer reporting readings) that claims the
  wrong latitude — or is simply installed somewhere other than where it
  was calibrated — produces systematically wrong times that still look
  plausible. Peers MUST NOT accept another node's solar time without
  also scrutinising its claimed location, and location claims from an
  untrusted node are just claims. The same applies to longitude, which
  shifts the estimate by 4 minutes per degree with no visible symptom.
- **Cloud denial of service.** The attacker does not need to fake
  anything; they only need the sky to be covered, or to cover the dial
  (a cloth, a building's new shadow, dust on the sensor). Availability
  collapses to the coasting model, and after the staleness bound the
  service is down. Weather does this for free, which is the deeper
  problem: the DoS is indistinguishable from Tuesday in November.
  Defences are limited to graceful degradation (Section 6), diverse
  sensors, and not depending on the sundial for anything that matters.
- **Replay and delay.** A recorded shadow (video of a dial) replayed to
  a camera-based reader asserts yesterday's time with perfect internal
  consistency. Rate-of-change and date-consistency checks (declination,
  EoT, shadow length for the claimed date) raise the bar; they do not
  close the hole.
- **Step attacks.** Even a brief spoof can step the estimate; if the
  step is absorbed silently, scheduled jobs fire early/late or twice.
  Hence the logging and monotonicity rules in Sections 6–7: bound the
  maximum plausible correction rate (the Sun does not hurry), and treat
  larger jumps as faults, not corrections.

The summary is short: solar time is a public, unauthenticated,
easily-occluded signal. It is suitable for telling roughly what time it
is outdoors. It is not suitable as a root of trust for anything.

## 11. Honest limits

- **Night.** Roughly half of all time has no signal at all. A sundial
  clock is, at best, a daytime correction source for a clock that must
  exist anyway.
- **Weather and season.** Overcast weeks and high-latitude winters reduce
  availability toward zero exactly when the coasting model has longest
  to drift.
- **Precision floor.** Penumbra, geometry, and angular noise put a floor
  of order a minute on a good reading; typical readings will be worse.
  Millisecond or even second-level agreement with civil time is not
  achievable, and sub-minute claims should be treated as modelling
  artefacts.
- **It needs a clock anyway.** Date (for EoT), time zone, DST, night
  coasting, and gap coasting all require calendar/clock state from
  elsewhere. The sundial can discipline a clock; it cannot replace one.
- **One place.** A reading is valid at one latitude/longitude. There is
  no global solar time to synchronise to; two correct sundials in
  different places correctly disagree.
- **Simulation limits.** The core is a seeded simulation with
  approximate solar formulae (Section 3), a stylised cloud process, and
  a stylised NTP model. Results rank policies *inside the model*; they
  are not measurements of real sundials or real NTP.

## 12. Why clocks and NTP won

Mechanical clocks won because they work at night, indoors, in winter, and
in London. They turned time from a local, weather-dependent observation
into a portable, uniform commodity — mean time — that railways,
factories, and eventually computers could coordinate on. The equation of
time, longitude corrections, and time zones are the fossil record of
that transition: civil time is solar time with everything inconvenient
averaged, zoned, and legislated away.

NTP then won the computer era because it distributes that uniform time
over the network that computers already have, to millisecond accuracy or
better, with authentication options, redundancy, and decades of
operational hardening. Against that, a shadow offers minute-scale
accuracy, ~50% duty cycle before weather, no authentication, and a
location-specific answer. The sundial's remaining virtues are real but
niche: it needs no power and no network, it cannot be jammed remotely
(only occluded locally), it directly answers solar-native questions
("when is solar noon here?"), and it is a beautiful instrument. This
protocol is an exploration of those niches and of the size of the gap —
not a challenge to the incumbent.

## 13. Scenarios

The benchmark runs every policy against every scenario on identical
seeded traces:

- `clear` — clear sky; the sundial's best case.
- `cloudy` — intermittent cloud; gaps of minutes to hours.
- `overcast_week` — prolonged overcast; coasting and staleness dominate.
- `clock_drift` — elevated local oscillator drift; prices correction.
- `ntp_outage` — network sync unavailable for an extended period.
- `high_latitude_winter` — short days, low Sun; availability collapses.
- `equation_of_time_peak` — dates near an EoT extreme; prices the
  correction that `sundial_raw` omits.

## 14. References (informative)

- Standard treatments of the equation of time, solar declination, and
  sundial hour-line geometry in any astronomy or horology text; the
  approximations in Sections 3–4 are the widely used closed forms.
- RFC 5905, Network Time Protocol Version 4 — the real protocol this toy
  is not competing with. (Cited for contrast; this document is not an
  RFC and is not part of the RFC series.)
- `CONTRACT.md` in this repository — the binding slice contract for the
  simulation, benchmark, CLI, and demo.

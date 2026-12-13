"""Deterministic seeded simulation core for the Sundial Protocol.

Model
-----
Seven simulated days starting at local mean noon, sampled every 10 minutes
(1008 ticks).  Every policy starts with the same initial clock offset and
the same free-running local oscillator (same signed drift rate); policies
differ only in how -- and whether -- they correct that oscillator:

``sundial``
    Shadow-derived apparent solar time, converted to mean time with the
    equation-of-time correction.  A reading needs the sun above 2 degrees
    and cloud cover at or below the usable threshold.  Between readings
    (night, cloud) the estimate propagates on the drifting holdover
    oscillator -- that gap propagation is the "interpolation across cloudy
    gaps": the last shadow fix is carried forward, accumulating drift
    until the next fix.  Fixes are fused with a Kalman-style gain weighted
    by altitude-dependent gnomon noise, so a soft near-horizon shadow
    barely moves a confident estimate but rescues a stale one.
``sundial_raw``
    Ablation: identical, but no equation-of-time correction, so the
    estimate carries the full EoT bias (up to ~16 minutes).
``ntp``
    Network clock sync every 6 hours when the network is up; sync noise
    sigma is 0.02 min (1.2 s).  Between syncs the same oscillator drifts.
``clock``
    Free-running local clock: never corrected.

Identical traces: the environment/demand trace (cloud-cover process,
gnomon noise draws, NTP noise draws, initial offset, drift sign, job
targets) is generated from ``(scenario, seed)`` only -- never from the
policy -- so all four policies face exactly the same week.  Each result
carries ``trace_hash`` (SHA-256 of the trace) so callers can prove it.

Cloud cover is an AR(1) latent process mapped through a logistic to
[0, 1]: ``x[t+1] = rho*x[t] + sqrt(1-rho^2)*N(0,1)`` with ``rho = 0.92``
per 10-minute tick (weather persists for hours), centred on the
scenario's mean cover.

Jobs are scheduled at 09:00, 12:00, 15:00 and 18:00 mean time each day
(27 jobs in the window).  A job fires when the policy's estimated time
crosses its target; it is a schedule miss if it fires more than 5 minutes
from the target in true time.

``availability`` is the fraction of ticks at which a usable external
reading exists for that policy: sun up + clear enough for the sundial
policies, network up for ``ntp``, and 1.0 for ``clock`` (it always shows
*something* -- availability is not accuracy).

Honest expectations: NTP wins easily in clear conditions; the sundial
only wins when the network is gone or the clock drifts badly, and it
loses badly on availability at night, under cloud and in high-latitude
winter.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass

from .solar import (
    equation_of_time_minutes,
    gnomon_noise_sigma_deg,
    hour_angle_deg,
    inferred_apparent_solar_time_hours,
    shadow_angle_deg,
    solar_altitude_deg,
    solar_declination_deg,
)

POLICIES = ("sundial", "sundial_raw", "ntp", "clock")

STEP_MIN = 10
DURATION_DAYS = 7
TICKS = DURATION_DAYS * 24 * 60 // STEP_MIN  # 1008
START_MINUTE_OF_DAY = 12 * 60  # local mean noon
MIN_USABLE_ALTITUDE_DEG = 2.0
MAX_USABLE_CLOUD = 0.65
NTP_SYNC_INTERVAL_TICKS = 36  # every 6 hours
NTP_NOISE_SIGMA_MIN = 0.02
SCHEDULE_MISS_THRESHOLD_MIN = 5.0
JOB_MINUTES_OF_DAY = (9 * 60, 12 * 60, 15 * 60, 18 * 60)
CLOUD_RHO = 0.92


@dataclass(frozen=True)
class Scenario:
    start_day_of_year: int
    latitude_deg: float
    mean_cloud_cover: float
    drift_ppm_magnitude: float
    ntp_outage_start_tick: int | None = None  # network down from here to the end


SCENARIOS: dict[str, Scenario] = {
    # Long summer day, almost no cloud: the sundial's best case.
    "clear": Scenario(start_day_of_year=172, latitude_deg=40.0,
                      mean_cloud_cover=0.05, drift_ppm_magnitude=300.0),
    "cloudy": Scenario(start_day_of_year=172, latitude_deg=40.0,
                       mean_cloud_cover=0.55, drift_ppm_magnitude=300.0),
    "overcast_week": Scenario(start_day_of_year=172, latitude_deg=40.0,
                              mean_cloud_cover=0.93, drift_ppm_magnitude=300.0),
    # Clear sky, but a bad oscillator: 3000 ppm = 4.32 min/day of drift.
    "clock_drift": Scenario(start_day_of_year=172, latitude_deg=40.0,
                            mean_cloud_cover=0.05, drift_ppm_magnitude=3000.0),
    # Network dies 6 hours in and never returns; 1200 ppm drift.
    "ntp_outage": Scenario(start_day_of_year=172, latitude_deg=40.0,
                           mean_cloud_cover=0.10, drift_ppm_magnitude=1200.0,
                           ntp_outage_start_tick=36),
    # 62N at the winter solstice: ~4.5 h of daylight, sun never above ~4.6 deg.
    "high_latitude_winter": Scenario(start_day_of_year=355, latitude_deg=62.0,
                                     mean_cloud_cover=0.45, drift_ppm_magnitude=300.0),
    # Early November: equation of time near its +16.4 min peak.
    "equation_of_time_peak": Scenario(start_day_of_year=307, latitude_deg=40.0,
                                      mean_cloud_cover=0.10, drift_ppm_magnitude=300.0),
}


@dataclass(frozen=True)
class Trace:
    """The policy-independent environment/demand trace for one week."""

    cloud_cover: tuple[float, ...]
    gnomon_noise_z: tuple[float, ...]   # standard-normal draws, scaled by sigma(alt)
    gnomon_bias_deg: float              # fixed dial misalignment, same all week
    ntp_noise_z: tuple[float, ...]
    initial_offset_min: float
    drift_ppm: float                    # signed
    job_targets_min: tuple[float, ...]  # absolute minutes from simulation start
    trace_hash: str


def _job_targets() -> tuple[float, ...]:
    targets = []
    for day in range(DURATION_DAYS + 1):
        for minute in JOB_MINUTES_OF_DAY:
            # Absolute minute from start (start = noon on day 0).
            t = day * 1440 + minute - START_MINUTE_OF_DAY
            if 0 < t < DURATION_DAYS * 1440:
                targets.append(float(t))
    return tuple(sorted(targets))


def generate_trace(scenario: str, seed: int = 42) -> Trace:
    """Build the seeded trace.  Depends on scenario and seed only, never policy."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}; expected one of {sorted(SCENARIOS)}")
    params = SCENARIOS[scenario]
    rng = random.Random(f"sundial-protocol:{scenario}:{seed}")

    # AR(1) cloud process through a logistic centred on the scenario mean.
    centre = math.log(params.mean_cloud_cover / (1.0 - params.mean_cloud_cover))
    latent = rng.gauss(0.0, 1.0)
    cloud = []
    innovation_sd = math.sqrt(1.0 - CLOUD_RHO ** 2)
    for _ in range(TICKS):
        latent = CLOUD_RHO * latent + innovation_sd * rng.gauss(0.0, 1.0)
        cloud.append(1.0 / (1.0 + math.exp(-(centre + 1.1 * latent))))

    gnomon_z = tuple(rng.gauss(0.0, 1.0) for _ in range(TICKS))
    ntp_z = tuple(rng.gauss(0.0, 1.0) for _ in range(TICKS))
    # A clock that starts 5-9 minutes off, sign unknown; same for every policy.
    initial_offset = rng.choice((-1.0, 1.0)) * rng.uniform(5.0, 9.0)
    drift_ppm = rng.choice((-1.0, 1.0)) * params.drift_ppm_magnitude
    gnomon_bias_deg = rng.gauss(0.0, 0.15)  # ~0.6 min of time, 1 sigma
    jobs = _job_targets()

    payload = json.dumps(
        {
            "scenario": scenario,
            "seed": seed,
            "cloud": [round(c, 6) for c in cloud],
            "gnomon_z": [round(z, 6) for z in gnomon_z],
            "ntp_z": [round(z, 6) for z in ntp_z],
            "initial_offset_min": round(initial_offset, 6),
            "drift_ppm": drift_ppm,
            "gnomon_bias_deg": round(gnomon_bias_deg, 6),
            "jobs": jobs,
        },
        sort_keys=True,
    )
    return Trace(
        cloud_cover=tuple(cloud),
        gnomon_noise_z=gnomon_z,
        ntp_noise_z=ntp_z,
        initial_offset_min=initial_offset,
        drift_ppm=drift_ppm,
        gnomon_bias_deg=gnomon_bias_deg,
        job_targets_min=jobs,
        trace_hash=hashlib.sha256(payload.encode()).hexdigest(),
    )


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = q * (len(sorted_values) - 1)
    low = int(math.floor(rank))
    high = min(low + 1, len(sorted_values) - 1)
    frac = rank - low
    return sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac


def run_simulation(policy: str, scenario: str, seed: int = 42) -> dict:
    """Run one policy against one scenario's seeded week.

    Returns a JSON-serialisable dict with mean/p95/max absolute error in
    minutes, schedule miss rate, availability, readings and corrections,
    plus diagnostics (trace hash, job counts, final signed error, drift).
    """
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}; expected one of {list(POLICIES)}")
    trace = generate_trace(scenario, seed)  # raises on unknown scenario
    params = SCENARIOS[scenario]
    drift_rate = trace.drift_ppm * 1e-6  # fractional rate error of the oscillator

    estimate_min = trace.initial_offset_min  # estimated absolute time, true t=0
    # Sundial estimator uncertainty (variance, min^2).  Starts large (the
    # initial offset is unknown), shrinks with each shadow fix weighted by
    # its altitude-dependent noise, and grows during cloudy/night gaps --
    # a Kalman-style gain so one soft sunset shadow cannot poison the night.
    estimate_var = 64.0
    errors: list[float] = []
    readings = 0
    corrections = 0
    usable_ticks = 0
    daylight_ticks = 0
    missed_jobs = 0
    next_job = 0
    jobs = trace.job_targets_min

    def fire_due(fire_true_min: float) -> None:
        nonlocal missed_jobs, next_job
        if abs(fire_true_min - jobs[next_job]) > SCHEDULE_MISS_THRESHOLD_MIN:
            missed_jobs += 1
        next_job += 1

    for tick in range(TICKS):
        true_min = tick * STEP_MIN
        if tick > 0:
            estimate_min += STEP_MIN * (1.0 + drift_rate)
            estimate_var += 0.01  # holdover drift uncertainty per tick
            # Jobs crossed while the estimate propagated (before any
            # correction at this tick) fire at the interpolated crossing
            # instant, not at tick granularity.
            while next_job < len(jobs) and estimate_min >= jobs[next_job]:
                crossing_true = true_min + (jobs[next_job] - estimate_min) / (1.0 + drift_rate)
                fire_due(crossing_true)

        minute_of_day = (START_MINUTE_OF_DAY + true_min) % 1440
        day_of_year = params.start_day_of_year + (START_MINUTE_OF_DAY + true_min) // 1440
        eot = equation_of_time_minutes(day_of_year)
        declination = solar_declination_deg(day_of_year)
        apparent_hours = (minute_of_day + eot) / 60.0
        hour_angle = hour_angle_deg(apparent_hours)
        altitude = solar_altitude_deg(params.latitude_deg, declination, hour_angle)
        if altitude > 0.0:
            daylight_ticks += 1

        shadow_usable = altitude > MIN_USABLE_ALTITUDE_DEG and trace.cloud_cover[tick] <= MAX_USABLE_CLOUD
        network_up = params.ntp_outage_start_tick is None or tick < params.ntp_outage_start_tick

        if policy in ("sundial", "sundial_raw"):
            if shadow_usable:
                usable_ticks += 1
                sigma_deg = gnomon_noise_sigma_deg(altitude)
                measured_shadow = shadow_angle_deg(hour_angle) + trace.gnomon_bias_deg + (
                    trace.gnomon_noise_z[tick] * sigma_deg
                )
                inferred_apparent_min = inferred_apparent_solar_time_hours(measured_shadow) * 60.0
                # Convert apparent solar minute-of-day back to an absolute
                # estimated time anchored on the current true day.
                inferred_minute_of_day = inferred_apparent_min - (eot if policy == "sundial" else 0.0)
                day_start_true = true_min - minute_of_day
                measured_estimate = day_start_true + inferred_minute_of_day
                measurement_var = (sigma_deg * 4.0) ** 2  # 1 deg = 4 min of time
                gain = estimate_var / (estimate_var + measurement_var)
                estimate_min += gain * (measured_estimate - estimate_min)
                estimate_var = (1.0 - gain) * estimate_var
                readings += 1
                corrections += 1
        elif policy == "ntp":
            if network_up:
                usable_ticks += 1
                if tick % NTP_SYNC_INTERVAL_TICKS == 0:
                    estimate_min = true_min + trace.ntp_noise_z[tick] * NTP_NOISE_SIGMA_MIN
                    readings += 1
                    corrections += 1
        else:  # clock: always shows a time, never corrected
            usable_ticks += 1

        errors.append(estimate_min - true_min)

        # Jobs crossed by a correction jump at this tick fire now.
        while next_job < len(jobs) and estimate_min >= jobs[next_job]:
            fire_due(float(true_min))

    # Jobs the estimate never reached by the end of the week all miss.
    missed_jobs += len(jobs) - next_job

    abs_errors = sorted(abs(e) for e in errors)
    return {
        "policy": policy,
        "scenario": scenario,
        "seed": seed,
        "mean_abs_error_min": round(sum(abs_errors) / len(abs_errors), 4),
        "p95_abs_error_min": round(_percentile(abs_errors, 0.95), 4),
        "max_abs_error_min": round(abs_errors[-1], 4),
        "schedule_miss_rate": round(missed_jobs / len(jobs), 4) if jobs else 0.0,
        "availability": round(usable_ticks / TICKS, 4),
        "readings": readings,
        "corrections": corrections,
        # Diagnostics beyond the contract minimum.
        "trace_hash": trace.trace_hash,
        "ticks": TICKS,
        "jobs": len(jobs),
        "missed_jobs": missed_jobs,
        "final_error_min": round(errors[-1], 4),
        "initial_offset_min": round(trace.initial_offset_min, 4),
        "drift_ppm": trace.drift_ppm,
        "equation_of_time_min": round(equation_of_time_minutes(params.start_day_of_year), 4),
        "daylight_fraction": round(daylight_ticks / TICKS, 4),
        "mean_cloud_cover": round(sum(trace.cloud_cover) / TICKS, 4),
    }

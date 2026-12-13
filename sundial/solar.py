"""Solar geometry approximations used by the Sundial Protocol simulation.

Formulae (all angles in degrees unless stated otherwise)
---------------------------------------------------------
Declination (Cooper's approximation)::

    delta = -23.44 * cos(360/365 * (N + 10))

where ``N`` is the day of year.  This gives about -23.44 deg at the
December solstice, +23.44 deg at the June solstice and ~0 at the equinoxes.

Equation of time (minutes, apparent solar time minus mean clock time)::

    B   = 360/365 * (N - 81)                      [degrees]
    EoT = 9.87*sin(2B) - 7.53*cos(B) - 1.5*sin(B) [minutes]

This peaks near +16.4 min in early November and troughs near -14.6 min
in mid-February.  Apparent solar time = mean time + EoT (the observer is
assumed to sit on their time-zone meridian, so no longitude term).

Hour angle::

    H = 15 * (apparent_solar_time_hours - 12)

Solar altitude::

    sin(alt) = sin(phi)*sin(delta) + cos(phi)*cos(delta)*cos(H)

where ``phi`` is latitude.  An equatorial sundial (gnomon parallel to
Earth's axis) casts a shadow at angle ``-H`` from the noon line, so the
inferred hour angle is the negated measured shadow angle.
"""

from __future__ import annotations

import math

AXIAL_TILT_DEG = 23.44


def solar_declination_deg(day_of_year: float) -> float:
    """Solar declination in degrees for a (possibly fractional) day of year."""
    return -AXIAL_TILT_DEG * math.cos(math.radians(360.0 / 365.0 * (day_of_year + 10.0)))


def equation_of_time_minutes(day_of_year: float) -> float:
    """Equation of time in minutes: apparent solar time minus mean time."""
    b = math.radians(360.0 / 365.0 * (day_of_year - 81.0))
    return 9.87 * math.sin(2.0 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)


def hour_angle_deg(apparent_solar_time_hours: float) -> float:
    """Hour angle in degrees; 0 at apparent solar noon, 15 deg per hour."""
    return 15.0 * (apparent_solar_time_hours - 12.0)


def solar_altitude_deg(latitude_deg: float, declination_deg: float, hour_angle: float) -> float:
    """Solar altitude above the horizon in degrees (negative at night)."""
    phi = math.radians(latitude_deg)
    delta = math.radians(declination_deg)
    h = math.radians(hour_angle)
    sin_alt = math.sin(phi) * math.sin(delta) + math.cos(phi) * math.cos(delta) * math.cos(h)
    return math.degrees(math.asin(max(-1.0, min(1.0, sin_alt))))


def shadow_angle_deg(hour_angle: float) -> float:
    """Equatorial-sundial shadow angle from the noon line, in degrees."""
    return -hour_angle


def inferred_apparent_solar_time_hours(measured_shadow_angle_deg: float) -> float:
    """Recover apparent solar time (hours) from a measured shadow angle."""
    inferred_hour_angle = -measured_shadow_angle_deg
    return 12.0 + inferred_hour_angle / 15.0


def gnomon_noise_sigma_deg(altitude_deg: float) -> float:
    """1-sigma angular reading noise of the gnomon, in degrees.

    A well-made dial reads to a fraction of a degree with the sun high
    (0.25 deg = 1 minute of time), but the shadow is long, soft and hard
    to place near the horizon, so noise grows steeply as altitude falls.
    """
    return 0.20 + 1.50 * math.exp(-max(altitude_deg, 0.0) / 10.0)

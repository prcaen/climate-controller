"""Adaptive preheating: learned heat rate per room, source and outdoor band."""

from __future__ import annotations

from datetime import datetime, timedelta

from .models import Episode, RoomState, Settings, Source

BAND_WIDTH = 2.0
BAND_MIN = -10.0
BAND_MAX = 22.0
EMA_ALPHA = 0.3
MIN_SAMPLES = 3
MIN_EPISODE_MIN = 20.0
MIN_START_GAP = 1.0
DEAD_TIME_RISE = 0.2
MAX_OUTDOOR_DRIFT = 4.0
MAX_DEVIATIONS = 20

DEFAULT_RATE = {Source.SPLIT: 2.0, Source.BOILER: 1.5}
DEFAULT_DEAD_TIME = {Source.SPLIT: 10.0, Source.BOILER: 20.0}


def band_of(outdoor: float | None) -> int:
    """Index of the 2 °C band, extremes grouping everything beyond."""
    if outdoor is None:
        outdoor = 5.0
    clamped = min(max(outdoor, BAND_MIN), BAND_MAX - 0.001)
    return int((clamped - BAND_MIN) // BAND_WIDTH)


def _band_count() -> int:
    return int((BAND_MAX - BAND_MIN) / BAND_WIDTH)


def lookup(room: RoomState, source: Source, outdoor: float | None) -> tuple[float, float]:
    """(rate °C/h, dead time min) for this source at this outdoor temperature."""
    table = room.learning.get(str(source), {})
    default_rate = DEFAULT_RATE.get(source, 1.5)
    default_dead = DEFAULT_DEAD_TIME.get(source, 15.0)
    idx = band_of(outdoor)
    entry = table.get(str(idx))
    if entry and entry.get("samples", 0) > 0:
        rate, dead, samples = entry["rate"], entry["dead_time"], entry["samples"]
    else:
        rate, dead, samples = _interpolate(table, idx, default_rate, default_dead)
    if samples < MIN_SAMPLES:
        weight = samples / MIN_SAMPLES
        rate = weight * rate + (1 - weight) * default_rate
        dead = weight * dead + (1 - weight) * default_dead
    return max(rate, 0.1), max(dead, 0.0)


def _interpolate(
    table: dict[str, dict[str, float]], idx: int, default_rate: float, default_dead: float
) -> tuple[float, float, float]:
    below = above = None
    for i in range(idx - 1, -1, -1):
        e = table.get(str(i))
        if e and e.get("samples", 0) > 0:
            below = (i, e)
            break
    for i in range(idx + 1, _band_count()):
        e = table.get(str(i))
        if e and e.get("samples", 0) > 0:
            above = (i, e)
            break
    if below and above:
        span = above[0] - below[0]
        w = (idx - below[0]) / span
        rate = below[1]["rate"] * (1 - w) + above[1]["rate"] * w
        dead = below[1]["dead_time"] * (1 - w) + above[1]["dead_time"] * w
        samples = min(below[1]["samples"], above[1]["samples"])
        return rate, dead, samples
    neighbour = below or above
    if neighbour:
        e = neighbour[1]
        return e["rate"], e["dead_time"], e["samples"]
    return default_rate, default_dead, MIN_SAMPLES


def preheat_duration(
    room: RoomState,
    source: Source,
    outdoor: float | None,
    current: float,
    target: float,
    settings: Settings,
) -> timedelta:
    """Predicted time to go from ``current`` to ``target``, with margin and cap."""
    if target <= current:
        return timedelta(0)
    rate, dead = lookup(room, source, outdoor)
    minutes = (dead + (target - current) / rate * 60) * (1 + settings.preheat_margin)
    cap_h = settings.preheat_max_boiler_h if source == Source.BOILER else settings.preheat_max_split_h
    return timedelta(minutes=min(minutes, cap_h * 60))


def record_sample(room: RoomState, source: Source, outdoor: float | None, rate: float, dead: float) -> None:
    """Fold one sample into the band (EMA 0.3)."""
    table = room.learning.setdefault(str(source), {})
    key = str(band_of(outdoor))
    entry = table.get(key)
    if not entry or entry.get("samples", 0) == 0:
        table[key] = {"rate": rate, "dead_time": dead, "samples": 1}
        return
    entry["rate"] = EMA_ALPHA * rate + (1 - EMA_ALPHA) * entry["rate"]
    entry["dead_time"] = EMA_ALPHA * dead + (1 - EMA_ALPHA) * entry["dead_time"]
    entry["samples"] = entry["samples"] + 1


def start_episode(
    room: RoomState, source: Source, now: datetime, temp: float, target: float, outdoor: float | None
) -> None:
    """Begin measuring if the gap is large enough."""
    if target - temp < MIN_START_GAP:
        return
    room.episode = Episode(
        source=source,
        start=now,
        start_temp=temp,
        target=target,
        outdoor_start=outdoor,
        outdoor_min=outdoor,
        outdoor_max=outdoor,
    )


def update_episode(
    room: RoomState,
    source_running: Source | None,
    now: datetime,
    temp: float | None,
    outdoor: float | None,
    disturbed: bool,
) -> tuple[float, float] | None:
    """Advance the running episode; returns (rate, dead_time) when one is retained."""
    ep = room.episode
    if ep is None:
        return None
    if temp is None or disturbed:
        ep.disturbed = True
    if outdoor is not None:
        ep.outdoor_min = outdoor if ep.outdoor_min is None else min(ep.outdoor_min, outdoor)
        ep.outdoor_max = outdoor if ep.outdoor_max is None else max(ep.outdoor_max, outdoor)
    if source_running is not None and source_running != ep.source:
        ep.disturbed = True
    elapsed = (now - ep.start).total_seconds() / 60
    if temp is not None and ep.dead_time_min is None and temp >= ep.start_temp + DEAD_TIME_RISE:
        ep.dead_time_min = elapsed
    finished = source_running != ep.source or (temp is not None and temp >= ep.target)
    if not finished:
        return None
    room.episode = None
    if ep.disturbed or temp is None or elapsed < MIN_EPISODE_MIN:
        return None
    if (
        ep.outdoor_min is not None
        and ep.outdoor_max is not None
        and ep.outdoor_max - ep.outdoor_min > MAX_OUTDOOR_DRIFT
    ):
        return None
    dead = ep.dead_time_min if ep.dead_time_min is not None else elapsed
    effective = elapsed - dead
    rise = temp - ep.start_temp
    if effective <= 0 or rise <= 0:
        return None
    rate = rise / (effective / 60)
    record_sample(room, ep.source, ep.outdoor_start, rate, dead)
    return rate, dead


def record_deviation(room: RoomState, minutes: float) -> None:
    """Keep the last 20 preheat deviations (positive = late)."""
    room.preheat_deviations.append(round(minutes, 1))
    del room.preheat_deviations[:-MAX_DEVIATIONS]

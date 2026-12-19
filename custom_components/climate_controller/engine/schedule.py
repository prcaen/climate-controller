"""Schedules and presets.

A schedule is a list of slots ``days HH:MM -> preset``; each slot lasts until
the next one, across midnight. Text format used by the options flow, one
line per group of days::

    mon-fri 06:00 comfort, 08:30 eco, 18:00 comfort, 22:00 night
    sat-sun 08:00 comfort, 23:00 night
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from .models import Schedule, ScheduleSlot

DAY_NAMES = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
    "lun": 0,
    "mar": 1,
    "mer": 2,
    "jeu": 3,
    "ven": 4,
    "sam": 5,
    "dim": 6,
}
DAY_GROUPS = {
    "all": frozenset(range(7)),
    "daily": frozenset(range(7)),
    "tous": frozenset(range(7)),
    "weekdays": frozenset(range(5)),
    "weekend": frozenset({5, 6}),
}
_DAY_LABELS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class ScheduleError(ValueError):
    """Invalid schedule text."""


def parse_days(token: str) -> frozenset[int]:
    """Parse ``mon-fri``, ``sat,sun``, ``all``..."""
    token = token.strip().lower()
    if token in DAY_GROUPS:
        return DAY_GROUPS[token]
    days: set[int] = set()
    for part in token.split(","):
        part = part.strip()
        if "-" in part:
            first, last = (p.strip() for p in part.split("-", 1))
            if first not in DAY_NAMES or last not in DAY_NAMES:
                raise ScheduleError(f"unknown day range: {part}")
            start, end = DAY_NAMES[first], DAY_NAMES[last]
            day = start
            while True:
                days.add(day)
                if day == end:
                    break
                day = (day + 1) % 7
        elif part in DAY_NAMES:
            days.add(DAY_NAMES[part])
        elif part in DAY_GROUPS:
            days.update(DAY_GROUPS[part])
        else:
            raise ScheduleError(f"unknown day: {part}")
    return frozenset(days)


def parse_time(token: str) -> int:
    """Parse ``HH:MM`` into minutes after midnight."""
    try:
        hours, minutes = token.strip().split(":")
        value = int(hours) * 60 + int(minutes)
    except ValueError as err:
        raise ScheduleError(f"invalid time: {token}") from err
    if not 0 <= int(hours) < 24 or not 0 <= int(minutes) < 60:
        raise ScheduleError(f"invalid time: {token}")
    return value


def parse_schedule(schedule_id: str, name: str, text: str, presets: set[str]) -> Schedule:
    """Parse the text format into a :class:`Schedule`."""
    slots: list[ScheduleSlot] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if " " not in line:
            raise ScheduleError(f"missing slots: {line}")
        days_token, rest = line.split(None, 1)
        days = parse_days(days_token)
        for item in rest.split(","):
            item = item.strip()
            if not item:
                continue
            parts = item.split()
            if len(parts) != 2:
                raise ScheduleError(f"expected 'HH:MM preset': {item}")
            start = parse_time(parts[0])
            preset = parts[1]
            if preset not in presets:
                raise ScheduleError(f"unknown preset: {preset}")
            slots.append(ScheduleSlot(days=days, start_min=start, preset=preset))
    if not slots:
        raise ScheduleError("empty schedule")
    covered = set().union(*(s.days for s in slots))
    if covered != set(range(7)):
        missing = ", ".join(_DAY_LABELS[d] for d in sorted(set(range(7)) - covered))
        raise ScheduleError(f"days without slot: {missing}")
    return Schedule(id=schedule_id, name=name, slots=tuple(slots))


def format_schedule(schedule: Schedule) -> str:
    """Inverse of :func:`parse_schedule` (one line per set of days)."""
    lines: dict[frozenset[int], list[ScheduleSlot]] = {}
    for slot in schedule.slots:
        lines.setdefault(slot.days, []).append(slot)
    out = []
    for days, slots in lines.items():
        label = "all" if days == frozenset(range(7)) else ",".join(_DAY_LABELS[d] for d in sorted(days))
        items = ", ".join(
            f"{s.start_min // 60:02d}:{s.start_min % 60:02d} {s.preset}"
            for s in sorted(slots, key=lambda s: s.start_min)
        )
        out.append(f"{label} {items}")
    return "\n".join(out)


@dataclass(frozen=True)
class SlotOccurrence:
    """A slot placed on the calendar."""

    start: datetime
    preset: str

    @property
    def key(self) -> str:
        """Stable identifier of this occurrence."""
        return self.start.isoformat()


def _occurrences(schedule: Schedule, day_start: datetime) -> list[SlotOccurrence]:
    weekday = day_start.weekday()
    items = []
    for slot in schedule.slots:
        if weekday in slot.days:
            start = day_start + timedelta(minutes=slot.start_min)
            items.append(SlotOccurrence(start=start, preset=slot.preset))
    items.sort(key=lambda o: o.start)
    return items


def _local_midnight(now: datetime, tz: tzinfo) -> datetime:
    local = now.astimezone(tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def current_slot(schedule: Schedule, now: datetime, tz: tzinfo) -> SlotOccurrence:
    """The slot active at ``now``."""
    midnight = _local_midnight(now, tz)
    for back in range(8):
        day = midnight - timedelta(days=back)
        past = [o for o in _occurrences(schedule, day) if o.start <= now]
        if past:
            return past[-1]
    raise ScheduleError("schedule has no slot")


def upcoming_slots(schedule: Schedule, now: datetime, tz: tzinfo, horizon_h: float = 24) -> list[SlotOccurrence]:
    """Slots starting after ``now`` within the horizon."""
    midnight = _local_midnight(now, tz)
    end = now + timedelta(hours=horizon_h)
    result: list[SlotOccurrence] = []
    for ahead in range(int(horizon_h // 24) + 2):
        for occ in _occurrences(schedule, midnight + timedelta(days=ahead)):
            if now < occ.start <= end:
                result.append(occ)
    return result

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from config import SCHEDULE_DAYS_AHEAD, TIMEZONE

TZ = ZoneInfo(TIMEZONE)
PAST_GRACE_SECONDS = 120

_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?$")


def day_options() -> list[tuple[str, str]]:
    """(label, value) pairs. Value is 'now' or an ISO date."""
    today = datetime.now(TZ).date()
    options = [
        ("Now", "now"),
        ("Today", today.isoformat()),
        ("Tomorrow", (today + timedelta(days=1)).isoformat()),
    ]
    for i in range(2, SCHEDULE_DAYS_AHEAD):
        d = today + timedelta(days=i)
        options.append((d.strftime("%a %b %-d"), d.isoformat()))
    return options


def _parse_clock(text: str) -> tuple[int, int]:
    t = text.strip().lower()
    if t == "noon":
        return 12, 0
    if t == "midnight":
        return 0, 0
    m = _TIME_RE.match(t)
    if not m:
        raise ValueError(f"Couldn't understand the time \"{text}\". Try something like `6pm`, `6:30 pm` or `18:30`.")
    hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if minute > 59:
        raise ValueError(f"\"{text}\" isn't a valid time.")
    if suffix:
        if not 1 <= hour <= 12:
            raise ValueError(f"\"{text}\" isn't a valid time.")
        hour = hour % 12 + (12 if suffix.startswith("p") else 0)
    elif hour > 23:
        raise ValueError(f"\"{text}\" isn't a valid time.")
    return hour, minute


def parse_when(day_value: str, time_str: str) -> float:
    """Return a unix timestamp. Raises ValueError with a user-facing message."""
    now = time.time()
    time_str = (time_str or "").strip()

    if day_value == "now":
        if not time_str:
            return now
        # A time was typed while the day was left on the default "Now": treat it as today.
        day = datetime.now(TZ).date()
    else:
        try:
            day = datetime.fromisoformat(day_value).date()
        except ValueError:
            raise ValueError("Pick a day from the dropdown.")

    if not time_str:
        if day == datetime.now(TZ).date():
            return now
        raise ValueError("Please enter a time (e.g. `6:30pm`) for a future day.")

    hour, minute = _parse_clock(time_str)
    ts = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).timestamp()
    if ts < now - PAST_GRACE_SECONDS:
        raise ValueError("That time has already passed.")
    if ts > now + SCHEDULE_DAYS_AHEAD * 86400:
        raise ValueError(f"You can only schedule up to {SCHEDULE_DAYS_AHEAD} days ahead.")
    return max(ts, now)


def format_local(ts: float) -> str:
    """Plain-text local time for places Discord timestamps don't render (select descriptions)."""
    dt = datetime.fromtimestamp(ts, TZ)
    return dt.strftime("%a %b %-d, %-I:%M %p")

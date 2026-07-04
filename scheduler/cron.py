from __future__ import annotations

from datetime import datetime, timedelta, timezone


def parse_utc(value: str | None = None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def to_utc_string(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def next_run_from_cron(expr: str, after: datetime | None = None) -> datetime:
    """Small cron subset: '*/N * * * *', 'M * * * *', or '* * * * *'."""
    after = after or datetime.now(timezone.utc)
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("cron expression must have 5 fields")
    minute = parts[0]
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(24 * 60):
        if minute == "*":
            return candidate
        if minute.startswith("*/") and int(minute[2:]) > 0 and candidate.minute % int(minute[2:]) == 0:
            return candidate
        if minute.isdigit() and candidate.minute == int(minute):
            return candidate
        candidate += timedelta(minutes=1)
    raise ValueError("could not compute next cron run")

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr


def tz(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def is_valid_tz(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def now_utc() -> datetime:
    return datetime.now(UTC)


def to_local(dt: datetime, tz_name: str) -> datetime:
    return dt.astimezone(tz(tz_name))


def to_utc(dt: datetime, tz_name: str) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz(tz_name))
    return dt.astimezone(UTC)


def local_day_bounds(day: date, tz_name: str) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=tz(tz_name))
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def fmt(dt: datetime | None, tz_name: str, with_year: bool = False) -> str:
    if dt is None:
        return "—"
    local = to_local(dt, tz_name)
    return local.strftime("%d.%m.%Y %H:%M" if with_year else "%d.%m %H:%M")


_HHMM = re.compile(r"^([01]?\d|2[0-3])[:.](\d{2})$")
_FULL = re.compile(r"^(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?(?:\s+([01]?\d|2[0-3])[:.](\d{2}))?$")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?$")


def parse_hhmm(text: str) -> time | None:
    m = _HHMM.match(text.strip())
    return time(int(m.group(1)), int(m.group(2))) if m else None


def parse_local(text: str, tz_name: str, now: datetime | None = None) -> datetime | None:
    text = text.strip()
    now_local = to_local(now or now_utc(), tz_name)
    try:
        if t := parse_hhmm(text):
            candidate = datetime.combine(now_local.date(), t, tzinfo=now_local.tzinfo)
            if candidate <= now_local:
                candidate += timedelta(days=1)
            return candidate.astimezone(UTC)
        if m := _ISO.match(text):
            y, mo, d, h, mi = m.groups()
            local = datetime(int(y), int(mo), int(d), int(h or 9), int(mi or 0), tzinfo=now_local.tzinfo)
            return local.astimezone(UTC)
        if m := _FULL.match(text):
            d, mo, y, h, mi = m.groups()
            year = int(y) if y else now_local.year
            if year < 100:
                year += 2000
            local = datetime(year, int(mo), int(d), int(h or 9), int(mi or 0), tzinfo=now_local.tzinfo)
            if not y and local < now_local - timedelta(days=1):
                local = local.replace(year=year + 1)
            return local.astimezone(UTC)
    except ValueError:
        return None
    return None


def parse_iso_any(value: str, tz_name: str) -> datetime:
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return to_utc(dt, tz_name)


def in_quiet_hours(now: datetime, tz_name: str, start: str | None, end: str | None) -> bool:
    if not start or not end:
        return False
    s, e = parse_hhmm(start), parse_hhmm(end)
    if s is None or e is None or s == e:
        return False
    current = to_local(now, tz_name).time()
    if s < e:
        return s <= current < e
    return current >= s or current < e


def quiet_end_after(now: datetime, tz_name: str, end: str) -> datetime:
    e = parse_hhmm(end) or time(8, 0)
    local = to_local(now, tz_name)
    candidate = datetime.combine(local.date(), e, tzinfo=local.tzinfo)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(UTC)


def validate_rrule(rule: str) -> str:
    rule = rule.strip()
    if rule.upper().startswith("RRULE:"):
        rule = rule[6:]
    rrulestr(rule, dtstart=datetime(2024, 1, 1))
    return rule.upper()


def first_occurrence(rule: str, due: datetime, tz_name: str) -> datetime:
    zone = tz(tz_name)
    start = due.astimezone(zone).replace(tzinfo=None)
    first = rrulestr(rule, dtstart=start).after(start, inc=True)
    if first is None:
        return due
    return first.replace(tzinfo=zone).astimezone(UTC)


def next_occurrence(rule: str, previous_due: datetime, tz_name: str) -> datetime | None:
    zone = tz(tz_name)
    start = previous_due.astimezone(zone).replace(tzinfo=None)
    r = rrulestr(rule, dtstart=start)
    nxt = r.after(start, inc=False)
    if nxt is None:
        return None
    return nxt.replace(tzinfo=zone).astimezone(UTC)

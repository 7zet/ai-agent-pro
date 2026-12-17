from datetime import UTC, datetime

from app.services import timeutil

NOW = datetime(2026, 3, 10, 7, 0, tzinfo=UTC)


def test_parse_hhmm_rolls_to_tomorrow():
    assert timeutil.parse_local("18:30", "Asia/Tashkent", NOW) == datetime(2026, 3, 10, 13, 30, tzinfo=UTC)
    assert timeutil.parse_local("09:00", "Asia/Tashkent", NOW) == datetime(2026, 3, 11, 4, 0, tzinfo=UTC)


def test_parse_dates():
    assert timeutil.parse_local("25.12 10:00", "Asia/Tashkent", NOW) == datetime(2026, 12, 25, 5, tzinfo=UTC)
    assert timeutil.parse_local("2026-04-01", "UTC", NOW) == datetime(2026, 4, 1, 9, tzinfo=UTC)
    assert timeutil.parse_local("01/02", "UTC", NOW) == datetime(2027, 2, 1, 9, tzinfo=UTC)
    assert timeutil.parse_local("nonsense", "UTC", NOW) is None
    assert timeutil.parse_local("31.02 10:00", "UTC", NOW) is None


def test_quiet_hours_over_midnight():
    tz = "Asia/Tashkent"
    assert timeutil.in_quiet_hours(datetime(2026, 1, 1, 19, 0, tzinfo=UTC), tz, "23:00", "08:00")
    assert timeutil.in_quiet_hours(datetime(2026, 1, 1, 2, 0, tzinfo=UTC), tz, "23:00", "08:00")
    assert not timeutil.in_quiet_hours(datetime(2026, 1, 1, 5, 0, tzinfo=UTC), tz, "23:00", "08:00")
    assert not timeutil.in_quiet_hours(NOW, tz, None, None)


def test_quiet_end_after():
    end = timeutil.quiet_end_after(datetime(2026, 1, 1, 19, 0, tzinfo=UTC), "Asia/Tashkent", "08:00")
    assert end == datetime(2026, 1, 2, 3, 0, tzinfo=UTC)


def test_next_occurrence_keeps_local_time_across_dst():
    due = datetime(2026, 3, 28, 8, 0, tzinfo=UTC)
    nxt = timeutil.next_occurrence("FREQ=DAILY", due, "Europe/Berlin")
    assert nxt == datetime(2026, 3, 29, 7, 0, tzinfo=UTC)


def test_weekly_rule():
    due = datetime(2026, 3, 9, 5, 0, tzinfo=UTC)
    nxt = timeutil.next_occurrence(timeutil.validate_rrule("RRULE:FREQ=WEEKLY;BYDAY=MO,TH"), due, "Asia/Tashkent")
    assert nxt == datetime(2026, 3, 12, 5, 0, tzinfo=UTC)


def test_first_occurrence_moves_to_rule_day():
    saturday = datetime(2026, 12, 19, 4, 0, tzinfo=UTC)
    first = timeutil.first_occurrence("FREQ=WEEKLY;BYDAY=MO", saturday, "Asia/Tashkent")
    assert first == datetime(2026, 12, 21, 4, 0, tzinfo=UTC)
    monday = datetime(2026, 12, 21, 4, 0, tzinfo=UTC)
    assert timeutil.first_occurrence("FREQ=WEEKLY;BYDAY=MO", monday, "Asia/Tashkent") == monday

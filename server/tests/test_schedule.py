import datetime as dt

import pytest

from app.schedule import (TEHRAN, ClassSpec, active_class, is_course_url, next_class, next_class_today, parse_schedule,
                          validate)


def test_switches_to_the_next_class_at_the_shared_boundary():
    first = ClassSpec("First", ("sat",), "08:00", "10:00")
    second = ClassSpec("Second", ("sat",), "10:00", "12:00", "NIMA")
    now = dt.datetime(2026, 12, 19, 9, 59, 59, tzinfo=TEHRAN)
    assert active_class([first, second], now) == first
    assert next_class_today([first, second], now) == second
    assert active_class([first, second], now + dt.timedelta(seconds=1)) == second
    assert active_class([first, second], now + dt.timedelta(hours=2, seconds=1)) is None


def test_later_class_wins_an_overlap():
    long = ClassSpec("Long", ("sat",), "08:00", "12:00")
    late = ClassSpec("Late", ("sat",), "09:00", "10:00")
    assert active_class([long, late], dt.datetime(2026, 12, 19, 9, 30, tzinfo=TEHRAN)) == late


@pytest.mark.parametrize("text, expected", [
    ("یکشنبه 15:00–17:00 (خيام2 (درب سعيد) كلاس 06)، سه‌شنبه ۰۹:۱۵–۱۰:۴۵، شنبه 7:45–09:15",
     [("sun", "15:00", "17:00"), ("tue", "09:15", "10:45"), ("sat", "07:45", "09:15")]),
    ("دوشنبه 09:15 - 10:45 / چهار شنبه ٠٩:١٥ - ١٠:٤٥ / شنبه 25:00–26:00 / —",
     [("mon", "09:15", "10:45"), ("wed", "09:15", "10:45")]),
])
def test_reads_dashboard_times(text, expected):
    assert parse_schedule(text) == expected


@pytest.mark.parametrize("url, valid", [
    ("https://lmshome.aut.ac.ir/panel/myLesson/4051/1/02", True),
    ("http://lmshome.aut.ac.ir/panel/myLesson/4051", False),
    ("https://lmshome.aut.ac.ir.evil.test/panel/myLesson/4051", False),
    ("https://x@lmshome.aut.ac.ir/panel/myLesson/4051", False),
    ("https://lmshome.aut.ac.ir/panel/myLesson/", False),
    ("https://[broken/panel/myLesson/1", False),
])
def test_accepts_only_course_pages(url, valid):
    assert is_course_url(url) is valid


def test_explains_invalid_classes():
    good = dict(name="شبکه", days=("sat",), start="10:00", end="12:00")
    assert validate(ClassSpec(**good)) is None
    for change in ({"name": ""}, {"days": ()}, {"days": ("xyz",)}, {"start": "12:00"}, {"end": "24:00"},
                   {"platform": "ZOOM"}, {"url": "https://example.com/"}):
        assert validate(ClassSpec(**(good | change)))


def test_next_class_looks_a_week_ahead():
    now = dt.datetime(2026, 12, 19, 10, 5, tzinfo=TEHRAN)  # A Saturday.
    early, monday = ClassSpec("a", ("sat",), "08:00", "09:00"), ClassSpec("b", ("mon",), "08:00", "09:00")
    assert next_class([early, monday], now)[0] == monday
    assert next_class([early], now) == (early, now.replace(day=26, hour=8, minute=0))
    assert next_class([], now) is None

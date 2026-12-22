"""Weekly timetable rules, ported from the Android app so both behave the same."""
import datetime as dt
import re
from dataclasses import dataclass
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
DAYS = ("sat", "sun", "mon", "tue", "wed", "thu", "fri")
DAY_NAMES = dict(zip(DAYS, ("شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه")))
PLATFORMS = ("LMS", "NIMA")
# datetime.weekday() starts on Monday.
_PYTHON_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_COMPACT_DAYS = {name.replace("\u200c", ""): day for day, name in DAY_NAMES.items()}
_CHARACTERS = str.maketrans("يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")
_DIRECTION_MARKS = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_WHITESPACE = re.compile(r"[\s\u00a0\u200c\u200d]+")
_SESSION = re.compile(
    r"(?<![^\W\d_])(یک\s*شنبه|دو\s*شنبه|سه\s*شنبه|چهار\s*شنبه|پنج\s*شنبه|شنبه|جمعه)"
    r"\s+(\d{1,2}:\d{2})\s*[-–—−]\s*(\d{1,2}:\d{2})(?!\d)"
)
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


@dataclass(frozen=True)
class ClassSpec:
    name: str
    days: tuple[str, ...]
    start: str
    end: str
    platform: str = "LMS"
    url: str = ""
    enabled: bool = True
    id: int = 0

    def ends_at(self, now: dt.datetime) -> dt.datetime:
        hour, minute = map(int, self.end.split(":"))
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    def same_session(self, other: "ClassSpec") -> bool:
        fields = ("id", "start", "end", "platform", "url")
        return all(getattr(self, field) == getattr(other, field) for field in fields)


def now_in_tehran() -> dt.datetime:
    return dt.datetime.now(TEHRAN)


def normalize(text: str) -> str:
    return _WHITESPACE.sub(" ", _DIRECTION_MARKS.sub("", text.translate(_CHARACTERS))).strip()


def parse_schedule(text: str) -> list[tuple[str, str, str]]:
    """Return unique (day, start, end) meetings found in a dashboard row."""
    meetings = {}
    for weekday, start, end in _SESSION.findall(normalize(text)):
        start, end = start.zfill(5), end.zfill(5)
        if _TIME.fullmatch(start) and _TIME.fullmatch(end) and start < end:
            meetings[_COMPACT_DAYS[weekday.replace(" ", "")], start, end] = None
    return list(meetings)


def is_course_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    prefix = "/panel/myLesson/"
    return (
        parts.scheme == "https"
        and parts.netloc == "lmshome.aut.ac.ir"
        and parts.path.startswith(prefix)
        and bool(parts.path.removeprefix(prefix).strip("/"))
    )


def validate(spec: ClassSpec) -> str | None:
    """Return a Persian explanation of the first problem, or None."""
    if not 1 <= len(spec.name) <= 200:
        return "نام درس را وارد کنید."
    if not _TIME.fullmatch(spec.start) or not _TIME.fullmatch(spec.end):
        return "ساعت شروع و پایان را انتخاب کنید."
    if spec.start >= spec.end:
        return "پایان باید بعد از شروع باشد."
    if not spec.days or any(day not in DAYS for day in spec.days):
        return "حداقل یک روز را انتخاب کنید."
    if spec.platform not in PLATFORMS:
        return "سامانهٔ برگزاری را انتخاب کنید."
    if spec.url and not is_course_url(spec.url):
        return "نشانی درس باید صفحهٔ درس در lmshome.aut.ac.ir باشد."
    return None


def active_class(classes: list[ClassSpec], now: dt.datetime) -> ClassSpec | None:
    """The class running now. When two overlap, the one that started later wins."""
    day, time = _PYTHON_DAYS[now.weekday()], now.strftime("%H:%M")
    running = [c for c in classes if day in c.days and c.start <= time < c.end]
    return max(running, key=lambda c: c.start, default=None)


def on_day(classes: list[ClassSpec], day: dt.date) -> list[ClassSpec]:
    return sorted((c for c in classes if _PYTHON_DAYS[day.weekday()] in c.days), key=lambda c: c.start)


def next_class(classes: list[ClassSpec], now: dt.datetime) -> tuple[ClassSpec, dt.datetime] | None:
    """The next class to start within a week, and when."""
    for ahead in range(8):
        day = now + dt.timedelta(days=ahead)
        for spec in on_day(classes, day.date()):
            hour, minute = map(int, spec.start.split(":"))
            starts = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if starts > now:
                return spec, starts
    return None


def next_class_today(classes: list[ClassSpec], now: dt.datetime) -> ClassSpec | None:
    day, time = _PYTHON_DAYS[now.weekday()], now.strftime("%H:%M")
    return min((c for c in classes if day in c.days and c.start > time), key=lambda c: c.start, default=None)

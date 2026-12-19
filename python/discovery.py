"""Discover weekly meetings from the AUT LMS dashboard."""
import asyncio
import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from login_setup import STATE_PATH, do_login_lms

CATALOG = Path("classes.json")
DASHBOARD = "https://lmshome.aut.ac.ir/panel/dashboard"
ROWS = '[data-tour="tour-dash-courses"] a.course-row[href^="/panel/myLesson/"]'
WEEKDAYS = dict(zip(
    ("شنبه", "یکشنبه", "دوشنبه", "سهشنبه", "چهارشنبه", "پنجشنبه", "جمعه"),
    ("sat", "sun", "mon", "tue", "wed", "thu", "fri"),
))
PERSIAN = str.maketrans("يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")
SESSION = re.compile(
    r"(?<![^\W\d_])(یک\s*شنبه|دو\s*شنبه|سه\s*شنبه|چهار\s*شنبه|پنج\s*شنبه|شنبه|جمعه)"
    r"\s+(\d{1,2}:\d{2})\s*[-–—−]\s*(\d{1,2}:\d{2})(?!\d)"
)


def course_url(url):
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and parts.netloc == "lmshome.aut.ac.ir"
        and parts.path.startswith("/panel/myLesson/")
        and bool(parts.path.removeprefix("/panel/myLesson/").strip("/"))
    )


def parse_sessions(text):
    text = re.sub(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
    text = re.sub(r"[\s\u200c\u200d]+", " ", text.translate(PERSIAN))
    sessions = {}
    for weekday, start, end in SESSION.findall(text):
        start, end = start.zfill(5), end.zfill(5)
        if not ("00:00" <= start < end <= "23:59"):
            continue
        if start[3:] > "59" or end[3:] > "59":
            continue
        day = WEEKDAYS[weekday.replace(" ", "")]
        sessions.setdefault((start, end), {})[day] = None
    return [
        {"start": start, "end": end, "days": list(days)}
        for (start, end), days in sessions.items()
    ]


def read_catalog():
    if CATALOG.exists():
        return json.loads(CATALOG.read_text(encoding="utf-8"))
    return []


def write_catalog(classes):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=CATALOG.parent, delete=False
    ) as file:
        temporary = Path(file.name)
        try:
            json.dump(classes, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.close()
            temporary.replace(CATALOG)
        finally:
            temporary.unlink(missing_ok=True)


async def dashboard_rows(headless):
    if not STATE_PATH.exists():
        await do_login_lms(headless=headless)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=headless)
        try:
            for attempt in range(2):
                context = await browser.new_context(storage_state=str(STATE_PATH))
                try:
                    page = await context.new_page()
                    await page.goto(DASHBOARD, wait_until="domcontentloaded")
                    await page.wait_for_url(
                        re.compile(r"^https://lmshome\.aut\.ac\.ir/panel/(home|dashboard)/?(?:[?#].*)?$"),
                        timeout=10_000,
                    )
                    rows = page.locator(ROWS).filter(has=page.locator(".view-btn"))
                    await rows.first.wait_for(state="attached", timeout=20_000)
                    return await rows.evaluate_all("""rows => rows.map(row => {
                        const paragraphs = row.querySelectorAll('p');
                        return {
                            name: paragraphs[0]?.textContent.trim() || '',
                            schedule: paragraphs[2]?.textContent.trim() || '',
                            url: row.href
                        };
                    })""")
                except Exception:
                    if attempt or urlsplit(page.url).path in ("/panel/home", "/panel/dashboard"):
                        raise
                finally:
                    await context.close()
                await do_login_lms(headless=headless)
        finally:
            await browser.close()


def discover(headless):
    previous = {course["url"]: course for course in read_catalog()}
    discovered = {}
    for row in asyncio.run(dashboard_rows(headless)):
        sessions = parse_sessions(row["schedule"])
        if not row["name"] or not course_url(row["url"]) or not sessions:
            continue
        old = previous.get(row["url"], {})
        discovered[row["url"]] = {
            "id": old.get("id", urlsplit(row["url"]).path.removeprefix("/panel/myLesson/").strip("/")),
            "url": row["url"],
            "name": row["name"],
            "enabled": old.get("enabled", False),
            "platform": old.get("platform", "LMS"),
            "sessions": sessions,
        }
    if not discovered:
        raise RuntimeError("No scheduled courses were found on the LMS dashboard.")
    classes = list(discovered.values())
    write_catalog(classes)
    return classes


def print_classes(classes):
    for course in classes:
        status = "enabled" if course["enabled"] else "disabled"
        sessions = ", ".join(
            f"{'/'.join(session['days'])} {session['start']}–{session['end']}"
            for session in course["sessions"]
        )
        print(f"{course['id']}  [{status}]  {course['name']}  ({sessions})")

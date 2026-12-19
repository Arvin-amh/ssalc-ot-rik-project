# scheduler.py
import argparse
import asyncio
import yaml
import datetime
import pytz
from pathlib import Path
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from joiner import join_class, ClassSpec
from login_setup import do_login_lms
from login_setup_nima import do_login_nima
from discovery import CATALOG, discover, print_classes, read_catalog, write_catalog

STATE_PATH_LMS  = Path("state.json")
STATE_PATH_NIMA = Path("state_nima.json")


def run_join(spec: ClassSpec, headless: bool) -> None:
    asyncio.run(join_class(spec, max_wait_minutes=15, headless=headless))


def _needs_login(state_path: Path) -> bool:
    return not state_path.exists()


async def _bootstrap_logins(classes: list, headless: bool) -> None:
    """
    Called once at startup. For each platform (LMS / NIMA) that is used
    by at least one class, ensures a valid state file exists.
    Runs login automatically if the state file is missing.
    """
    needs_lms  = any(c.get("platform", "LMS").upper() == "LMS"  for c in classes)
    needs_nima = any(c.get("platform", "LMS").upper() == "NIMA" for c in classes)

    if needs_lms and _needs_login(STATE_PATH_LMS):
        print("🔑 [Startup] LMS state file missing — logging in to LMS...")
        await do_login_lms(headless=headless)
        print("✅ [Startup] LMS login complete.")

    if needs_nima and _needs_login(STATE_PATH_NIMA):
        print("🔑 [Startup] NIMA state file missing — logging in to NIMA...")
        await do_login_nima(headless=headless)
        print("✅ [Startup] NIMA login complete.")


def main():
    parser = argparse.ArgumentParser(description="Run the AUT class scheduler.")
    parser.add_argument("--headless", action="store_true", help="Run Chromium without a window")
    parser.add_argument("--schedule", type=Path, default=Path("schedule.yaml"))
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--discover", action="store_true", help="Refresh classes from LMS")
    actions.add_argument("--list", action="store_true", help="List discovered classes and their IDs")
    actions.add_argument("--enable", metavar="ID", help="Enable a discovered class")
    actions.add_argument("--disable", metavar="ID", help="Disable a discovered class")
    args = parser.parse_args()

    if args.discover or args.list:
        classes = discover(args.headless) if args.discover or not CATALOG.exists() else read_catalog()
        print_classes(classes)
        return
    if args.enable or args.disable:
        classes = read_catalog()
        course_id = args.enable or args.disable
        course = next((course for course in classes if course["id"] == course_id), None)
        if course is None:
            parser.error(f"Unknown class ID {course_id!r}. Run --list to see classes.")
        course["enabled"] = bool(args.enable)
        write_catalog(classes)
        print_classes([course])
        return

    if args.schedule.is_file():
        with args.schedule.open(encoding="utf-8") as schedule:
            data = yaml.safe_load(schedule)
        if not isinstance(data, dict) or not isinstance(data.get("classes"), list):
            parser.error(f"{args.schedule} must contain a classes list.")
        classes = data["classes"]
    else:
        catalog = read_catalog() if CATALOG.exists() else discover(args.headless)
        print_classes(catalog)
        classes = [
            {**course, **session}
            for course in catalog if course["enabled"]
            for session in course["sessions"]
        ]

    # ── Startup: make sure we are logged in to every required platform ────────
    asyncio.run(_bootstrap_logins(classes, args.headless))

    # ── Build the scheduler ───────────────────────────────────────────────────
    tehran_tz = pytz.timezone("Asia/Tehran")
    sched     = BlockingScheduler(timezone=tehran_tz)

    now = datetime.datetime.now(tehran_tz)
    day_map = {
        0: "mon", 1: "tue", 2: "wed", 3: "thu",
        4: "fri", 5: "sat", 6: "sun",
    }
    current_day      = day_map[now.weekday()]
    current_time_str = now.strftime("%H:%M")

    for course in classes:
        course_name = course["name"]
        start_time  = course["start"]
        end_time    = course["end"]
        days        = course["days"]
        platform    = course.get("platform", "LMS").upper()

        spec = ClassSpec(
            name=course_name,
            start_time=start_time,
            end_time=end_time,
            platform=platform,
            url=course.get("url", ""),
        )
        course_id = course.get("id", course_name)
        hour, minute = map(int, start_time.split(":"))

        # ── Catch-up: currently inside this class's window ────────────────────
        if current_day in days and start_time <= current_time_str < end_time:
            print(
                f"⚠️ [CATCH-UP] Inside window for '{course_name}' [{platform}]! "
                f"Joining immediately..."
            )
            sched.add_job(
                run_join,
                trigger=DateTrigger(
                    run_date=now + datetime.timedelta(seconds=2),
                    timezone=tehran_tz,
                ),
                args=[spec, args.headless],
                id=f"{course_id}_{start_time}_immediate",
            )

        # ── Regular cron jobs ─────────────────────────────────────────────────
        for day in days:
            job_id = f"{course_id}_{day}_{start_time}"
            sched.add_job(
                run_join,
                trigger=CronTrigger(
                    day_of_week=day, hour=hour, minute=minute, timezone=tehran_tz
                ),
                args=[spec, args.headless],
                id=job_id,
                max_instances=1,
            )
            print(
                f"📌 Registered: {course_name} [{platform}] "
                f"→ {day} at {start_time}–{end_time}"
            )

    print("\n📅 Scheduler running — leave this terminal open.")
    sched.start()


if __name__ == "__main__":
    main()
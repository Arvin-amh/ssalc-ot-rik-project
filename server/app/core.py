"""Signs people in and attends their classes. The web app and the bot both call this."""
import asyncio
import contextlib
import datetime as dt
import hmac
import logging
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from cryptography.fernet import InvalidToken
from playwright.async_api import Error as BrowserError, Page

from . import schedule
from .config import Config
from .notify import Notifier
from .portal import BadCredentials, Portal, PortalError
from .schedule import ClassSpec
from .store import Store

log = logging.getLogger(__name__)

RETRY_SECONDS = 30
LATE_MINUTES = 10
REMINDERS = (0, 5, 10, 15, 30)  # Minutes before a class. 0 is off.
_USERNAME = re.compile(r"[A-Za-z0-9._@-]{3,64}")


class UserError(Exception):
    """A request that cannot be done, explained in Persian."""


@dataclass
class Runtime:
    """What the server is doing for one person right now."""
    state: str = "idle"  # idle, discovering, signing_in, waiting, in_class
    spec: ClassSpec | None = None
    since: float | None = None
    link: str | None = None
    page: Page | None = None
    task: asyncio.Task | None = None
    stop_reason: str = ""
    dismissed: set[tuple] = field(default_factory=set)
    reminded: tuple | None = None

    @property
    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def rest(self) -> None:
        self.state, self.spec, self.since, self.link, self.page = "idle", None, None, None, None


def _minutes(time: str) -> int:
    return int(time[:2]) * 60 + int(time[3:])


class Limiter:
    """Slows password guessing, which would also lock the person's university account."""

    def __init__(self, attempts: int = 5, window: float = 900):
        self._attempts, self._window = attempts, window
        self._failures: dict[str, deque] = defaultdict(deque)

    def check(self, *keys: str) -> None:
        now = time.monotonic()
        for key in keys:
            failures = self._failures.get(key)
            while failures and now - failures[0] > self._window:
                failures.popleft()
            if failures and len(failures) >= self._attempts:
                raise UserError("تلاش‌های ناموفق زیاد بود. پانزده دقیقه بعد دوباره امتحان کنید.")

    def fail(self, *keys: str) -> None:
        for key in keys:
            self._failures[key].append(time.monotonic())


class Core:
    def __init__(self, config: Config, store: Store, portal: Portal, notifier: Notifier,
                 clock: Callable[[], dt.datetime] = schedule.now_in_tehran):
        self.config, self.store, self.portal, self.notifier, self.clock = config, store, portal, notifier, clock
        self.runtimes: dict[int, Runtime] = defaultdict(Runtime)
        self.limiter = Limiter()
        self.bot_username = ""
        self._slots = asyncio.Semaphore(config.max_sessions)
        # Short visits have their own limit so sign-in still works while every class slot is taken.
        self._short_visits = asyncio.Semaphore(3)
        self._listeners: dict[int, set[asyncio.Event]] = defaultdict(set)

    # Live updates
    @contextlib.contextmanager
    def listen(self, user_id: int):
        event = asyncio.Event()
        self._listeners[user_id].add(event)
        try:
            yield event
        finally:
            self._listeners[user_id].discard(event)

    def changed(self, user_id: int) -> None:
        for event in self._listeners.get(user_id, ()):
            event.set()

    def _note(self, user_id: int, kind: str, text: str) -> None:
        self.notifier.emit(user_id, kind, text)
        self.changed(user_id)

    def _set(self, user_id: int, state: str) -> None:
        runtime = self.runtimes[user_id]
        if runtime.state != state:
            runtime.state, runtime.since = state, time.time()
            self.changed(user_id)

    # Accounts
    async def authenticate(self, username: str, password: str, invite: str | None, source: str) -> int:
        """Return the person's id. The university is the judge unless the saved password already matches.

        invite=None means the caller has checked it. Otherwise it is needed only for a new account.
        """
        username = schedule.normalize(username)
        if not _USERNAME.fullmatch(username) or not 1 <= len(password) <= 256:
            raise UserError("نام کاربری و گذرواژه را کامل وارد کنید.")
        keys = (f"user:{username.lower()}", f"source:{source}")
        self.limiter.check(*keys)
        user = self.store.user_named(username)
        if user and user["credentials_ok"] and hmac.compare_digest(
                self.store.password(user["id"]).encode(), password.encode()):
            return user["id"]
        if not user and invite is not None:
            self.check_invite(invite, source)
        try:
            async with self._short_visits, self.portal.visit(username, password, None) as visit:
                await visit.sign_in("LMS")
                state = await visit.state()
        except BadCredentials as error:
            self.limiter.fail(*keys)
            raise UserError(str(error)) from error
        except (PortalError, BrowserError) as error:
            log.warning("Sign-in could not finish: %s", type(error).__name__)
            raise UserError("سامانهٔ دانشگاه پاسخ نداد. کمی بعد دوباره امتحان کنید.") from error
        user_id = self.store.save_credentials(username, password)
        self.store.save_browser_state(user_id, state)
        if not self.store.classes(user_id):
            self.discover(user_id)
        self.changed(user_id)
        return user_id

    def check_invite(self, invite: str, source: str) -> None:
        self.limiter.check(f"source:{source}")
        if not hmac.compare_digest(invite.strip().encode(), self.config.invite_code.encode()):
            self.limiter.fail(f"source:{source}")
            raise UserError("کد دعوت درست نیست. آن را از مدیر این سرور بگیرید.")

    def storage_report(self, admin_id: int) -> dict:
        self._require_admin(admin_id)
        return self.store.check()

    def password_matches(self, admin_id: int, user_id: int, password: str) -> bool:
        """Compare a typed password with the saved one, which itself is never shown."""
        self._require_admin(admin_id)
        if self.store.user(user_id) is None:
            raise UserError("این حساب دیگر وجود ندارد.")
        key = f"compare:{user_id}"
        self.limiter.check(key)
        try:
            same = hmac.compare_digest(self.store.password(user_id).encode(), password.encode())
        except InvalidToken as error:
            raise UserError("گذرواژهٔ ذخیره‌شده باز نمی‌شود. احتمالاً APP_SECRET عوض شده است.") from error
        if not same:
            self.limiter.fail(key)
        return same

    def _require_admin(self, user_id: int) -> None:
        user = self.store.user(user_id)
        if user is None or not user["admin"]:
            raise UserError("این بخش فقط برای مدیر سرور است.")

    async def delete_account(self, user_id: int) -> None:
        await self.stop(user_id, "")
        self.store.delete_user(user_id)
        self.runtimes.pop(user_id, None)
        self.changed(user_id)

    def _visit(self, user_id: int):
        user = self.store.user(user_id)
        return self.portal.visit(user["username"], self.store.password(user_id), self.store.browser_state(user_id))

    def _require_credentials(self, user_id: int) -> None:
        if not self.store.user(user_id)["credentials_ok"]:
            raise UserError("گذرواژهٔ دانشگاه دیگر پذیرفته نمی‌شود. دوباره وارد شوید.")

    def _credentials_refused(self, user_id: int) -> None:
        # Stop here: repeating a wrong password can lock the university account.
        self.store.set_credentials_ok(user_id, False)
        self.store.save_browser_state(user_id, None)
        self._note(user_id, "problem", "سامانهٔ دانشگاه گذرواژه را نپذیرفت. ورود خودکار تا ثبت گذرواژهٔ جدید متوقف است.")

    # Timetable
    def save_class(self, user_id: int, spec: ClassSpec) -> int:
        spec = replace(spec, name=" ".join(spec.name.split()), days=tuple(dict.fromkeys(spec.days)))
        if problem := schedule.validate(spec):
            raise UserError(problem)
        classes = self.store.classes(user_id)
        if spec.id and spec.id not in {c.id for c in classes}:
            raise UserError("این کلاس دیگر در برنامه نیست.")
        if not spec.id and len(classes) >= 100:
            raise UserError("تعداد کلاس‌ها به سقف رسیده است.")
        class_id = self.store.save_class(user_id, spec)
        self.changed(user_id)
        return class_id

    def change_class(self, user_id: int, class_id: int, **changes) -> ClassSpec:
        spec = next((c for c in self.store.classes(user_id) if c.id == class_id), None)
        if spec is None:
            raise UserError("این کلاس دیگر در برنامه نیست.")
        spec = replace(spec, **changes)
        self.save_class(user_id, spec)
        return spec

    def delete_class(self, user_id: int, class_id: int) -> None:
        self.store.delete_class(user_id, class_id)
        self.changed(user_id)

    def discover(self, user_id: int) -> None:
        self._require_credentials(user_id)
        runtime = self.runtimes[user_id]
        if runtime.busy:
            raise UserError("دریافت برنامه در حال انجام است." if runtime.state == "discovering"
                            else "تا پایان کلاس جاری صبر کنید یا از آن خارج شوید.")
        self._set(user_id, "discovering")
        runtime.task = asyncio.create_task(self._discover(user_id, runtime))

    async def _discover(self, user_id: int, runtime: Runtime) -> None:
        try:
            async with asyncio.timeout(150), self._short_visits, self._visit(user_id) as visit:
                runtime.page = visit.page
                await visit.sign_in("LMS")
                self.store.save_browser_state(user_id, await visit.state())
                found = await visit.courses()
            if not found:
                raise PortalError("هیچ درسی با ساعت برگزاری در سامانه پیدا نشد.")
            self._merge(user_id, found)
            self._note(user_id, "discovered", f"برنامهٔ نیمسال جاری دریافت شد: {len(found)} جلسهٔ هفتگی. "
                       "درس‌هایی که در آن‌ها دستیار هستید اضافه نمی‌شوند.")
        except BadCredentials:
            self._credentials_refused(user_id)
        except PortalError as error:
            self._note(user_id, "problem", f"دریافت برنامه انجام نشد. {error}")
        except (BrowserError, TimeoutError) as error:
            log.warning("Discovery failed: %s", type(error).__name__)
            self._note(user_id, "problem", "دریافت برنامه انجام نشد. سامانهٔ دانشگاه پاسخ نداد.")
        finally:
            runtime.rest()
            self.changed(user_id)

    def _merge(self, user_id: int, found: list[ClassSpec]) -> None:
        """Refresh discovered classes, keeping the person's platform and on/off choices."""
        previous = self.store.classes(user_id)
        kept = set()
        for spec in found:
            old = next((c for c in previous if c.id not in kept and (c.start, c.end) == (spec.start, spec.end) and (
                c.url == spec.url or (not c.url and set(c.days) == set(spec.days)
                                      and schedule.normalize(c.name) == schedule.normalize(spec.name)))), None)
            if old:
                kept.add(old.id)
                spec = replace(spec, id=old.id, platform=old.platform, enabled=old.enabled)
            self.store.save_class(user_id, spec)
        for old in previous:
            # Classes the person added by hand have no address and stay.
            if old.id not in kept and old.url:
                self.store.delete_class(user_id, old.id)

    # Attendance
    def _occurrence(self, spec: ClassSpec) -> tuple:
        return spec.id, spec.start, self.clock().date()

    async def run(self) -> None:
        """Check every timetable at the start of each minute, and once right away."""
        while True:
            for user in self.store.users():
                try:
                    self.remind(user["id"])
                    await self.tick(user["id"])
                except Exception:
                    log.exception("Timetable check failed")
            await asyncio.sleep(60 - time.time() % 60 + 0.05)

    def set_reminder(self, user_id: int, minutes: int) -> None:
        if minutes not in REMINDERS:
            raise UserError("این زمان یادآوری در دسترس نیست.")
        self.store.set_reminder(user_id, minutes)
        self.changed(user_id)

    def remind(self, user_id: int) -> None:
        user, runtime, now = self.store.user(user_id), self.runtimes[user_id], self.clock()
        spec = schedule.next_class_today([c for c in self.store.classes(user_id) if c.enabled], now)
        if not spec:
            return
        left = _minutes(spec.start) - _minutes(now.strftime("%H:%M"))
        if left <= user["reminder"] and runtime.reminded != self._occurrence(spec):
            runtime.reminded = self._occurrence(spec)
            plan = ("سر ساعت شما را وارد می‌کنم." if user["automation"] and user["credentials_ok"]
                    else "ورود خودکار خاموش است؛ خودتان وارد شوید.")
            self._note(user_id, "reminder", f"«{spec.name}» {left} دقیقهٔ دیگر، ساعت {spec.start}، شروع می‌شود. {plan}")

    async def screenshot(self, user_id: int) -> bytes | None:
        """What the server's browser shows right now, or None when nothing is open."""
        page = self.runtimes[user_id].page
        if page is None or page.is_closed():
            return None
        try:
            return await page.screenshot(type="jpeg", quality=55, timeout=5000)
        except BrowserError:
            return None

    async def tick(self, user_id: int) -> None:
        user, runtime, now = self.store.user(user_id), self.runtimes[user_id], self.clock()
        if user is None or runtime.state == "discovering":
            return
        active = schedule.active_class([c for c in self.store.classes(user_id) if c.enabled], now)
        if runtime.busy:
            spec = runtime.spec
            if active and spec and active.same_session(spec):
                return
            over = spec is None or now >= spec.ends_at(now)
            await self.stop(user_id, "ساعت کلاس تمام شد" if over else "برنامهٔ کلاس تغییر کرد")
        if active and user["automation"] and user["credentials_ok"] \
                and self._occurrence(active) not in runtime.dismissed:
            self._start(user_id, active)

    def _start(self, user_id: int, spec: ClassSpec) -> None:
        runtime = self.runtimes[user_id]
        today = self.clock().date()
        runtime.dismissed = {key for key in runtime.dismissed if key[2] == today}
        runtime.spec, runtime.stop_reason = spec, ""
        self._set(user_id, "signing_in")
        runtime.task = asyncio.create_task(self._attend(user_id, runtime, spec))

    async def stop(self, user_id: int, reason: str) -> None:
        runtime = self.runtimes[user_id]
        if runtime.busy:
            runtime.stop_reason = reason
            runtime.task.cancel()
            await asyncio.gather(runtime.task, return_exceptions=True)

    async def join_now(self, user_id: int) -> ClassSpec:
        self._require_credentials(user_id)
        runtime, now = self.runtimes[user_id], self.clock()
        if runtime.state == "discovering":
            raise UserError("تا پایان دریافت برنامه صبر کنید.")
        spec = self._current(user_id, now, enabled_only=True)
        if runtime.busy and runtime.state == "in_class" and spec.same_session(runtime.spec):
            raise UserError("همین حالا در کلاس هستید.")
        await self.stop(user_id, "تلاش دوباره برای ورود")
        runtime.dismissed.discard(self._occurrence(spec))
        self._start(user_id, spec)
        return spec

    async def leave(self, user_id: int) -> None:
        runtime = self.runtimes[user_id]
        if not runtime.busy:
            raise UserError("الان در کلاسی نیستید.")
        if runtime.spec:
            runtime.dismissed.add(self._occurrence(runtime.spec))
        await self.stop(user_id, "به درخواست شما")

    async def skip(self, user_id: int, spec: ClassSpec) -> None:
        """Stay out of today's meeting of this class unless the person joins by hand."""
        running = self.runtimes[user_id].spec
        if running and running.id == spec.id:
            await self.leave(user_id)
        self.runtimes[user_id].dismissed.add(self._occurrence(spec))
        self._note(user_id, "log", f"امروز به «{spec.name}» وارد نمی‌شوم. با «پیوستن به کلاس» برمی‌گردد.")

    async def set_automation(self, user_id: int, on: bool) -> None:
        self.store.set_automation(user_id, on)
        self._note(user_id, "log", "ورود خودکار روشن شد." if on else "ورود خودکار خاموش شد.")
        if on:
            await self.tick(user_id)
        elif self.runtimes[user_id].state != "discovering":
            await self.stop(user_id, "ورود خودکار خاموش شد")

    def _current(self, user_id: int, now: dt.datetime, enabled_only: bool) -> ClassSpec:
        classes = self.store.classes(user_id)
        enabled = [c for c in classes if c.enabled]
        spec = schedule.active_class(enabled, now) or (None if enabled_only else schedule.active_class(classes, now))
        if spec:
            return spec
        upcoming = schedule.next_class_today(enabled if enabled_only else classes, now)
        raise UserError(f"الان کلاسی ندارید. کلاس بعدی: {upcoming.name}، ساعت {upcoming.start}." if upcoming
                        else "الان کلاسی ندارید و امروز کلاس دیگری هم در برنامه نیست.")

    async def personal_link(self, user_id: int) -> tuple[ClassSpec, str]:
        """The signed address that lets this person enter the running class on their own device."""
        self._require_credentials(user_id)
        spec, runtime = self._current(user_id, self.clock(), enabled_only=False), self.runtimes[user_id]
        if runtime.state == "in_class" and runtime.link and spec.same_session(runtime.spec):
            return spec, runtime.link
        try:
            async with asyncio.timeout(120), self._short_visits, self._visit(user_id) as visit:
                await visit.sign_in(spec.platform)
                link = await visit.personal_link(spec)
        except BadCredentials as error:
            self._credentials_refused(user_id)
            raise UserError(str(error)) from error
        except PortalError as error:
            raise UserError(str(error)) from error
        except (BrowserError, TimeoutError) as error:
            raise UserError("سامانهٔ دانشگاه پاسخ نداد. دوباره امتحان کنید.") from error
        self._note(user_id, "log", f"لینک ورود شخصی برای «{spec.name}» ساخته شد.")
        return spec, link

    async def _attend(self, user_id: int, runtime: Runtime, spec: ClassSpec) -> None:
        now = self.clock()
        ends = spec.ends_at(now)
        entered_at: float | None = None
        warned = attended = False

        def waiting() -> None:
            nonlocal warned
            self._set(user_id, "waiting")
            if not warned and self.clock() - now >= dt.timedelta(minutes=LATE_MINUTES):
                warned = True
                self._note(user_id, "problem", f"هنوز نتوانسته‌ام وارد «{spec.name}» شوم. شاید جلسه شروع نشده باشد. تلاش ادامه دارد.")

        def left(reason: str) -> None:
            nonlocal entered_at
            if entered_at is not None:
                minutes = round((time.time() - entered_at) / 60)
                entered_at = None
                at = self.clock().strftime("%H:%M")
                self._note(user_id, "left", f"ساعت {at} از «{spec.name}» خارج شدید: {reason}. مدت حضور: {minutes} دقیقه.")

        self._note(user_id, "log", f"زمان «{spec.name}» است. در حال ورود…")
        try:
            async with asyncio.timeout((ends - now).total_seconds()), self._slots:
                while True:
                    try:
                        async with self._visit(user_id) as visit:
                            self._set(user_id, "signing_in")
                            runtime.page = visit.page
                            await visit.sign_in(spec.platform)
                            self.store.save_browser_state(user_id, await visit.state())
                            page = runtime.page = await visit.join(spec, waiting)
                            runtime.link = visit.link
                            audio = await visit.connect_audio(page)
                            outcome = None if audio else await visit.outcome(page)
                            if outcome is None:
                                entered_at, attended = time.time(), True
                                self._set(user_id, "in_class")
                                sound = "" if audio else " اتصال صدا تأیید نشد."
                                at = self.clock().strftime("%H:%M")
                                self._note(user_id, "entered", f"ساعت {at} وارد «{spec.name}» شدید.{sound}")
                                outcome = await visit.watch(page)
                        if outcome == "removed":
                            left("از جلسه خارج شدید یا از دستگاه دیگری وارد شدید")
                            runtime.dismissed.add(self._occurrence(spec))
                            return
                        left("استاد جلسه را تمام کرد" if outcome == "ended" else "ارتباط قطع شد و دوباره تلاش می‌کنم")
                    except BadCredentials:
                        self._credentials_refused(user_id)
                        return
                    except PortalError as error:
                        left("ارتباط قطع شد")
                        self._note(user_id, "log", str(error))
                    except BrowserError as error:
                        log.warning("Class page failed: %s", type(error).__name__)
                        left("ارتباط قطع شد و دوباره تلاش می‌کنم")
                    waiting()
                    runtime.link = runtime.page = None
                    await asyncio.sleep(RETRY_SECONDS)
        except TimeoutError:
            left("ساعت کلاس تمام شد")
            if not attended:
                self._note(user_id, "problem", f"ساعت «{spec.name}» تمام شد و ورود انجام نشد.")
        finally:
            left(runtime.stop_reason or "سرور متوقف شد")
            runtime.rest()
            self.changed(user_id)

    async def close(self) -> None:
        for user_id in list(self.runtimes):
            await self.stop(user_id, "سرور متوقف شد")
        await self.notifier.close()
        await self.portal.close()

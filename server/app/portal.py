"""Drives the university portals in headless Chromium."""
import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, Error as BrowserError, Page, async_playwright

from . import pages
from .schedule import ClassSpec, is_course_url, normalize, parse_schedule

log = logging.getLogger(__name__)

LMS_DASHBOARD = "https://lmshome.aut.ac.ir/panel/dashboard"
NIMA_DASHBOARD = "https://lms.aut.ac.ir/users-panel/announcements-list"
CAS_HOSTS = {"accounts.aut.ac.ir", "cas.aut.ac.ir"}
CLIENT_PATHS = {"html5client", "fararoom4aut"}
SIGN_IN_SECONDS = 90
JOIN_RETRY_SECONDS = 30


class PortalError(Exception):
    """Something the person can be told about, in Persian."""


class BadCredentials(PortalError):
    pass


def is_client_page(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and any(part in CLIENT_PATHS for part in parts.path.split("/"))


def is_join_link(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.path.endswith("/bigbluebutton/api/join")


def _semester(url: str) -> int:
    """4051 in /panel/myLesson/4051/3106183/02 is the first semester of 1405."""
    code = urlsplit(url).path.split("/")[3]
    return int(code) if code.isdecimal() else 0


def place(url: str) -> str:
    """Name the page a URL belongs to. Hosts are matched exactly: credentials depend on it."""
    if is_client_page(url):
        return "client"
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if parts.scheme != "https":
        return "other"
    if parts.netloc in CAS_HOSTS and (path == "/cas" or path.startswith("/cas/")):
        return "cas"
    if parts.netloc == "lmshome.aut.ac.ir":
        if path in ("/panel/dashboard", "/panel/home"):
            return "lms"
        return {"": "lms_landing", "/login": "lms_login", "/login/index.php": "nima_login"}.get(path, "other")
    # NIMA signs people in through the Moodle site on courses.aut.ac.ir.
    if parts.netloc in ("lms.aut.ac.ir", "courses.aut.ac.ir") and path == "/login/index.php":
        return "nima_login"
    if parts.netloc == "lms.aut.ac.ir":
        return "nima" if "panel" in path or "dashboard" in path else "other"
    return "other"


class Portal:
    """One shared browser. Every person gets an isolated context with their own cookies."""

    def __init__(self, chromium_path: str = ""):
        self._path = chromium_path
        self._playwright = None
        self._browser = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self):
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                if self._playwright is None:
                    self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    executable_path=self._path or None,
                    args=["--autoplay-policy=no-user-gesture-required", "--mute-audio", "--disable-dev-shm-usage"],
                )
            return self._browser

    async def close(self) -> None:
        with contextlib.suppress(BrowserError):
            if self._browser:
                await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def prepare(self, context: BrowserContext) -> None:
        """Tests replace this to serve the portals from fixtures."""

    @contextlib.asynccontextmanager
    async def visit(self, username: str, password: str, state: dict | None):
        browser = await self._ensure_browser()
        context = await browser.new_context(
            storage_state=state, locale="fa-IR", timezone_id="Asia/Tehran",
            viewport={"width": 1280, "height": 800},
        )
        try:
            await self.prepare(context)
            yield Visit(context, await context.new_page(), username, password)
        finally:
            with contextlib.suppress(BrowserError):
                await context.close()


class Visit:
    def __init__(self, context: BrowserContext, page: Page, username: str, password: str):
        self.context = context
        self.page = page
        self.link: str | None = None
        self._username = username
        self._password = password
        context.on("request", self._remember_link)

    def _remember_link(self, request) -> None:
        # The signed join address opens the class on another device. Keep it over the client address
        # it redirects to, which can depend on this browser's cookies.
        if is_join_link(request.url):
            self.link = request.url
        elif self.link is None and is_client_page(request.url) and request.is_navigation_request():
            self.link = request.url

    async def _run(self, page: Page, script: str, args: dict | None = None):
        try:
            return await page.evaluate(script, args or {})
        except BrowserError:
            if page.is_closed():
                raise
            return None  # The page navigated while the script ran.

    async def _goto(self, url: str) -> None:
        try:
            await self.page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except BrowserError as error:
            # A redirect can interrupt a navigation that is still making progress.
            if "interrupted by another navigation" not in str(error) and "ERR_ABORTED" not in str(error):
                raise PortalError("سامانهٔ دانشگاه پاسخ نمی‌دهد.") from error

    async def _poll(self, script: str, args: dict | None, seconds: float):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if (result := await self._run(self.page, script, args)) is not None:
                return result
            await asyncio.sleep(0.5)
        return None

    async def sign_in(self, platform: str) -> None:
        """Finish on the platform's dashboard, submitting the password at most once."""
        target, dashboard = ("nima", NIMA_DASHBOARD) if platform == "NIMA" else ("lms", LMS_DASHBOARD)
        submitted = False
        await self._goto(dashboard)
        deadline = time.monotonic() + SIGN_IN_SECONDS
        while time.monotonic() < deadline:
            here = place(self.page.url)
            if here == target:
                return
            if here == "lms_landing":
                await self._run(self.page, pages.OPEN_LOGIN)
            elif here == "lms_login":
                await self._run(self.page, pages.OPEN_SSO)
            elif here == "nima_login":
                await self._run(self.page, pages.OPEN_NIMA_SSO)
            elif here == "cas":
                result = await self._run(self.page, pages.SUBMIT_CREDENTIALS, {
                    "username": self._username, "password": self._password, "submitted": submitted})
                if result and "rejected" in result:
                    raise BadCredentials("سامانهٔ دانشگاه نام کاربری یا گذرواژه را نپذیرفت.")
                submitted = submitted or bool(result)
            elif here in ("lms", "nima"):
                await self._goto(dashboard)
            await asyncio.sleep(0.5)
        raise PortalError("ورود به سامانهٔ دانشگاه بیش از حد طول کشید.")

    async def courses(self, assisting: bool = False) -> list[ClassSpec]:
        """Read this semester's timetable from the LMS dashboard. Call after signing in to the LMS.

        The dashboard also lists courses the person is a teaching assistant for. They are left out unless asked for.
        """
        rows = await self._poll(pages.READ_COURSES, None, 20)
        if not rows:
            raise PortalError("درسی در پیشخوان سامانه پیدا نشد.")
        rows = [row for row in rows if row["name"] and is_course_url(row["url"])]
        latest = max((_semester(row["url"]) for row in rows), default=0)
        found: dict[tuple, list[str]] = {}
        for row in rows:
            if _semester(row["url"]) == latest and (assisting or not row["assisting"]):
                for day, start, end in parse_schedule(row["schedule"]):
                    found.setdefault((row["name"], row["url"], start, end), []).append(day)
        return [ClassSpec(name, tuple(days), start, end, "LMS", url)
                for (name, url, start, end), days in found.items()]

    async def _open_class(self, spec: ClassSpec) -> None:
        if spec.platform == "NIMA":
            await self._goto(NIMA_DASHBOARD)
            return
        url = spec.url
        if not url:
            name = normalize(spec.name)
            candidates = [c for c in await self.courses(assisting=True) if normalize(c.name) == name]
            if len({c.url for c in candidates}) > 1:
                candidates = [c for c in candidates
                              if (c.start, c.end) == (spec.start, spec.end) and set(c.days) & set(spec.days)]
            if len({c.url for c in candidates}) != 1:
                raise PortalError(f"درس «{spec.name}» در پیشخوان سامانه پیدا نشد.")
            url = candidates[0].url
        if not is_course_url(url):
            raise PortalError("نشانی درس معتبر نیست.")
        await self._goto(url)

    def _client_page(self) -> Page | None:
        return next((p for p in self.context.pages if not p.is_closed() and is_client_page(p.url)), None)

    async def join(self, spec: ClassSpec, waiting: Callable[[], None] = lambda: None) -> Page:
        """Wait for the instructor, then enter. Runs until the caller cancels it."""
        args = {"platform": spec.platform, "start": spec.start, "name": spec.name}
        while True:
            await self._open_class(spec)
            if place(self.page.url) in ("lms_landing", "lms_login", "nima_login", "cas"):
                await self.sign_in(spec.platform)
                continue
            waiting()
            if await self._poll(pages.JOIN_SESSION, args, JOIN_RETRY_SECONDS):
                deadline = time.monotonic() + JOIN_RETRY_SECONDS
                while time.monotonic() < deadline:
                    if page := self._client_page():
                        return page
                    await asyncio.sleep(0.25)

    async def personal_link(self, spec: ClassSpec) -> str:
        """Get the address that opens the class as this person, without entering from the server."""
        async def block_client(route):
            await route.abort()

        # The redirect itself still happens; without its scripts the client never connects.
        await self.context.route(is_client_page, block_client)
        joining = asyncio.create_task(self.join(spec))
        try:
            deadline = time.monotonic() + JOIN_RETRY_SECONDS + 15
            while time.monotonic() < deadline:
                if self.link:
                    return self.link
                if joining.done():
                    joining.result()
                await asyncio.sleep(0.1)
        finally:
            joining.cancel()
            await asyncio.gather(joining, return_exceptions=True)
        raise PortalError("استاد هنوز جلسه را شروع نکرده است. چند دقیقهٔ دیگر دوباره امتحان کنید.")

    async def connect_audio(self, page: Page, seconds: float = 60) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not page.is_closed() and is_client_page(page.url):
            if await self._run(page, pages.MEETING_STATE):
                return False
            if await self._run(page, pages.CONNECT_AUDIO):
                return True
            await asyncio.sleep(0.5)
        return False

    async def outcome(self, page: Page) -> str | None:
        """None while the class page is open, otherwise how it closed."""
        if page.is_closed() or not is_client_page(page.url):
            return "lost"
        return await self._run(page, pages.MEETING_STATE)

    async def watch(self, page: Page) -> str:
        """Block while the class is open. Returns "ended", "removed" or "lost"."""
        crashed = asyncio.Event()
        page.on("crash", lambda _: crashed.set())
        while not crashed.is_set() and not page.is_closed() and is_client_page(page.url):
            if state := await self._run(page, pages.MEETING_STATE):
                return state
            await self._run(page, pages.CONNECT_AUDIO)  # Reconnects if the meeting drops the audio.
            await asyncio.sleep(3)
        return "lost"

    async def state(self) -> dict:
        return await self.context.storage_state()

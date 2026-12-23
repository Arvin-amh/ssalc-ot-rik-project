"""Run the web app against the stand-in university, without an account or network access.

    python tests/demo.py        then open http://localhost:8123

Sign in with 9931000 / correct-password / demo-invite. The clock starts on a Saturday at 10:40, during a class.
"""
import asyncio
import contextlib
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]

import uvicorn  # noqa: E402

from app.api import create_app  # noqa: E402
from app.config import Config  # noqa: E402
from app.core import Core  # noqa: E402
from app.notify import Notifier  # noqa: E402
from app.schedule import TEHRAN, ClassSpec, now_in_tehran  # noqa: E402
from app.store import Store  # noqa: E402
from university import PASSWORD, USERNAME, University  # noqa: E402


def main() -> None:
    shift = dt.datetime(2026, 12, 19, 10, 40, tzinfo=TEHRAN) - now_in_tehran()
    config = Config(secret="demo" * 8, invite_code="demo-invite", public_url="http://localhost:8123")
    store = Store(Path(tempfile.mkdtemp()) / "demo.db", config.secret)
    user = store.save_credentials(USERNAME, PASSWORD)
    for name, days, start, end, platform in (
        ("آزمایشگاه شبکه", ("sat",), "08:00", "09:30", "NIMA"),
        ("شبکه‌های کامپیوتری", ("sat", "mon"), "10:00", "12:00", "LMS"),
        ("برنامه‌سازی موبایل", ("sat", "mon"), "13:30", "15:00", "LMS"),
        ("مبانی هوش محاسباتی", ("sun", "tue"), "18:00", "19:30", "LMS"),
    ):
        store.save_class(user, ClassSpec(name, days, start, end, platform))
    store.set_automation(user, False)
    store.set_admin(user, True)
    core = Core(config, store, University(os.environ.get("CHROMIUM_PATH", "")), Notifier(store, config),
                lambda: now_in_tehran() + shift)

    @contextlib.asynccontextmanager
    async def lifespan(_):
        job = asyncio.create_task(core.run())
        yield
        job.cancel()
        await core.close()

    uvicorn.run(create_app(core, lifespan), port=8123, access_log=False, timeout_graceful_shutdown=1)


if __name__ == "__main__":
    main()

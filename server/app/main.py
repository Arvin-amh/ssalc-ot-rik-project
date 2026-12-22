"""Entry point: python -m app.main"""
import asyncio
import contextlib
import logging
import os

import uvicorn

from . import config
from .api import create_app
from .bot import run_bot
from .core import Core
from .notify import Notifier
from .portal import Portal
from .store import Store


def build() -> Core:
    settings = config.load()
    store = Store(settings.data_dir / "classes.db", settings.secret)
    return Core(settings, store, Portal(settings.chromium_path), Notifier(store, settings))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    core = build()

    @contextlib.asynccontextmanager
    async def lifespan(_):
        jobs = [asyncio.create_task(core.run())]
        if core.config.telegram_token:
            jobs.append(asyncio.create_task(run_bot(core)))
        yield
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await core.close()

    uvicorn.run(
        create_app(core, lifespan), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
        access_log=False, timeout_graceful_shutdown=3,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )


if __name__ == "__main__":
    main()

"""Records activity and delivers it to web push and Telegram."""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02, b64urlencode
from pywebpush import WebPushException, webpush

from .config import Config
from .store import Store

log = logging.getLogger(__name__)

# The server posts to whatever address a browser hands it, so accept only real push services.
PUSH_HOSTS = ("googleapis.com", "push.apple.com", "push.services.mozilla.com", "notify.windows.com")
# Everything else is only written to the activity log.
DELIVERED = {"entered", "left", "problem", "discovered", "reminder"}


def is_push_endpoint(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and parts.port in (None, 443) and any(
        host == allowed or host.endswith("." + allowed) for allowed in PUSH_HOSTS)


class Notifier:
    def __init__(self, store: Store, config: Config):
        self.store = store
        self.config = config
        self.telegram: Callable[[int, str, str], Awaitable[None]] | None = None
        self._tasks: set[asyncio.Task] = set()
        pem = store.setting("vapid")
        if pem is None:
            vapid = Vapid02()
            vapid.generate_keys()
            pem = vapid.private_pem().decode()
            store.save_setting("vapid", pem)
        self._vapid = Vapid02.from_pem(pem.encode())
        self.public_key = b64urlencode(self._vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))

    def emit(self, user_id: int, kind: str, text: str) -> None:
        self.store.add_event(user_id, kind, text)
        if kind in DELIVERED:
            task = asyncio.create_task(self._deliver(user_id, kind, text))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _deliver(self, user_id: int, kind: str, text: str) -> None:
        sends = [asyncio.to_thread(self._push, target, kind, text) for target in self.store.push_targets(user_id)]
        if self.telegram:
            sends += [self.telegram(chat_id, kind, text) for chat_id in self.store.chats(user_id)]
        targets = [t["endpoint"] for t in self.store.push_targets(user_id)]
        for index, result in enumerate(await asyncio.gather(*sends, return_exceptions=True)):
            if result == "gone":
                self.store.remove_push(targets[index])
            elif isinstance(result, Exception):
                log.warning("Notification failed: %s", type(result).__name__)

    def _push(self, subscription: dict, kind: str, text: str) -> str | None:
        session = requests.Session()
        if self.config.outbound_proxy:
            session.proxies = {"https": self.config.outbound_proxy}
        # Apple rejects a contact that is not a real https or mailto address.
        contact = self.config.public_url if self.config.secure else "mailto:admin@example.com"
        try:
            webpush(subscription, json.dumps({"kind": kind, "body": text}), vapid_private_key=self._vapid,
                    vapid_claims={"sub": contact}, ttl=1800, timeout=15, requests_session=session,
                    headers={"Urgency": "high"})
        except WebPushException as error:
            if error.response is not None and error.response.status_code in (404, 410):
                return "gone"
            raise
        return None

    async def close(self) -> None:
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=10)

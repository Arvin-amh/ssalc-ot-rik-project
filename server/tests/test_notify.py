import json

import http_ece
import pytest
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import b64urldecode, b64urlencode

from app.config import Config
from app.notify import Notifier
from app.store import Store

ENDPOINT = "https://web.push.apple.com/device"


@pytest.fixture
def push_service(monkeypatch):
    """Records what would reach the push service and answers with a chosen status."""
    service = {"status": 201, "requests": []}

    def post(_, url, **request):
        service["requests"].append((url, request))
        response = requests.Response()
        response.status_code = service["status"]
        return response
    monkeypatch.setattr(requests.Session, "post", post)
    return service


@pytest.fixture
def setup():
    store = Store(":memory:", "s" * 32)
    user = store.save_credentials("student", "pw")
    device = ec.generate_private_key(ec.SECP256R1())
    public = device.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    store.add_push(user, {"endpoint": ENDPOINT, "keys": {"p256dh": b64urlencode(public), "auth": b64urlencode(auth)}})
    notifier = Notifier(store, Config("s" * 32, "invite", public_url="https://class.example"))
    return notifier, store, user, device, auth


async def test_the_device_can_read_the_alert(push_service, setup):
    notifier, store, user, device, auth = setup
    messages = []

    async def telegram(chat, kind, text):
        messages.append((chat, kind, text))
    notifier.telegram = telegram
    store.link_chat(77, user)
    notifier.emit(user, "entered", "وارد کلاس شدید")
    notifier.emit(user, "log", "فقط در گزارش")
    await notifier.close()
    [(url, request)] = push_service["requests"]
    assert url == ENDPOINT
    body = http_ece.decrypt(request["data"], private_key=device, auth_secret=auth, version="aes128gcm")
    assert json.loads(body) == {"kind": "entered", "body": "وارد کلاس شدید"}
    claims = json.loads(b64urldecode(request["headers"]["Authorization"].split("t=")[1].split(",")[0].split(".")[1].encode()))
    assert claims["aud"] == "https://web.push.apple.com" and claims["sub"] == "https://class.example"
    assert messages == [(77, "entered", "وارد کلاس شدید")]
    assert len(store.events(user)) == 2


@pytest.mark.parametrize("status, kept", [(410, 0), (500, 1)])
async def test_forgets_only_devices_that_unsubscribed(push_service, setup, status, kept):
    notifier, store, user, *_ = setup
    push_service["status"] = status
    notifier.emit(user, "left", "خروج")
    await notifier.close()
    assert len(store.push_targets(user)) == kept


def test_the_push_key_survives_a_restart(setup):
    notifier, store, *_ = setup
    assert Notifier(store, notifier.config).public_key == notifier.public_key

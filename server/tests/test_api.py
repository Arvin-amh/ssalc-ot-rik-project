import httpx
import pytest

from app.api import create_app
from app.notify import is_push_endpoint
from app.schedule import ClassSpec
from conftest import INVITE
from university import PASSWORD, USERNAME

CLASS = {"name": "شبکه", "days": ["fri"], "start": "10:00", "end": "12:00"}


@pytest.fixture
async def client(core):
    transport = httpx.ASGITransport(create_app(core))
    async with httpx.AsyncClient(transport=transport, base_url="https://class.example",
                                 headers={"X-Requested-With": "class-runner"}) as value:
        yield value


async def sign_in(client, **extra):
    return await client.post("/api/login", json={"username": USERNAME, "password": PASSWORD} | extra)


async def test_sign_up_needs_terms_and_invite(client):
    assert "شرایط" in (await sign_in(client, invite=INVITE)).json()["detail"]
    assert "کد دعوت" in (await sign_in(client, accept_terms=True)).json()["detail"]
    response = await sign_in(client, accept_terms=True, invite=INVITE)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie
    assert PASSWORD not in response.text


async def test_private_routes_need_a_session(client):
    for method, path in (("GET", "/api/state"), ("GET", "/api/stream"), ("GET", "/api/screen"), ("POST", "/api/link"),
                         ("POST", "/api/join"), ("DELETE", "/api/account"), ("POST", "/api/telegram")):
        assert (await client.request(method, path)).status_code == 401, path


async def test_forged_requests_are_refused(client, member):
    await sign_in(client)
    response = await client.post("/api/logout", headers={"X-Requested-With": ""})
    assert response.status_code == 403
    assert (await client.get("/api/state")).status_code == 200


async def test_manages_classes(client, core, member):
    assert (await sign_in(client)).status_code == 200
    class_id = (await client.post("/api/classes", json=CLASS)).json()["id"]
    assert (await client.put(f"/api/classes/{class_id}", json=CLASS | {"platform": "NIMA"})).status_code == 200
    assert (await client.get("/api/state")).json()["classes"][0]["platform"] == "NIMA"
    bad = await client.post("/api/classes", json=CLASS | {"end": "09:00"})
    assert (bad.status_code, bad.json()["detail"]) == (400, "پایان باید بعد از شروع باشد.")
    stranger = core.store.save_credentials("someone", "x")
    other = core.save_class(stranger, ClassSpec("خصوصی", ("fri",), "10:00", "12:00"))
    assert (await client.put(f"/api/classes/{other}", json=CLASS)).status_code == 400
    await client.delete(f"/api/classes/{other}")
    assert core.store.classes(stranger)[0].name == "خصوصی"
    await client.delete(f"/api/classes/{class_id}")
    assert (await client.get("/api/state")).json()["classes"] == []


async def test_bot_link_signs_in_once(client, core, member):
    token = core.store.issue_token(member, "login", 60)
    assert (await client.post("/api/login/link", json={"token": token})).status_code == 200
    assert (await client.get("/api/state")).status_code == 200
    assert (await client.post("/api/login/link", json={"token": token})).status_code == 400


async def test_logout_ends_the_session_on_the_server(client, member):
    await sign_in(client)
    cookie = client.cookies["session"]
    await client.post("/api/logout")
    client.cookies.set("session", cookie)
    assert (await client.get("/api/state")).status_code == 401


async def test_push_addresses_are_limited_to_push_services(client, core, member):
    await sign_in(client)
    keys = {"p256dh": "a", "auth": "b"}
    refused = await client.post("/api/push", json={"endpoint": "https://169.254.169.254/latest", "keys": keys})
    assert refused.status_code == 400
    endpoint = "https://web.push.apple.com/abc"
    assert (await client.post("/api/push", json={"endpoint": endpoint, "keys": keys})).status_code == 200
    assert len(core.store.push_targets(member)) == 1
    await client.post("/api/push/remove", json={"endpoint": endpoint})
    assert core.store.push_targets(member) == []


@pytest.mark.parametrize("url, valid", [
    ("https://fcm.googleapis.com/fcm/send/x", True), ("https://updates.push.services.mozilla.com/x", True),
    ("http://web.push.apple.com/x", False), ("https://web.push.apple.com:8443/x", False),
    ("https://evilgoogleapis.com/x", False), ("https://web.push.apple.com@10.0.0.1/x", False),
])
def test_push_hosts(url, valid):
    assert is_push_endpoint(url) is valid


async def test_headers(client):
    response = await client.get("/api/state")
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


async def test_only_admins_see_the_storage_check(client, core, member):
    await sign_in(client)
    compare = f"/api/admin/accounts/{member}/compare"
    assert (await client.get("/api/admin")).status_code == 400
    assert (await client.post(compare, json={"password": PASSWORD})).status_code == 400
    core.store.set_admin(member, True)
    response = await client.get("/api/admin")
    assert response.json()["accounts"][0]["username"] == USERNAME and PASSWORD not in response.text
    assert (await client.post(compare, json={"password": PASSWORD})).json() == {"same": True}
    for _ in range(5):
        assert (await client.post(compare, json={"password": "guess"})).json() == {"same": False}
    assert "تلاش" in (await client.post(compare, json={"password": PASSWORD})).json()["detail"]

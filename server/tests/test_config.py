import pytest

from app.config import load

GOOD = {"APP_SECRET": "s" * 64, "INVITE_CODE": "invite-code", "TELEGRAM_BOT_TOKEN": "123:" + "a" * 35}


@pytest.mark.parametrize("change, problem", [
    ({"APP_SECRET": "short"}, "APP_SECRET"), ({"INVITE_CODE": ""}, "INVITE_CODE"),
    ({"TELEGRAM_BOT_TOKEN": "nonsense"}, "TELEGRAM_BOT_TOKEN"),
    ({"TELEGRAM_API_URL": "http://relay.example"}, "TELEGRAM_API_URL"),
])
def test_unsafe_settings_stop_the_server(monkeypatch, change, problem):
    for name, value in (GOOD | change).items():
        monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit, match=problem):
        load()


def test_bot_is_optional(monkeypatch):
    for name, value in (GOOD | {"TELEGRAM_BOT_TOKEN": "", "PUBLIC_URL": "https://a.example/"}).items():
        monkeypatch.setenv(name, value)
    assert load().telegram_token == "" and load().secure and load().public_url == "https://a.example"


@pytest.mark.parametrize("value, used", [("", "https://api.telegram.org"), ("https://a.example/tg/", "https://a.example/tg")])
def test_telegram_can_go_through_a_relay(monkeypatch, value, used):
    for name, setting in (GOOD | {"TELEGRAM_API_URL": value}).items():
        monkeypatch.setenv(name, setting)
    assert load().telegram_api_url == used

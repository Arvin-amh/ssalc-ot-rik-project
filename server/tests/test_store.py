import sqlite3
import stat

import pytest

from app import admin
from app.schedule import ClassSpec
from app.store import Store


def test_secrets_are_not_readable_in_the_database_file(tmp_path):
    path = tmp_path / "classes.db"
    store = Store(path, "s" * 32)
    user = store.save_credentials("student", "very-secret-password")
    store.save_browser_state(user, {"cookies": [{"value": "session-cookie-value"}]})
    token = store.issue_token(user, "web", 60)
    raw = path.read_bytes()
    for secret in (b"very-secret-password", b"session-cookie-value", token.encode()):
        assert secret not in raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert store.password(user) == "very-secret-password"


def test_one_time_links_work_once_and_only_for_their_purpose():
    store = Store(":memory:", "s" * 32)
    user = store.save_credentials("student", "pw")
    token = store.issue_token(user, "login", 60)
    assert store.spend_token(token, "telegram") is None
    assert store.spend_token(token, "login") == user
    assert store.spend_token(token, "login") is None
    assert store.spend_token(store.issue_token(user, "login", -1), "login") is None


def test_deleting_an_account_removes_everything():
    store = Store(":memory:", "s" * 32)
    user = store.save_credentials("student", "pw")
    store.save_class(user, ClassSpec("شبکه", ("sat",), "10:00", "12:00"))
    store.link_chat(5, user)
    store.add_event(user, "log", "x")
    token = store.issue_token(user, "web", 60)
    store.delete_user(user)
    for table in ("users", "classes", "chats", "events", "tokens"):
        assert store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert store.token_user(token, "web") is None


def test_people_cannot_change_each_others_classes():
    store = Store(":memory:", "s" * 32)
    ali, sara = store.save_credentials("ali", "a"), store.save_credentials("sara", "b")
    class_id = store.save_class(ali, ClassSpec("شبکه", ("sat",), "10:00", "12:00"))
    assert not store.delete_class(sara, class_id)
    store.save_class(sara, ClassSpec("تغییر", ("sun",), "10:00", "12:00", id=class_id))
    assert store.classes(ali)[0].name == "شبکه"


def test_old_activity_is_trimmed():
    store = Store(":memory:", "s" * 32)
    user = store.save_credentials("student", "pw")
    for number in range(320):
        store.add_event(user, "log", str(number))
    events = store.events(user, 1000)
    assert len(events) == 300 and events[0]["text"] == "319"


def test_check_reports_what_can_be_read_back(tmp_path):
    store = Store(tmp_path / "classes.db", "s" * 32)
    user = store.save_credentials("student", "very-secret-password")
    store.save_class(user, ClassSpec("شبکه", ("sat",), "10:00", "12:00", enabled=False))
    report = store.check()
    [account] = report["accounts"]
    assert report["database"]["ok"] and "very-secret-password" not in repr(report)
    assert (account["password_readable"], account["session_readable"], account["classes"], account["enabled"]) == (True, None, 1, 0)
    [account] = Store(tmp_path / "classes.db", "another-key" * 4).check()["accounts"]
    assert account["password_readable"] is False


def test_older_databases_gain_the_new_columns(tmp_path):
    path = tmp_path / "classes.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password BLOB NOT NULL, browser_state BLOB,"
                " credentials_ok INTEGER NOT NULL DEFAULT 1, automation INTEGER NOT NULL DEFAULT 1, reminder INTEGER NOT NULL DEFAULT 10)")
    old.execute("INSERT INTO users (username, password) VALUES ('student', x'00')")
    old.commit()
    old.close()
    [user] = Store(path, "s" * 32).users()
    assert (user["username"], user["admin"], user["verified_at"]) == ("student", 0, None)


def test_admins_are_chosen_on_the_server(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_SECRET", "s" * 32)
    store = Store(tmp_path / "classes.db", "s" * 32)
    user = store.save_credentials("student", "pw")
    admin.main(["grant", "student"])
    assert store.user(user)["admin"] and "student (admin)" in capsys.readouterr().out
    admin.main(["revoke", "student"])
    assert not store.user(user)["admin"]
    with pytest.raises(SystemExit):
        admin.main(["grant", "nobody"])

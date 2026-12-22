import stat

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

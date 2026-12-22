import asyncio
import datetime as dt

import pytest

from app.core import UserError
from app.schedule import ClassSpec
from conftest import INVITE, kinds, until
from university import COURSE, JOIN, PASSWORD, USERNAME

NETWORKS = ClassSpec("شبکه‌های کامپیوتری", ("sat",), "10:00", "12:00", "LMS", COURSE)


async def enter(core, member):
    core.save_class(member, NETWORKS)
    await core.tick(member)
    await until(lambda: core.runtimes[member].state == "in_class")
    return core.runtimes[member]


async def test_enters_on_time_and_leaves_at_the_end(core, member):
    runtime = await enter(core, member)
    await core.tick(member)  # A second check must not start over.
    assert kinds(core, member) == ["log", "entered"]
    assert "10:05" in core.store.events(member)[0]["text"]
    core.clock.now += dt.timedelta(hours=2)
    await core.tick(member)
    assert runtime.state == "idle"
    assert kinds(core, member) == ["log", "entered", "left"]
    assert "ساعت کلاس تمام شد" in core.store.events(member)[0]["text"]


async def test_leaving_by_hand_lasts_until_the_class_is_over(core, member):
    runtime = await enter(core, member)
    await core.leave(member)
    await core.tick(member)
    assert runtime.state == "idle" and kinds(core, member)[-1] == "left"
    await core.join_now(member)
    await until(lambda: runtime.state == "in_class")


async def test_does_not_fight_an_instructor_or_the_persons_own_phone(core, member):
    runtime = await enter(core, member)
    await runtime.page.evaluate("closeWith('You have been removed from the meeting')")
    await until(lambda: not runtime.busy)
    await core.tick(member)
    assert not runtime.busy


async def test_returns_when_the_connection_drops(core, member):
    runtime = await enter(core, member)
    await runtime.page.close()
    await until(lambda: kinds(core, member).count("entered") == 2)
    assert kinds(core, member) == ["log", "entered", "left", "entered"]


async def test_waits_for_a_late_instructor_and_says_so_once(core, member):
    core.portal.live = False
    core.save_class(member, NETWORKS)
    await core.tick(member)
    await until(lambda: core.runtimes[member].state == "waiting")
    assert "problem" not in kinds(core, member)
    core.clock.now += dt.timedelta(minutes=10)
    await until(lambda: "problem" in kinds(core, member))
    assert core.runtimes[member].state == "waiting"
    core.portal.live = True
    await until(lambda: core.runtimes[member].state == "in_class")
    assert kinds(core, member).count("problem") == 1


async def test_a_refused_password_stops_automation(core):
    user = core.store.save_credentials(USERNAME, "changed-elsewhere")
    core.save_class(user, NETWORKS)
    await core.tick(user)
    await until(lambda: not core.runtimes[user].busy)
    await core.tick(user)
    assert not core.runtimes[user].busy
    assert len(core.portal.password_posts) == 1
    assert kinds(core, user)[-1] == "problem"


async def test_personal_link(core, member):
    with pytest.raises(UserError, match="الان کلاسی ندارید"):
        await core.personal_link(member)
    core.save_class(member, NETWORKS)
    spec, link = await core.personal_link(member)
    assert (spec.name, link) == (NETWORKS.name, JOIN)
    assert core.portal.client_scripts == 0
    assert all(JOIN not in e["text"] for e in core.store.events(member))


async def test_turning_automation_or_the_class_off_leaves(core, member):
    runtime = await enter(core, member)
    await core.set_automation(member, False)
    assert not runtime.busy
    await core.tick(member)
    assert not runtime.busy
    await core.set_automation(member, True)
    assert runtime.busy
    core.change_class(member, core.store.classes(member)[0].id, enabled=False)
    await core.tick(member)
    assert not runtime.busy


async def test_discovery_keeps_choices_and_handmade_classes(core, member):
    core.save_class(member, ClassSpec("شبكه‌هاي كامپيوتري", ("sat", "mon"), "10:00", "12:00", "NIMA", enabled=False))
    core.save_class(member, ClassSpec("ورزش", ("thu",), "08:00", "09:00"))
    core.save_class(member, ClassSpec("درس حذف‌شده", ("wed",), "08:00", "09:00", url=COURSE + "9"))
    core.discover(member)
    await until(lambda: not core.runtimes[member].busy)
    classes = {c.name: c for c in core.store.classes(member)}
    assert set(classes) == {"ورزش", "سیستم های عامل", "شبکه‌های کامپیوتری"}
    networks = classes["شبکه‌های کامپیوتری"]
    assert (networks.platform, networks.enabled, networks.url) == ("NIMA", False, COURSE)


async def test_new_accounts_need_an_invite_and_a_real_password(core):
    with pytest.raises(UserError, match="کد دعوت"):
        await core.authenticate(USERNAME, PASSWORD, "wrong-code", "a")
    assert core.portal.password_posts == []
    with pytest.raises(UserError, match="نپذیرفت"):
        await core.authenticate(USERNAME, "wrong", INVITE, "a")
    assert core.store.user_named(USERNAME) is None
    user = await core.authenticate(USERNAME, PASSWORD, INVITE, "a")
    await until(lambda: "discovered" in kinds(core, user))
    posts = len(core.portal.password_posts)
    assert await core.authenticate(USERNAME, PASSWORD, "", "a") == user
    assert len(core.portal.password_posts) == posts


async def test_guessing_passwords_is_limited(core, member):
    for _ in range(5):
        core.limiter.fail(f"user:{USERNAME}")
    with pytest.raises(UserError, match="تلاش"):
        await core.authenticate(USERNAME, PASSWORD, "", "elsewhere")


async def test_full_server_still_answers_sign_in(core, member):
    for _ in range(core.config.max_sessions):
        await core._slots.acquire()
    assert await asyncio.wait_for(core.authenticate(USERNAME, PASSWORD, "", "a"), 5) == member

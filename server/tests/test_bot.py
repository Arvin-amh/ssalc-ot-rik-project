import asyncio
import contextlib
import dataclasses
import datetime as dt

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.methods import (AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage, SendPhoto,
                             SetMyCommands, SetMyProfilePhoto)
from aiogram.types import Chat, Message, Update

from app.bot import COMMANDS, build_router, introduce, parse_times, run_bot
from app.bot_views import home, notice
from app.schedule import ClassSpec
from conftest import INVITE, until
from university import COURSE, JOIN, PASSWORD, USERNAME

CHAT = {"id": 77, "type": "private"}
PERSON = {"id": 77, "is_bot": False, "first_name": "A"}
NETWORKS = ClassSpec("شبکه <b>", ("sat",), "10:00", "12:00", "LMS", COURSE)


class FakeTelegram(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, (SendMessage, EditMessageText, SendPhoto)):
            return Message(message_id=900, date=dt.datetime.now(), chat=Chat(**CHAT), text="x").as_(bot)
        return True

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        yield b""


class Conversation:
    def __init__(self, core):
        self.telegram = FakeTelegram()
        self.bot = Bot("1:x", session=self.telegram, default=DefaultBotProperties(parse_mode="HTML"))
        self.dispatcher = Dispatcher()
        self.dispatcher.include_router(build_router(core))
        self.count = 0

    async def _feed(self, chat=CHAT, **content):
        self.count += 1
        before = len(self.telegram.sent)
        await self.dispatcher.feed_update(self.bot, Update.model_validate({"update_id": self.count, **content}))
        return self.telegram.sent[before:]

    async def say(self, text, chat=CHAT):
        entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}] if text[0] == "/" else None
        return await self._feed(message={"message_id": self.count + 1, "date": 0, "chat": chat, "from": PERSON,
                                         "text": text, "entities": entities})

    async def press(self, data):
        return await self._feed(callback_query={
            "id": "1", "from": PERSON, "chat_instance": "1", "data": data,
            "message": {"message_id": 900, "date": 1, "chat": CHAT, "text": "x"}})


@pytest.fixture
def talk(core):
    return Conversation(core)


def texts(methods):
    return " ".join(getattr(m, "text", None) or getattr(m, "caption", None) or "" for m in methods)


def buttons(methods):
    return {b.text: b.url or b.callback_data for m in methods if getattr(m, "reply_markup", None)
            for row in getattr(m.reply_markup, "inline_keyboard", []) for b in row}


async def test_sign_up_conversation(core, talk):
    assert "accept" in buttons(await talk.say("/start")).values()
    await talk.press("accept")
    assert "کد دعوت درست نیست" in texts(await talk.say("nope"))
    assert "نام کاربری" in texts(await talk.say(INVITE))
    await talk.say(USERNAME)
    replies = await talk.say(PASSWORD)
    assert isinstance(replies[0], DeleteMessage)
    assert "وارد شدید" in texts(replies) and PASSWORD not in texts(replies)
    assert core.store.chat_user(77) == core.store.user_named(USERNAME)["id"]


async def test_invite_cannot_be_skipped(core, talk):
    replies = await talk.say("/login")
    assert "accept" in buttons(replies).values()
    await talk.say(USERNAME)
    await talk.say(PASSWORD)
    assert core.store.users() == [] and core.portal.password_posts == []


async def test_groups_are_ignored(talk):
    assert await talk.say("/start", chat={"id": -5, "type": "group", "title": "g"}) == []


async def test_menu_and_class_switches(core, talk, member):
    core.store.link_chat(77, member)
    class_id = core.save_class(member, ClassSpec("شبکه <b>", ("fri",), "10:00", "12:00"))
    assert f"class:{class_id}" in buttons(await talk.press("classes")).values()
    assert "شبکه &lt;b&gt;" in texts(await talk.press(f"class:{class_id}"))
    await talk.press(f"toggle:{class_id}")
    await talk.press(f"platform:{class_id}")
    spec = core.store.classes(member)[0]
    assert (spec.enabled, spec.platform) == (False, "NIMA")
    await talk.press("automation")
    assert not core.store.user(member)["automation"]


async def test_personal_link_button(core, talk, member):
    core.store.link_chat(77, member)
    core.save_class(member, NETWORKS)
    replies = await talk.press("link")
    assert buttons(replies)["ورود به کلاس"] == JOIN


async def test_connects_from_the_web_app(core, talk, member):
    token = core.store.issue_token(member, "telegram", 60)
    assert "وصل شد" in texts(await talk.say(f"/start {token}"))
    assert core.store.chats(member) == [77]
    link = buttons(await talk.press("web"))["باز کردن نسخهٔ وب"]
    assert link.startswith("https://class.example/#login=")
    assert core.store.spend_token(link.split("=")[1], "login") == member


async def test_delete_account_asks_first(core, talk, member):
    core.store.link_chat(77, member)
    await talk.press("delete")
    assert core.store.user(member)
    await talk.press("delete-confirmed")
    assert core.store.user(member) is None


async def test_strangers_cannot_press_buttons(core, talk, member):
    assert "/start" in texts(await talk.press("link"))


@pytest.mark.parametrize("text, times", [
    ("۱۰:۳۰ تا ۱۲:۰۰", ("10:30", "12:00")), ("8-9:30", ("08:00", "09:30")), ("ساعت ده", None), ("10", None)])
def test_reads_hours(text, times):
    assert parse_times(text) == times


async def test_adds_and_edits_a_class(core, talk, member):
    core.store.link_chat(77, member)
    await talk.say("/add")
    await talk.say("گراف <b>")
    assert "حداقل یک روز" in texts(await talk.press("days-done"))
    await talk.press("day:sun")
    await talk.press("day:sat")
    await talk.press("day:sat")
    await talk.press("days-done")
    assert "این‌طور بفرستید" in texts(await talk.say("ظهر"))
    await talk.say("۱۴ تا ۱۵:۳۰")
    assert "گراف &lt;b&gt;" in texts(await talk.press("new-platform:NIMA"))
    [spec] = core.store.classes(member)
    assert spec == ClassSpec("گراف <b>", ("sun",), "14:00", "15:30", "NIMA", id=spec.id)
    await talk.press(f"time:{spec.id}")
    assert "پایان باید بعد از شروع" in texts(await talk.say("16 تا 15"))
    await talk.say("16 تا 17")
    await talk.press(f"days:{spec.id}")
    await talk.press("day:mon")
    await talk.press("days-done")
    [spec] = core.store.classes(member)
    assert (spec.days, spec.start, spec.end) == (("sun", "mon"), "16:00", "17:00")
    assert "دیگر باز نیست" in texts(await talk.press("day:mon"))
    await talk.press(f"remove:{spec.id}")
    assert core.store.classes(member)
    await talk.press(f"remove-confirmed:{spec.id}")
    assert core.store.classes(member) == []


async def test_every_screen_and_command_opens(core, talk, member):
    core.store.link_chat(77, member)
    core.save_class(member, ClassSpec("شبکه", ("sat", "mon"), "13:00", "14:00"))
    core.save_class(member, ClassSpec("ن" * 200, ("fri",), "13:00", "14:00", enabled=False))
    core.store.add_event(member, "left", "خروج <b>")
    for name in ("menu", "today", "week", "classes", "history", "settings", "help"):
        assert texts(await talk.press(name)), name
    for name in COMMANDS:
        assert texts(await talk.say(f"/{name}")), name
    assert "خروج &lt;b&gt;" in texts(await talk.press("history"))
    assert "۲ ساعت و ۵۵ دقیقه دیگر" in home(core, member)[0]


async def test_long_timetables_fit_in_a_message(core, talk, member):
    core.store.link_chat(77, member)
    for _ in range(60):
        core.save_class(member, ClassSpec("درس " * 40, ("sat", "sun", "mon"), "13:00", "14:00"))
    assert len(texts(await talk.press("week"))) < 4096
    assert len(buttons(await talk.press("classes"))) < 100


async def test_menu_follows_the_server_into_class(core, talk, member):
    core.store.link_chat(77, member)
    core.save_class(member, NETWORKS)
    await talk.press("join")
    await until(lambda: core.runtimes[member].state == "in_class")
    await until(lambda: "در کلاس هستید" in texts(talk.telegram.sent[-1:]))
    assert any(isinstance(m, SendPhoto) for m in await talk.press("screen"))
    await talk.press("leave")
    assert not core.runtimes[member].busy


async def test_reminder_and_skipping_one_meeting(core, talk, member):
    core.store.link_chat(77, member)
    core.clock.now -= dt.timedelta(minutes=16)
    class_id = core.save_class(member, NETWORKS)
    core.remind(member)
    assert core.store.events(member) == []
    core.clock.now += dt.timedelta(minutes=2)
    core.remind(member)
    core.remind(member)
    [event] = core.store.events(member)
    assert event["kind"] == "reminder" and "9 دقیقه" in event["text"]
    skip = notice(core, member, event["kind"], event["text"])[1].inline_keyboard[0][0].callback_data
    assert skip == f"skip:{class_id}@2026-12-19"
    assert "برای امروز نیست" in texts(await talk.press(f"skip:{class_id}@2026-12-12"))
    await talk.press(skip)
    core.clock.now += dt.timedelta(minutes=20)
    await core.tick(member)
    assert not core.runtimes[member].busy
    await talk.press("reminder:0")
    assert core.store.user(member)["reminder"] == 0
    assert "در دسترس نیست" in texts(await talk.press("reminder:7"))


async def test_notifications_offer_what_fits(core, member):
    def actions(kind):
        return [b.callback_data for row in notice(core, member, kind, "x <b>")[1].inline_keyboard for b in row]
    assert actions("entered") == ["link", "screen", "leave:new", "menu:new"]
    assert actions("problem") == ["join:new", "menu:new"]
    core.store.set_credentials_ok(member, False)
    assert actions("problem") == ["login", "menu:new"]
    assert "x &lt;b&gt;" in notice(core, member, "left", "x <b>")[0]


async def test_every_request_uses_the_relay(core):
    asked = []

    async def answer(reader, writer):
        asked.append((await reader.readline()).decode().split()[1])
        writer.close()

    async with await asyncio.start_server(answer, "127.0.0.1", 0) as relay:
        address = f"http://127.0.0.1:{relay.sockets[0].getsockname()[1]}/tg"
        core.config = dataclasses.replace(core.config, telegram_token="1:x", telegram_api_url=address)
        task = asyncio.create_task(run_bot(core))
        await until(lambda: asked)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert asked[0] == "/tg/bot1:x/getMe"


async def test_profile_is_set_once(core, talk):
    await introduce(talk.bot, core)
    assert {SetMyCommands, SetMyProfilePhoto} <= {type(m) for m in talk.telegram.sent}
    before = len(talk.telegram.sent)
    await introduce(talk.bot, core)
    assert len(talk.telegram.sent) == before


async def test_admin_panel_checks_storage_without_showing_passwords(core, talk, member):
    core.store.link_chat(77, member)
    assert "مدیر سرور" in texts(await talk.say("/admin"))
    for press in (f"account:{member}", f"compare:{member}"):
        assert "مدیر سرور" in texts(await talk.press(press))
    assert "admin" not in buttons(await talk.press("settings")).values()
    core.store.set_admin(member, True)
    assert "admin" in buttons(await talk.press("settings")).values()
    replies = await talk.press("admin") + await talk.press(f"account:{member}")
    assert "دیتابیس سالم است" in texts(replies) and USERNAME in texts(replies) and PASSWORD not in texts(replies)
    for typed, answer in ((PASSWORD, "دقیقاً"), (PASSWORD + " ", "یکی نیست")):
        await talk.press(f"compare:{member}")
        replies = await talk.say(typed)
        assert isinstance(replies[0], DeleteMessage)
        assert answer in texts(replies) and PASSWORD not in texts(replies)

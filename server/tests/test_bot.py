import datetime as dt

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, SendMessage
from aiogram.types import Chat, Message, Update

from app.bot import build_router
from app.schedule import ClassSpec
from conftest import INVITE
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
        if isinstance(method, (SendMessage, EditMessageText)):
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
    return " ".join(m.text or "" for m in methods if isinstance(m, (SendMessage, EditMessageText, AnswerCallbackQuery)))


def buttons(methods):
    return {b.text: b.url or b.callback_data for m in methods if getattr(m, "reply_markup", None)
            for row in m.reply_markup.inline_keyboard for b in row}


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
    replies = await talk.press("classes")
    assert "شبکه &lt;b&gt;" in texts(replies)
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

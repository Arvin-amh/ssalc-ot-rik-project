"""Telegram bot: sign in, follow classes, and get into them quickly."""
import asyncio
import contextlib
import hashlib
import logging
import re
from collections.abc import Callable
from html import escape
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, BufferedInputFile, CallbackQuery, FSInputFile, InputProfilePhotoStatic, Message

from . import bot_views as views
from .bot_views import CANCEL, View, fa, keyboard
from .core import Core, UserError
from .schedule import ClassSpec, normalize

log = logging.getLogger(__name__)

BRAND = Path(__file__).parent.parent / "brand"
FOLLOW_SECONDS = 180
COMMANDS = {
    "menu": "وضعیت و منو", "today": "کلاس‌های امروز", "week": "برنامهٔ هفته", "join": "ورود به کلاس الان",
    "leave": "خروج از کلاس", "link": "لینک ورود من", "add": "افزودن کلاس", "history": "سابقهٔ ورود و خروج",
    "settings": "تنظیمات", "login": "ورود یا تغییر گذرواژه", "help": "راهنما", "cancel": "انصراف از کار نیمه‌تمام",
}
ABOUT = "LMS Auto Joiner: سر ساعت، سر کلاس مجازی امیرکبیر. با خبر ورود و خروج."
DESCRIPTION = ("میرزا سر ساعت شما را وارد کلاس مجازی امیرکبیر می‌کند، ورود و خروج را خبر می‌دهد و هر وقت بخواهید "
               "لینک ورود خودتان را می‌سازد.\n\nفقط برای وقتی است که خودتان پای کلاس هستید. برای شروع، کد دعوت لازم است.")
_TIMES = re.compile(r"(\d{1,2})(?::(\d{2}))?\D+(\d{1,2})(?::(\d{2}))?")
SCREENS: dict[str, Callable[[Core, int], View]] = {
    "menu": views.home, "today": views.today, "week": views.week, "classes": views.class_list,
    "history": views.history, "settings": views.settings,
    "admin": views.admin,
    "help": lambda core, user_id: (views.HELP, keyboard([("بازگشت", "menu")])),
}


class Setup(StatesGroup):
    invite = State()
    username = State()
    password = State()


class Form(StatesGroup):
    """Adding a class, or changing the days or hours of one that has an id."""
    name = State()
    days = State()
    time = State()
    platform = State()


class Compare(StatesGroup):
    password = State()


def parse_times(text: str) -> tuple[str, str] | None:
    """Read "10 تا 12" or "۱۰:۳۰-۱۲:۰۰"."""
    match = _TIMES.fullmatch(normalize(text))
    if not match:
        return None
    first, first_minute, last, last_minute = match.groups()
    return f"{first:0>2}:{first_minute or '00'}", f"{last:0>2}:{last_minute or '00'}"


def build_router(core: Core) -> Router:
    router = Router()
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(F.message.chat.type == "private")
    followers: dict[int, asyncio.Task] = {}
    linking: set[int] = set()

    async def show(target: Message, view: View, edit: bool = False) -> Message:
        text, buttons = view
        if edit and target.text:
            with contextlib.suppress(TelegramAPIError):  # Telegram rejects an edit that changes nothing.
                await target.edit_text(text, reply_markup=buttons)
            return target
        return await target.answer(text, reply_markup=buttons)

    def unfollow(chat_id: int) -> None:
        if task := followers.pop(chat_id, None):
            task.cancel()

    def follow(message: Message, user_id: int) -> None:
        """Keep the status in this message current while the server is getting into a class."""
        async def update() -> None:
            with contextlib.suppress(TimeoutError), core.listen(user_id) as changed:
                async with asyncio.timeout(FOLLOW_SECONDS):
                    while core.runtimes[user_id].busy and core.runtimes[user_id].state != "in_class":
                        await changed.wait()
                        changed.clear()
                        if core.store.chat_user(message.chat.id) != user_id:
                            return
                        await show(message, views.home(core, user_id), edit=True)

        unfollow(message.chat.id)
        followers[message.chat.id] = asyncio.create_task(update())

    def find(user_id: int, class_id: str) -> ClassSpec:
        spec = next((c for c in core.store.classes(user_id) if str(c.id) == class_id), None)
        if spec is None:
            raise UserError("این کلاس دیگر در برنامه نیست.")
        return spec

    async def welcome(message: Message) -> None:
        await message.answer_photo(FSInputFile(BRAND / "bot-welcome.jpg"), caption=views.TERMS,
                                   reply_markup=keyboard([("می‌پذیرم و ادامه می‌دهم", "accept", "primary")]))

    async def ask_username(message: Message, state: FSMContext) -> None:
        await state.set_state(Setup.username)
        await message.answer("نام کاربری سامانهٔ دانشگاه را بفرستید.", reply_markup=CANCEL)

    async def send_link(message: Message, user_id: int) -> None:
        if user_id in linking:
            raise UserError("لینک در حال ساخت است. چند لحظه صبر کنید.")
        linking.add(user_id)
        try:
            spec, link = await core.personal_link(user_id)
        finally:
            linking.discard(user_id)
        if not link.startswith("https://"):
            raise UserError("لینک معتبری از سامانه نرسید.")
        await message.answer(
            f"<b>{escape(spec.name)}</b>\nاین لینک با نام خود شما وارد کلاس می‌شود. آن را برای کسی نفرستید.",
            reply_markup=keyboard([("ورود به کلاس", link, "success")]), protect_content=True)

    async def join(message: Message, user_id: int, edit: bool) -> None:
        await core.join_now(user_id)
        follow(await show(message, views.home(core, user_id), edit), user_id)

    async def finish(message: Message, state: FSMContext, user_id: int, **values) -> None:
        """Save the form, then show the class."""
        data = await state.get_data() | values
        if class_id := data.get("id"):
            spec = core.change_class(user_id, class_id, days=tuple(data["days"]), start=data["start"], end=data["end"])
        else:
            spec = ClassSpec(data["name"], tuple(data["days"]), data["start"], data["end"], data["platform"])
            class_id = core.save_class(user_id, spec)
        await state.clear()
        await message.answer("ذخیره شد.")
        await show(message, views.class_card(find(user_id, str(class_id))))
        await core.tick(user_id)

    # Commands
    @router.message(CommandStart())
    async def start(message: Message, command: CommandObject, state: FSMContext):
        await state.clear()
        unfollow(message.chat.id)
        if command.args and (user_id := core.store.spend_token(command.args, "telegram")):
            core.store.link_chat(message.chat.id, user_id)
            core.changed(user_id)
            await message.answer("تلگرام وصل شد. ورود و خروج کلاس‌ها را همین‌جا خبر می‌دهم.")
        if user_id := core.store.chat_user(message.chat.id):
            await show(message, views.home(core, user_id))
        else:
            await welcome(message)

    @router.message(Command("help"))
    async def show_help(message: Message):
        await message.answer(views.HELP)

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext):
        await state.clear()
        await message.answer("لغو شد. برای ادامه /menu را بزنید.")

    @router.message(Command("admin", *(set(COMMANDS) - {"help", "cancel"})))
    async def run_command(message: Message, command: CommandObject, state: FSMContext):
        await state.clear()
        unfollow(message.chat.id)
        user_id, name = core.store.chat_user(message.chat.id), command.command
        if user_id is None:
            await welcome(message)
            return
        try:
            if name in SCREENS:
                await show(message, SCREENS[name](core, user_id))
            elif name == "login":
                await ask_username(message, state)
            elif name == "join":
                await join(message, user_id, edit=False)
            elif name == "leave":
                await core.leave(user_id)
                await show(message, views.home(core, user_id))
            elif name == "link":
                await message.answer("در حال ساخت لینک… ممکن است تا دو دقیقه طول بکشد.")
                await send_link(message, user_id)
            elif name == "add":
                await state.set_state(Form.name)
                await message.answer("نام درس را بفرستید.", reply_markup=CANCEL)
        except UserError as error:
            await message.answer(fa(error))

    # Sign-in
    @router.callback_query(F.data == "accept")
    async def accept(query: CallbackQuery, state: FSMContext):
        await query.answer()
        await state.set_state(Setup.invite)
        await query.message.answer("کد دعوت این سرور را بفرستید. آن را از مدیر بات بگیرید.", reply_markup=CANCEL)

    @router.message(Setup.invite, F.text)
    async def invite(message: Message, state: FSMContext):
        try:
            core.check_invite(message.text, f"telegram:{message.chat.id}")
        except UserError as error:
            await message.answer(str(error))
            return
        await ask_username(message, state)

    @router.message(Setup.username, F.text)
    async def username(message: Message, state: FSMContext):
        await state.update_data(username=message.text)
        await state.set_state(Setup.password)
        await message.answer("حالا گذرواژه را بفرستید. پیام آن را بلافاصله پاک می‌کنم.", reply_markup=CANCEL)

    @router.message(Setup.password, F.text)
    async def password(message: Message, state: FSMContext):
        try:
            await message.delete()
            removed = True
        except TelegramAPIError:
            removed = False
        name = (await state.get_data()).get("username", "")
        await state.clear()
        progress = await message.answer("در حال ورود به سامانهٔ دانشگاه… تا یک دقیقه و نیم طول می‌کشد." +
                                        ("" if removed else "\n⚠️ نتوانستم پیام گذرواژه را پاک کنم. خودتان پاکش کنید."))
        try:
            user_id = await core.authenticate(name, message.text, None, f"telegram:{message.chat.id}")
        except UserError as error:
            await state.set_state(Setup.username)
            await progress.edit_text(f"{error}\n\nبرای تلاش دوباره، نام کاربری را بفرستید.", reply_markup=CANCEL)
            return
        core.store.link_chat(message.chat.id, user_id)
        core.changed(user_id)
        await message.answer("✅ وارد شدید. ورود و خروج هر کلاس را همین‌جا خبر می‌دهم.")
        await show(message, views.home(core, user_id))

    @router.message(Compare.password, F.text)
    async def compare(message: Message, state: FSMContext):
        with contextlib.suppress(TelegramAPIError):
            await message.delete()
        user_id, data = core.store.chat_user(message.chat.id), await state.get_data()
        await state.clear()
        try:
            same = core.password_matches(user_id, data["account"], message.text)
            result = "✅ دقیقاً با گذرواژهٔ ذخیره‌شده یکی است." if same else "❌ با گذرواژهٔ ذخیره‌شده یکی نیست."
        except UserError as error:
            result = fa(error)
        await message.answer(result, reply_markup=keyboard([("بازگشت به حساب", f"account:{data['account']}")]))

    # Class form
    @router.message(Form.name, F.text)
    async def class_name(message: Message, state: FSMContext):
        await state.update_data(name=message.text[:200], days=[])
        await state.set_state(Form.days)
        await message.answer("روزهای برگزاری را انتخاب کنید.", reply_markup=views.day_picker([]))

    @router.message(Form.time, F.text)
    async def class_time(message: Message, state: FSMContext):
        user_id, times = core.store.chat_user(message.chat.id), parse_times(message.text)
        if times is None:
            await message.answer("ساعت را این‌طور بفرستید: ۱۰:۰۰ تا ۱۲:۰۰", reply_markup=CANCEL)
            return
        await state.update_data(start=times[0], end=times[1])
        if (await state.get_data()).get("id"):
            try:
                await finish(message, state, user_id)
            except UserError as error:
                await message.answer(f"{error} ساعت را دوباره بفرستید.", reply_markup=CANCEL)
            return
        await state.set_state(Form.platform)
        await message.answer("کلاس در کدام سامانه برگزار می‌شود؟", reply_markup=keyboard(
            [("LMS", "new-platform:LMS"), ("نیما", "new-platform:NIMA")], [("انصراف", "cancel")]))

    @router.message()
    async def other(message: Message, state: FSMContext):
        waiting = await state.get_state()
        await message.answer("با دکمه‌های پیام بالا ادامه دهید یا /cancel را بزنید." if waiting
                             else "برای دیدن منو /menu را بزنید.")

    # Buttons
    async def act(query: CallbackQuery, state: FSMContext, user_id: int, action: str, argument: str) -> str | None:
        """Do what the button says. The returned text appears briefly at the top of the chat."""
        message, new = query.message, argument == "new"  # Notifications stay; their buttons answer in a new message.
        if action in SCREENS:
            await show(message, SCREENS[action](core, user_id), edit=not new)
        elif action == "link":
            await query.answer("در حال ساخت لینک… ممکن است تا دو دقیقه طول بکشد.")
            await send_link(message, user_id)
        elif action == "screen":
            picture = await core.screenshot(user_id)
            if picture is None:
                raise UserError("الان صفحه‌ای باز نیست.")
            await message.answer_photo(BufferedInputFile(picture, "class.jpg"), protect_content=True,
                                       caption="آنچه سرور همین حالا می‌بیند")
        elif action == "join":
            await join(message, user_id, edit=not new)
        elif action == "leave":
            await core.leave(user_id)
            if not new:
                await show(message, views.home(core, user_id), edit=True)
        elif action == "skip":
            class_id, _, day = argument.partition("@")
            if day != str(core.clock().date()):
                raise UserError("این یادآوری برای امروز نیست.")
            spec = find(user_id, class_id)
            await core.skip(user_id, spec)
            await message.edit_reply_markup(reply_markup=keyboard([("منو", "menu:new")]))
            return f"امروز وارد «{spec.name[:100]}» نمی‌شوم."
        elif action == "discover":
            core.discover(user_id)
            follow(await show(message, views.home(core, user_id), edit=True), user_id)
            return "نتیجه را خبر می‌دهم."
        elif action == "class":
            await show(message, views.class_card(find(user_id, argument)), edit=True)
        elif action in ("toggle", "platform"):
            spec = find(user_id, argument)
            change = ({"enabled": not spec.enabled} if action == "toggle"
                      else {"platform": "LMS" if spec.platform == "NIMA" else "NIMA"})
            await show(message, views.class_card(core.change_class(user_id, spec.id, **change)), edit=True)
            await core.tick(user_id)
        elif action == "remove":
            spec = find(user_id, argument)
            await show(message, (f"«{escape(spec.name)}» از برنامه حذف شود؟", keyboard(
                [("بله، حذف کن", f"remove-confirmed:{spec.id}", "danger"), ("انصراف", f"class:{spec.id}")])), edit=True)
        elif action == "remove-confirmed":
            core.delete_class(user_id, find(user_id, argument).id)
            await show(message, views.class_list(core, user_id), edit=True)
            await core.tick(user_id)
            return "حذف شد."
        elif action == "add":
            await state.set_state(Form.name)
            await message.answer("نام درس را بفرستید.", reply_markup=CANCEL)
        elif action in ("days", "time"):
            spec = find(user_id, argument)
            await state.set_data({"id": spec.id, "days": list(spec.days), "start": spec.start, "end": spec.end})
            await state.set_state(Form.days if action == "days" else Form.time)
            if action == "days":
                await message.answer("روزهای برگزاری را انتخاب کنید.", reply_markup=views.day_picker(list(spec.days)))
            else:
                await message.answer("ساعت تازه را بفرستید. نمونه: ۱۰:۰۰ تا ۱۲:۰۰", reply_markup=CANCEL)
        elif action in ("day", "days-done", "new-platform"):
            await fill_form(message, state, user_id, action, argument)
        elif action == "automation":
            await core.set_automation(user_id, not core.store.user(user_id)["automation"])
            await show(message, views.settings(core, user_id), edit=True)
        elif action == "reminder":
            core.set_reminder(user_id, int(argument))
            await show(message, views.settings(core, user_id), edit=True)
        elif action == "login":
            await ask_username(message, state)
        elif action == "account":
            await show(message, views.account(core, user_id, argument), edit=True)
        elif action == "compare":
            views.account(core, user_id, argument)  # Refuses anyone but an admin, and accounts that are gone.
            await state.set_data({"account": int(argument)})
            await state.set_state(Compare.password)
            await message.answer("گذرواژه را بفرستید تا با نسخهٔ ذخیره‌شده مقایسه کنم. پیام شما پاک می‌شود.", reply_markup=CANCEL)
        elif action == "web":
            if not core.config.secure:
                raise UserError("نسخهٔ وب این سرور هنوز نشانی https ندارد.")
            # The token is after "#", so link previews and server logs never see it.
            token = core.store.issue_token(user_id, "login", 300)
            await message.answer("این لینک یک‌بارمصرف است و پنج دقیقه اعتبار دارد.", protect_content=True,
                                 reply_markup=keyboard([("باز کردن نسخهٔ وب", f"{core.config.public_url}/#login={token}")]))
        elif action == "unlink":
            core.store.unlink_chat(message.chat.id)
            core.changed(user_id)
            await message.edit_text("این گفتگو جدا شد و دیگر اعلان نمی‌گیرد. حساب و برنامهٔ شما روی سرور باقی است و "
                                    "ورود خودکار ادامه دارد. برای وصل شدن دوباره /start را بزنید.")
        elif action == "delete":
            await show(message, ("حساب، گذرواژه، برنامه و سابقهٔ شما از سرور پاک می‌شود. این کار برگشت ندارد.", keyboard(
                [("بله، حذف کن", "delete-confirmed", "danger"), ("انصراف", "settings")])), edit=True)
        elif action == "delete-confirmed":
            await core.delete_account(user_id)
            await message.edit_text("حساب شما حذف شد. برای شروع دوباره /start را بزنید.")
        return None

    async def fill_form(message: Message, state: FSMContext, user_id: int, action: str, argument: str) -> None:
        data, step = await state.get_data(), await state.get_state()
        if step != (Form.platform if action == "new-platform" else Form.days).state:
            raise UserError("این فرم دیگر باز نیست. از «کلاس‌ها» دوباره شروع کنید.")
        if action == "day":
            days = [d for d in data["days"] if d != argument] if argument in data["days"] else [*data["days"], argument]
            await state.update_data(days=days)
            await message.edit_reply_markup(reply_markup=views.day_picker(days))
        elif action == "new-platform":
            await finish(message, state, user_id, platform=argument)
        elif not data["days"]:
            raise UserError("حداقل یک روز را انتخاب کنید.")
        elif data.get("id"):
            await finish(message, state, user_id)
        else:
            await state.set_state(Form.time)
            await message.answer("ساعت شروع و پایان را بفرستید. نمونه: ۱۰:۰۰ تا ۱۲:۰۰", reply_markup=CANCEL)

    @router.callback_query(F.message.date == 0)
    async def too_old(query: CallbackQuery):
        await query.answer("این پیام قدیمی است. /menu را بزنید.", show_alert=True)

    @router.callback_query(F.data == "cancel")
    async def cancel_button(query: CallbackQuery, state: FSMContext):
        await state.clear()
        await query.answer("لغو شد.")
        with contextlib.suppress(TelegramAPIError):
            await query.message.edit_reply_markup(reply_markup=None)

    @router.callback_query()
    async def press(query: CallbackQuery, state: FSMContext):
        chat_id = query.message.chat.id
        user_id = core.store.chat_user(chat_id)
        if user_id is None:
            await query.answer("اول با /start وارد شوید.", show_alert=True)
            return
        unfollow(chat_id)
        action, _, argument = (query.data or "").partition(":")
        try:
            answer = await act(query, state, user_id, action, argument)
        except UserError as error:
            answer = None
            await query.message.answer(escape(fa(error)))
        with contextlib.suppress(TelegramAPIError):  # Already answered, or the press is too old.
            await query.answer(answer)

    return router


async def introduce(bot: Bot, core: Core) -> None:
    """Set the bot's photo, texts and commands. Repeated only when they change, so edits in BotFather survive."""
    photo = BRAND / "bot-photo.jpg"
    version = hashlib.sha256(photo.read_bytes() + repr((bot.id, ABOUT, DESCRIPTION, COMMANDS)).encode()).hexdigest()
    if core.store.setting("bot-profile") == version:
        return
    await bot.set_my_commands([BotCommand(command=name, description=text) for name, text in COMMANDS.items()])
    await bot.set_my_short_description(ABOUT)
    await bot.set_my_description(DESCRIPTION)
    await bot.set_my_profile_photo(InputProfilePhotoStatic(photo=FSInputFile(photo)))
    core.store.save_setting("bot-profile", version)


async def run_bot(core: Core) -> None:
    """Poll Telegram until cancelled. The web app keeps working if Telegram is unreachable."""
    session = AiohttpSession(proxy=core.config.outbound_proxy or None,
                             api=TelegramAPIServer.from_base(core.config.telegram_api_url))
    bot = Bot(core.config.telegram_token, session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(core))

    async def deliver(chat_id: int, kind: str, text: str) -> None:
        user_id = core.store.chat_user(chat_id)
        if user_id is None:
            return
        message, buttons = views.notice(core, user_id, kind, text)
        try:
            await bot.send_message(chat_id, message, reply_markup=buttons)
        except TelegramForbiddenError:
            core.store.unlink_chat(chat_id)  # The person blocked the bot.

    try:
        while True:
            try:
                core.bot_username = (await bot.me()).username
                core.notifier.telegram = deliver
                log.info("Telegram bot @%s is ready", core.bot_username)
                try:
                    await introduce(bot, core)
                except TelegramAPIError as error:
                    log.warning("Could not update the bot's profile: %s", error)
                await dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False)
                return
            except TelegramAPIError as error:
                log.warning("Telegram is unavailable (%s). Trying again in a minute.", type(error).__name__)
                await asyncio.sleep(60)
    finally:
        core.notifier.telegram = None
        await bot.session.close()

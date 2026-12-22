"""Telegram bot: sign in, follow classes, and get into them quickly."""
import asyncio
import contextlib
import logging
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .core import Core, UserError
from .schedule import DAY_NAMES, next_class_today

log = logging.getLogger(__name__)

TERMS = (
    "این بات سر ساعت، شما را وارد کلاس مجازی امیرکبیر می‌کند و ورود و خروج را خبر می‌دهد.\n\n"
    "<b>پیش از شروع بدانید</b>\n"
    "• فقط وقتی استفاده کنید که خودتان پای کلاس هستید. استفاده برای دور زدن حضور و غیاب ممنوع است.\n"
    "• گذرواژه رمزنگاری‌شده روی سرور این بات می‌ماند، چون سرور باید به‌جای شما وارد شود. مدیر سرور از نظر فنی به آن دسترسی دارد. فقط اگر به او اعتماد دارید ادامه دهید.\n"
    "• پیام گذرواژه را بعد از خواندن پاک می‌کنم، ولی از سرورهای تلگرام عبور می‌کند."
)
STATES = {
    "discovering": "در حال دریافت برنامه از سامانه",
    "signing_in": "در حال ورود به سامانه",
    "waiting": "منتظر شروع جلسه",
    "in_class": "در کلاس هستید",
}


class Setup(StatesGroup):
    invite = State()
    username = State()
    password = State()


def _keyboard(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, url=target) if target.startswith("https://")
         else InlineKeyboardButton(text=text, callback_data=target) for text, target in row]
        for row in rows])


def _overview(core: Core, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    user, runtime = core.store.user(user_id), core.runtimes[user_id]
    classes = core.store.classes(user_id)
    lines = [f"<b>{STATES.get(runtime.state, 'منتظر کلاس بعدی')}</b>"]
    if runtime.spec:
        lines.append(f"{escape(runtime.spec.name)}، تا ساعت {runtime.spec.end}")
    elif upcoming := next_class_today([c for c in classes if c.enabled], core.clock()):
        lines.append(f"کلاس بعدی امروز: {escape(upcoming.name)}، ساعت {upcoming.start}")
    if not user["credentials_ok"]:
        lines.append("\n⚠️ سامانه گذرواژه را نپذیرفت. با /login دوباره وارد شوید.")
    lines.append(f"\nورود خودکار: {'روشن' if user['automation'] else 'خاموش'}")
    action = ("خروج از کلاس", "leave") if runtime.spec else ("پیوستن به کلاس", "join")
    return "\n".join(lines), _keyboard(
        [("لینک ورود من", "link")],
        [action, ("تازه‌سازی", "menu")],
        [("برنامهٔ کلاس‌ها", "classes"), ("دریافت از سامانه", "discover")],
        [("خاموش کردن ورود خودکار" if user["automation"] else "روشن کردن ورود خودکار", "automation")],
        [("ورود به نسخهٔ وب", "web"), ("حذف حساب", "delete")],
    )


def _class_list(core: Core, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    classes = core.store.classes(user_id)
    if not classes:
        return "هنوز کلاسی ندارید. «دریافت از سامانه» را بزنید.", _keyboard(
            [("دریافت از سامانه", "discover")], [("بازگشت", "menu")])
    lines, buttons = ["<b>برنامهٔ کلاس‌ها</b>\nبرای روشن یا خاموش کردن، نام کلاس را بزنید. دکمهٔ کنار آن سامانه را عوض می‌کند.\n"], []
    for c in classes[:40]:
        days = "، ".join(DAY_NAMES[d] for d in c.days)
        lines.append(f"{'🟢' if c.enabled else '⚪️'} {escape(c.name)}\n{days}، {c.start} تا {c.end}")
        buttons.append([(f"{'🟢' if c.enabled else '⚪️'} {c.name[:30]}", f"toggle:{c.id}"),
                        ("نیما" if c.platform == "NIMA" else "LMS", f"platform:{c.id}")])
    return "\n".join(lines), _keyboard(*buttons, [("بازگشت", "menu")])


def build_router(core: Core) -> Router:
    router = Router()
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(F.message.chat.type == "private")

    async def show(target: Message, view: tuple[str, InlineKeyboardMarkup], edit: bool = False) -> None:
        text, keyboard = view
        if edit:
            with contextlib.suppress(TelegramAPIError):  # Telegram rejects an edit that changes nothing.
                await target.edit_text(text, reply_markup=keyboard)
        else:
            await target.answer(text, reply_markup=keyboard)

    @router.message(CommandStart())
    async def start(message: Message, command: CommandObject, state: FSMContext):
        await state.clear()
        if command.args and (user_id := core.store.spend_token(command.args, "telegram")):
            core.store.link_chat(message.chat.id, user_id)
            core.changed(user_id)
            await message.answer("تلگرام وصل شد. ورود و خروج کلاس‌ها را همین‌جا خبر می‌دهم.")
        if user_id := core.store.chat_user(message.chat.id):
            await show(message, _overview(core, user_id))
        else:
            await message.answer(TERMS, reply_markup=_keyboard([("می‌پذیرم و ادامه می‌دهم", "accept")]))

    @router.message(Command("login"))
    async def login(message: Message, state: FSMContext):
        await state.clear()
        if core.store.chat_user(message.chat.id):
            await state.set_state(Setup.username)
            await message.answer("نام کاربری سامانهٔ دانشگاه را بفرستید.")
        else:
            await message.answer(TERMS, reply_markup=_keyboard([("می‌پذیرم و ادامه می‌دهم", "accept")]))

    @router.message(Command("menu"))
    async def menu(message: Message, state: FSMContext):
        await state.clear()
        if user_id := core.store.chat_user(message.chat.id):
            await show(message, _overview(core, user_id))
        else:
            await message.answer("اول با /start وارد شوید.")

    @router.message(Command("logout"))
    async def logout(message: Message, state: FSMContext):
        await state.clear()
        if user_id := core.store.chat_user(message.chat.id):
            core.store.unlink_chat(message.chat.id)
            core.changed(user_id)
        await message.answer("این گفتگو جدا شد و دیگر اعلان نمی‌گیرد. حساب و برنامهٔ شما روی سرور باقی است. "
                             "برای پاک کردن کامل، /start را بزنید و از منو «حذف حساب» را انتخاب کنید.")

    @router.callback_query(F.data == "accept")
    async def accept(query: CallbackQuery, state: FSMContext):
        await query.answer()
        await state.set_state(Setup.invite)
        await query.message.answer("کد دعوت این سرور را بفرستید. آن را از مدیر بات بگیرید.")

    @router.message(Setup.invite, F.text)
    async def invite(message: Message, state: FSMContext):
        try:
            core.check_invite(message.text, f"telegram:{message.chat.id}")
        except UserError as error:
            await message.answer(str(error))
            return
        await state.set_state(Setup.username)
        await message.answer("نام کاربری سامانهٔ دانشگاه را بفرستید.")

    @router.message(Setup.username, F.text)
    async def username(message: Message, state: FSMContext):
        await state.update_data(username=message.text)
        await state.set_state(Setup.password)
        await message.answer("حالا گذرواژه را بفرستید. پیام آن را بلافاصله پاک می‌کنم.")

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
            await progress.edit_text(f"{error}\n\nبرای تلاش دوباره، نام کاربری را بفرستید.")
            return
        core.store.link_chat(message.chat.id, user_id)
        core.changed(user_id)
        await message.answer("وارد شدید. ورود و خروج هر کلاس را همین‌جا خبر می‌دهم.")
        await show(message, _overview(core, user_id))

    @router.message()
    async def other(message: Message):
        await message.answer("برای دیدن منو /menu را بزنید.")

    @router.callback_query()
    async def press(query: CallbackQuery):
        user_id = core.store.chat_user(query.message.chat.id)
        if user_id is None:
            await query.answer("اول با /start وارد شوید.", show_alert=True)
            return
        action, _, argument = (query.data or "").partition(":")
        try:
            if action == "link":
                await query.answer("در حال ساخت لینک… ممکن است تا دو دقیقه طول بکشد.")
                spec, link = await core.personal_link(user_id)
                if not link.startswith("https://"):
                    raise UserError("لینک معتبری از سامانه نرسید.")
                await query.message.answer(
                    f"<b>{escape(spec.name)}</b>\nاین لینک با نام خود شما وارد کلاس می‌شود. آن را برای کسی نفرستید.",
                    reply_markup=_keyboard([("ورود به کلاس", link)]), protect_content=True)
                return
            if action == "join":
                spec = await core.join_now(user_id)
                await query.answer(f"در حال ورود به {spec.name}")
            elif action == "leave":
                await core.leave(user_id)
            elif action == "discover":
                core.discover(user_id)
                await query.answer("در حال دریافت برنامه. نتیجه را خبر می‌دهم.")
            elif action == "automation":
                await core.set_automation(user_id, not core.store.user(user_id)["automation"])
            elif action in ("toggle", "platform"):
                spec = next((c for c in core.store.classes(user_id) if str(c.id) == argument), None)
                if spec is None:
                    raise UserError("این کلاس دیگر در برنامه نیست.")
                change = ({"enabled": not spec.enabled} if action == "toggle"
                          else {"platform": "LMS" if spec.platform == "NIMA" else "NIMA"})
                core.change_class(user_id, spec.id, **change)
                await core.tick(user_id)
            elif action == "web":
                if not core.config.secure:
                    raise UserError("نسخهٔ وب این سرور نشانی https ندارد.")
                # The token is after "#", so link previews and server logs never see it.
                token = core.store.issue_token(user_id, "login", 300)
                await query.message.answer(
                    "این لینک یک‌بارمصرف است و پنج دقیقه اعتبار دارد.", protect_content=True,
                    reply_markup=_keyboard([("باز کردن نسخهٔ وب", f"{core.config.public_url}/#login={token}")]))
            elif action == "delete":
                await query.message.answer(
                    "حساب، گذرواژه، برنامه و سابقهٔ شما از سرور پاک می‌شود. این کار برگشت ندارد.",
                    reply_markup=_keyboard([("بله، حذف کن", "delete-confirmed"), ("انصراف", "menu")]))
            elif action == "delete-confirmed":
                await core.delete_account(user_id)
                await query.message.edit_text("حساب شما حذف شد. برای شروع دوباره /start را بزنید.")
                await query.answer()
                return
        except UserError as error:
            with contextlib.suppress(TelegramAPIError):
                await query.answer()
            await query.message.answer(str(error))
            return
        with contextlib.suppress(TelegramAPIError):
            await query.answer()
        if action in ("menu", "join", "leave", "discover", "automation"):
            await show(query.message, _overview(core, user_id), edit=True)
        elif action in ("classes", "toggle", "platform"):
            await show(query.message, _class_list(core, user_id), edit=True)

    return router


async def run_bot(core: Core) -> None:
    """Poll Telegram until cancelled. The web app keeps working if Telegram is unreachable."""
    session = AiohttpSession(proxy=core.config.outbound_proxy or None)
    bot = Bot(core.config.telegram_token, session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(core))

    async def deliver(chat_id: int, text: str) -> None:
        try:
            await bot.send_message(chat_id, escape(text), reply_markup=_keyboard([("منو", "menu")]))
        except TelegramForbiddenError:
            core.store.unlink_chat(chat_id)  # The person blocked the bot.

    try:
        while True:
            try:
                core.bot_username = (await bot.me()).username
                core.notifier.telegram = deliver
                await bot.set_my_commands([
                    BotCommand(command="menu", description="وضعیت و منو"),
                    BotCommand(command="login", description="ورود یا تغییر گذرواژه"),
                    BotCommand(command="logout", description="جدا کردن این گفتگو"),
                ])
                await dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False)
                return
            except TelegramAPIError as error:
                log.warning("Telegram is unavailable (%s). Trying again in a minute.", type(error).__name__)
                await asyncio.sleep(60)
    finally:
        core.notifier.telegram = None
        await bot.session.close()

"""What the Telegram bot shows: texts and buttons. No network access here."""
import datetime as dt
import time
from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from . import schedule
from .core import REMINDERS, Core, UserError
from .schedule import DAY_NAMES, DAYS, ClassSpec

View = tuple[str, InlineKeyboardMarkup]

TERMS = (
    "<b>به میرزا خوش آمدید</b>\n"
    "سر ساعت شما را وارد کلاس مجازی امیرکبیر می‌کنم و ورود و خروج را همین‌جا خبر می‌دهم.\n\n"
    "<b>پیش از شروع بدانید</b>\n"
    "• فقط وقتی استفاده کنید که خودتان پای کلاس هستید. استفاده برای دور زدن حضور و غیاب ممنوع است.\n"
    "• گذرواژه رمزنگاری‌شده روی سرور این بات می‌ماند، چون سرور باید به‌جای شما وارد شود. مدیر سرور از نظر فنی "
    "به آن دسترسی دارد. فقط اگر به او اعتماد دارید ادامه دهید.\n"
    "• پیام گذرواژه را بعد از خواندن پاک می‌کنم، ولی از سرورهای تلگرام عبور می‌کند."
)
HELP = (
    "<b>راهنمای میرزا</b>\n\n"
    "<b>ورود خودکار</b>\nسر ساعت هر کلاسِ روشن، سرور وارد می‌شود و تا پایان می‌ماند. اگر استاد دیر کند یا ارتباط قطع شود، "
    "دوباره تلاش می‌کند.\n\n"
    "<b>لینک ورود من</b>\nکلاسی را که الان برگزار می‌شود با نام خودتان روی گوشی یا لپ‌تاپ باز می‌کند. اگر با این لینک وارد شوید، "
    "ممکن است سامانه اتصال سرور را ببندد؛ در این حالت سرور دیگر برنمی‌گردد تا مزاحم شما نشود.\n\n"
    "<b>یادآوری</b>\nچند دقیقه مانده به کلاس خبر می‌دهد. از همان پیام می‌توانید بگویید این جلسه وارد نشود.\n\n"
    "<b>فرمان‌ها</b>\n/menu وضعیت و منو\n/today کلاس‌های امروز\n/week برنامهٔ هفته\n/join ورود به کلاس الان\n"
    "/leave خروج از کلاس\n/link لینک ورود من\n/add افزودن کلاس\n/history سابقه\n/settings تنظیمات\n"
    "/login ورود یا تغییر گذرواژه\n/cancel انصراف از کار نیمه‌تمام"
)
STATES = {
    "discovering": "🔄 در حال دریافت برنامه از سامانه",
    "signing_in": "🟡 در حال ورود به سامانه",
    "waiting": "⏳ منتظر شروع جلسه",
    "in_class": "🟢 در کلاس هستید",
}
NOTICES = {
    "reminder": "⏰ کلاس نزدیک است",
    "entered": "🟢 وارد کلاس شدید",
    "left": "🚪 از کلاس خارج شدید",
    "problem": "⚠️ نیاز به توجه",
    "discovered": "📅 برنامه آماده است",
}
PLATFORM_NAMES = {"LMS": "LMS", "NIMA": "نیما"}
_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa(value) -> str:
    return str(value).translate(_DIGITS)


def keyboard(*rows: list[tuple]) -> InlineKeyboardMarkup:
    """Each button is (text, action or https address[, style])."""
    def button(text: str, target: str, style: str | None = None) -> InlineKeyboardButton:
        place = {"url": target} if target.startswith("https://") else {"callback_data": target}
        return InlineKeyboardButton(text=text, style=style, **place)
    return InlineKeyboardMarkup(inline_keyboard=[[button(*item) for item in row] for row in rows if row])


CANCEL = keyboard([("انصراف", "cancel")])
_BACK = [("بازگشت", "menu")]


def span(minutes: float) -> str:
    days, rest = divmod(max(0, round(minutes)), 24 * 60)
    parts = [(days, "روز"), (rest // 60, "ساعت"), (rest % 60 if not days else 0, "دقیقه")]
    return " و ".join(f"{fa(n)} {unit}" for n, unit in parts if n) or "کمتر از یک دقیقه"


def _name(spec: ClassSpec) -> str:
    return escape(spec.name if len(spec.name) <= 60 else spec.name[:59] + "…")


def _fit(lines: list[str]) -> str:
    """Join whole lines up to Telegram's message limit."""
    kept, size = [], 0
    for line in lines:
        size += len(line) + 1
        if size > 3900:
            return "\n".join([*kept, "…"])
        kept.append(line)
    return "\n".join(kept)


def _day_label(day: dt.date, today: dt.date) -> str:
    name = DAY_NAMES[DAYS[(day.weekday() + 2) % 7]]
    return {0: f"امروز، {name}", 1: f"فردا، {name}"}.get((day - today).days, name)


def _progress(spec: ClassSpec, now: dt.datetime) -> str:
    hour, minute = map(int, spec.start.split(":"))
    start, end = now.replace(hour=hour, minute=minute, second=0, microsecond=0), spec.ends_at(now)
    done = min(1.0, max(0.0, (now - start) / (end - start)))
    return f"{'▰' * round(done * 10)}{'▱' * (10 - round(done * 10))}  {span((end - now).total_seconds() / 60)} مانده"


def home(core: Core, user_id: int) -> View:
    user, runtime, now = core.store.user(user_id), core.runtimes[user_id], core.clock()
    enabled = [c for c in core.store.classes(user_id) if c.enabled]
    lines = [f"<b>{STATES.get(runtime.state, '🔵 منتظر کلاس بعدی')}</b>"]
    if spec := runtime.spec:
        lines += [f"{_name(spec)}، {fa(spec.start)} تا {fa(spec.end)}", _progress(spec, now)]
        if runtime.state == "in_class":
            lines.append(f"مدت حضور: {span((time.time() - runtime.since) / 60)}")
    elif current := schedule.active_class(enabled, now):
        lines.append(f"الان کلاس دارید: {_name(current)}، تا ساعت {fa(current.end)}")
    if upcoming := schedule.next_class(enabled, now):
        following, starts = upcoming
        lines.append(f"\nکلاس بعدی: <b>{_name(following)}</b>\n{_day_label(starts.date(), now.date())}، ساعت {fa(following.start)} "
                     f"({span((starts - now).total_seconds() / 60)} دیگر)")
    elif not enabled and runtime.state != "discovering":
        lines.append("هنوز کلاس روشنی ندارید. از «کلاس‌ها» برنامه را بگیرید یا کلاس اضافه کنید.")
    if not user["credentials_ok"]:
        lines.append("\n⚠️ سامانه گذرواژه را نپذیرفت و ورود خودکار متوقف است.")
    elif not user["automation"]:
        lines.append("\n⏸ ورود خودکار خاموش است.")
    return "\n".join(lines), keyboard(
        [("ثبت گذرواژهٔ جدید", "login", "primary")] if not user["credentials_ok"] else [],
        [("🔗 لینک ورود من", "link", "primary")],
        [("خروج از کلاس", "leave", "danger") if runtime.spec else ("پیوستن به کلاس", "join", "success"),
         *([("تصویر زنده", "screen")] if runtime.page else [])],
        [("امروز", "today"), ("برنامهٔ هفته", "week")],
        [("کلاس‌ها", "classes"), ("سابقه", "history")],
        [("تنظیمات", "settings"), ("تازه‌سازی", "menu")],
    )


def _row(spec: ClassSpec, note: str = "") -> str:
    return f"{'🔹' if spec.enabled else '▫️'} {fa(spec.start)} تا {fa(spec.end)}  {_name(spec)}{note}"


def today(core: Core, user_id: int) -> View:
    now = core.clock()
    classes = schedule.on_day(core.store.classes(user_id), now.date())
    clock = now.strftime("%H:%M")
    lines = [f"<b>{_day_label(now.date(), now.date())}</b>، ساعت {fa(clock)}\n"]
    for c in classes:
        lines.append(_row(c, " ✓ تمام شد" if c.end <= clock else " ● الان" if c.start <= clock else ""))
    if not classes:
        lines.append("امروز کلاسی ندارید.")
    return _fit(lines), keyboard([("برنامهٔ هفته", "week")], _BACK)


def week(core: Core, user_id: int) -> View:
    now, classes = core.clock(), core.store.classes(user_id)
    lines = ["<b>برنامهٔ هفته</b>"]
    for ahead in range(7):
        day = now.date() + dt.timedelta(days=ahead)
        if rows := schedule.on_day(classes, day):
            lines += [f"\n<b>{_day_label(day, now.date())}</b>", *map(_row, rows)]
    if not classes:
        lines.append("\nهنوز کلاسی ندارید.")
    elif any(not c.enabled for c in classes):
        lines.append("\n▫️ یعنی ورود خودکار این کلاس خاموش است.")
    return _fit(lines), keyboard([("ویرایش کلاس‌ها", "classes")], _BACK)


def class_list(core: Core, user_id: int) -> View:
    classes = core.store.classes(user_id)
    text = ("<b>کلاس‌ها</b>\nبرای دیدن جزئیات و ویرایش، کلاس را بزنید." if classes
            else "<b>کلاس‌ها</b>\nهنوز کلاسی ندارید. برنامه را از سامانه بگیرید یا خودتان اضافه کنید.")
    rows = [[(f"{'🔹' if c.enabled else '▫️'} {c.name[:34]}، {fa(c.start)}", f"class:{c.id}")] for c in classes[:40]]
    return text, keyboard(*rows, [("دریافت از سامانه", "discover"), ("افزودن کلاس", "add")], _BACK)


def class_card(spec: ClassSpec) -> View:
    days = "، ".join(DAY_NAMES[d] for d in spec.days)
    text = (f"<b>{escape(spec.name)}</b>\n\n📅 {days}\n🕐 {fa(spec.start)} تا {fa(spec.end)}\n"
            f"🖥 سامانه: {PLATFORM_NAMES[spec.platform]}\nورود خودکار: {'روشن' if spec.enabled else 'خاموش'}")
    if spec.url:
        text += "\n\nاین کلاس از سامانه آمده است. با دریافت دوباره، روز و ساعتش مثل سامانه می‌شود."
    other = "LMS" if spec.platform == "NIMA" else "NIMA"
    return text, keyboard(
        [("خاموش کردن", f"toggle:{spec.id}") if spec.enabled else ("روشن کردن", f"toggle:{spec.id}", "success"),
         (f"تغییر به {PLATFORM_NAMES[other]}", f"platform:{spec.id}")],
        [("تغییر روزها", f"days:{spec.id}"), ("تغییر ساعت", f"time:{spec.id}")],
        [("حذف کلاس", f"remove:{spec.id}", "danger"), ("بازگشت", "classes")])


def day_picker(chosen: list[str]) -> InlineKeyboardMarkup:
    buttons = [(f"{'✅ ' if day in chosen else ''}{DAY_NAMES[day]}", f"day:{day}") for day in DAYS]
    return keyboard(buttons[:3], buttons[3:6], buttons[6:], [("ادامه", "days-done", "primary"), ("انصراف", "cancel")])


def history(core: Core, user_id: int) -> View:
    now, lines, last = core.clock(), ["<b>سابقه</b>"], None
    for event in core.store.events(user_id, 25):
        at = dt.datetime.fromtimestamp(event["at"], schedule.TEHRAN)
        if at.date() != last:
            last = at.date()
            ago = (now.date() - last).days
            label = DAY_NAMES[DAYS[(last.weekday() + 2) % 7]]
            lines.append(f"\n<b>{ {0: 'امروز', 1: 'دیروز'}.get(ago, f'{label}، {span(ago * 1440)} پیش') }</b>")
        mark = NOTICES.get(event["kind"], "▫️").split()[0]
        lines.append(f"{mark} {fa(at.strftime('%H:%M'))}  {escape(fa(event['text']))}")
    if last is None:
        lines.append("\nهنوز اتفاقی ثبت نشده است.")
    return _fit(lines), keyboard([("تازه‌سازی", "history"), *_BACK])


def settings(core: Core, user_id: int) -> View:
    user = core.store.user(user_id)
    reminder = f"{fa(user['reminder'])} دقیقه پیش از کلاس" if user["reminder"] else "خاموش"
    text = (f"<b>تنظیمات</b>\n\nحساب دانشگاه: <code>{escape(user['username'])}</code>\n"
            f"ورود خودکار: {'روشن' if user['automation'] else 'خاموش'}\nیادآوری: {reminder}")
    return text, keyboard(
        [("خاموش کردن ورود خودکار", "automation") if user["automation"]
         else ("روشن کردن ورود خودکار", "automation", "success")],
        [(f"{'✅ ' if user['reminder'] == n else ''}{fa(n) if n else 'هیچ'}", f"reminder:{n}") for n in REMINDERS],
        [("تغییر گذرواژه", "login"), ("نسخهٔ وب", "web")],
        [("راهنما", "help"), ("جدا کردن این گفتگو", "unlink")],
        [("مدیریت سرور", "admin")] if user["admin"] else [],
        [("حذف حساب", "delete", "danger"), *_BACK])


def admin(core: Core, user_id: int) -> View:
    report = core.storage_report(user_id)
    database, accounts = report["database"], report["accounts"]
    good = sum(a["password_readable"] and a["session_readable"] is not False for a in accounts)
    text = (f"<b>مدیریت سرور</b>\n\n{'✅ دیتابیس سالم است' if database['ok'] else '❌ دیتابیس آسیب دیده است'}، "
            f"{fa(max(1, database['bytes'] // 1024))} کیلوبایت\n"
            f"{'✅' if good == len(accounts) else '❌'} {fa(good)} از {fa(len(accounts))} حساب درست خوانده می‌شود\n\n"
            "برای جزئیات و آزمون گذرواژه، حساب را بزنید.")
    rows = [[(f"{'✅' if a['password_readable'] else '❌'} {a['username']}", f"account:{a['id']}")] for a in accounts[:80]]
    return text, keyboard(*rows, [("تازه‌سازی", "admin"), ("بازگشت", "settings")])


def account(core: Core, user_id: int, account_id: str) -> View:
    a = next((a for a in core.storage_report(user_id)["accounts"] if str(a["id"]) == account_id), None)
    if a is None:
        raise UserError("این حساب دیگر وجود ندارد.")

    def when(at: float | None) -> str:
        return fa(dt.datetime.fromtimestamp(at, schedule.TEHRAN).strftime("%Y/%m/%d %H:%M")) if at else "ثبت نشده"

    session = {None: "▫️ ذخیره نشده", True: "✅ سالم", False: "❌ باز نمی‌شود"}[a["session_readable"]]
    text = (f"<b>حساب</b> <code>{escape(a['username'])}</code>\n\n"
            f"گذرواژه: {'✅ رمزنگاری‌شده و قابل خواندن برای سرور' if a['password_readable'] else '❌ باز نمی‌شود'}\n"
            f"نظر دانشگاه: {'✅ پذیرفته' if a['accepted'] else '❌ رد شده'}\nآخرین تأیید: {when(a['verified_at'])}\n"
            f"نشست دانشگاه: {session}\nکلاس‌ها: {fa(a['classes'])}، روشن: {fa(a['enabled'])}\n"
            f"تلگرام: {fa(a['chats'])}، دستگاه اعلان: {fa(a['devices'])}\n"
            f"رویداد ثبت‌شده: {fa(a['events'])}، آخرین: {when(a['last_event'])}")
    return text, keyboard([("آزمون درستی گذرواژه", f"compare:{a['id']}", "primary")], [("بازگشت", "admin")])


def notice(core: Core, user_id: int, kind: str, text: str) -> View:
    """A notification with the buttons that fit what happened."""
    menu = ("منو", "menu:new")
    row = [menu]
    if kind == "reminder":
        spec = schedule.next_class_today([c for c in core.store.classes(user_id) if c.enabled], core.clock())
        row = [("این جلسه وارد نشو", f"skip:{spec.id}@{core.clock().date()}"), menu] if spec else [menu]
    elif kind == "entered":
        row = [("🔗 لینک ورود من", "link", "primary"), ("تصویر زنده", "screen")]
    elif kind == "left":
        row = [("ورود دوباره", "join:new"), menu]
    elif kind == "discovered":
        row = [("برنامهٔ هفته", "week:new"), menu]
    elif kind == "problem":
        row = [("تلاش دوباره", "join:new") if core.store.user(user_id)["credentials_ok"]
               else ("ثبت گذرواژهٔ جدید", "login", "primary"), menu]
    extra = [("خروج از کلاس", "leave:new", "danger"), menu] if kind == "entered" else []
    return f"<b>{NOTICES.get(kind, 'میرزا')}</b>\n{escape(fa(text))}", keyboard(row, extra)

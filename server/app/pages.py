"""Scripts that read and click the university pages.

Ported from LmsHomePage.kt and BbbAudioPage.kt. When a selector changes in the
Android app, change it here too. Each script returns null until it has a result.
"""

_CONTROLS = r"""
const visible = element => element.getClientRects().length > 0;
const label = element => element.textContent.replace(/\s+/g, ' ').trim();
const courseRows = () => Array.from(document.querySelectorAll(
    '[data-tour="tour-dash-courses"] a.course-row[href^="/panel/myLesson/"]'
)).filter(row => row.querySelector('.view-btn'));
// Polling runs twice a second. Leave a slow page time to react before clicking again.
const clickOnce = control => {
    const last = window._autLastClick;
    if (last && last.href === location.href && performance.now() - last.at < 6000) return null;
    window._autLastClick = { href: location.href, at: performance.now() };
    control.click();
    return true;
};
"""


def script(action: str) -> str:
    return "args => {" + _CONTROLS + action + "}"


OPEN_LOGIN = script(r"""
const login = Array.from(document.querySelectorAll('a[href="/login"]'))
    .find(link => visible(link) && label(link) === 'ورود به سامانه');
return login ? clickOnce(login) : null;
""")

# The university renamed this button in December 2026. The page also has a tab and a Moodle sign-in, which must be left alone.
OPEN_SSO = script(r"""
const names = ['ورود با حساب دانشگاهی', 'ورود از طریق احراز هویت مرکزی'];
const button = Array.from(document.querySelectorAll('button:not(:disabled):not([role="tab"])'))
    .find(button => visible(button) && names.some(name => label(button).includes(name)));
return button ? clickOnce(button) : null;
""")

OPEN_NIMA_SSO = script(r"""
const button = document.querySelector('.login-identityprovider-btn') ||
    document.querySelector('a[href*="CASattras"]');
return button ? clickOnce(button) : null;
""")

# Returns "submitted" once per page. A fresh sign-in form after a submission means the
# university refused the credentials, so the caller must stop instead of trying again.
SUBMIT_CREDENTIALS = script(r"""
const username = document.getElementById('username');
const password = document.getElementById('password');
if (!username || !password) return null;
if (window._autSubmitted) return null;
if (args.submitted) {
    const message = document.querySelector('#msg, .alert-danger, .errors, #loginErrorsPanel');
    return { rejected: message ? label(message).slice(0, 200) : '' };
}
window._autSubmitted = true;
const fill = (field, value) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, value);
    field.dispatchEvent(new Event('input', { bubbles: true }));
    field.dispatchEvent(new Event('change', { bubbles: true }));
};
fill(username, args.username);
fill(password, args.password);
setTimeout(() => {
    const submit = document.querySelector('input[name="submit"], button[type="submit"], input[type="submit"]');
    if (submit) submit.click();
    else username.closest('form')?.submit();
}, 300);
return { submitted: true };
""")

READ_COURSES = script(r"""
const buttons = Array.from(document.querySelectorAll('button')).filter(visible);
const skip = buttons.find(button => label(button) === 'رد شدن');
if (skip) {
    for (let panel = skip.parentElement; panel && panel !== document.body; panel = panel.parentElement) {
        if (!label(panel).includes('آشنایی با پیشخوان')) continue;
        const close = buttons.find(button => panel.contains(button) &&
            (button.querySelector('svg.lucide-x') ||
             /^(بستن|close)$/i.test(button.getAttribute('aria-label') || '')));
        (close || skip).click();
        return null;
    }
}
// The dashboard remembers the semester last picked on the site, so go back to the current one.
const term = document.querySelector('[data-tour="tour-dash-term"]');
if (term && !label(term).includes('(جاری)')) {
    const current = Array.from(term.querySelectorAll('button')).find(button => label(button) === 'ترم جاری');
    if (current && !window._autTermAt) {
        window._autTermAt = performance.now();
        current.click();
    }
    // Between semesters none may be marked as current. Then take what the site shows.
    if (current && performance.now() - window._autTermAt < 8000) return null;
}
const rows = courseRows();
if (!rows.length) return null;
return rows.map(row => {
    const paragraphs = row.querySelectorAll('p');
    return {
        name: paragraphs[0]?.textContent.trim() || '',
        assisting: Array.from(row.querySelectorAll('span')).some(badge => label(badge) === 'دستیار'),
        schedule: paragraphs[2]?.textContent.trim() || '',
        url: row.href
    };
});
""")

JOIN_SESSION = script(r"""
const nima = args.platform === 'NIMA';
const normalize = text => text.replace(/[۰-۹٠-٩]/g,
    digit => digit.charCodeAt(0) - (digit >= '۰' ? '۰' : '٠').charCodeAt(0))
    .replace(/ي/g, 'ی').replace(/ك/g, 'ک').replace(/[\s\u200c\u200e\u200f]+/g, ' ').trim();
const start = args.start;
const name = normalize(args.name).slice(0, 8);
const matchesStart = element => Array.from(normalize(element.textContent)
    .matchAll(/(?:^|[^\d])(\d{1,2}:\d{2})(?:\s*(?:[-‐‑–—−]|تا)\s*\d{1,2}:\d{2})?/g))
    .some(match => match[1].padStart(5, '0') === start);
const matchesSession = element => matchesStart(element) && (!nima || normalize(element.textContent).includes(name));
const selector = 'button, a, [role="button"], input[type="submit"]';
const joinLabel = control => normalize((control.matches('input') ? control.value : label(control)) ||
    control.getAttribute('aria-label') || '');
const isLive = control => /^در حال برگزاری\s*[-–—]\s*ورود$/.test(joinLabel(control));
const isJoin = control => isLive(control) ||
    /^(ورود|ورود به جلسه بیگبلوباتن)$/.test(joinLabel(control)) ||
    (nima && control.matches('button[name="join"]'));
const enabled = control => visible(control) && !control.matches(':disabled, .p-disabled, [aria-disabled="true"]');
const clickJoin = controls => {
    const available = controls.filter(enabled);
    const control = available.find(isLive) || available[0];
    if (!control) return null;
    control.click();
    return true;
};
const controlsIn = element => Array.from(element.querySelectorAll(selector)).filter(isJoin);

const rows = Array.from(document.querySelectorAll('tr:not(.child)')).filter(matchesSession).map(row => {
    const child = row.nextElementSibling;
    const details = child?.classList.contains('child') ? child : null;
    const buttons = controlsIn(row).concat(details ? controlsIn(details) : []);
    return { row, details, buttons };
});
const cardButtons = controlsIn(document).filter(control => {
    if (control.closest('tr') || !enabled(control)) return false;
    for (let section = control.parentElement; section && section !== document.body; section = section.parentElement) {
        if (controlsIn(section).length > 1) return false;
        if (matchesSession(section)) return true;
    }
    return false;
});
if (clickJoin(rows.flatMap(({ buttons }) => buttons).concat(cardButtons))) return true;

for (const { row, details, buttons } of rows) {
    if (!nima && !buttons.length && !/هنوز (?:شروع|برگزار) نشده/.test(normalize(row.textContent))) {
        const form = row.querySelector('form[action*="join"]') || details?.querySelector('form[action*="join"]');
        if (form) {
            form.submit();
            return true;
        }
    }
    const expand = row.querySelector('.dtr-control, td[tabindex="0"], td.sorting_1');
    if (!details && expand && !expand.dataset.autExpanded) {
        expand.dataset.autExpanded = 'true';
        expand.click();
    }
}
return null;
""")

# A server has no microphone, so this is the Android flow with listen-only always on.
CONNECT_AUDIO = script(r"""
const connected = "[data-test='leaveAudio'], [data-test='leaveListenOnly'], " +
    "[data-test='audioDropdownMenu'], [data-test='muteMicButton'], [data-test='unmuteMicButton']";
const controls = Array.from(document.querySelectorAll('button, [role="button"]')).filter(visible);
const names = control => ['aria-label', 'title', 'data-tooltip']
    .map(attr => control.getAttribute(attr))
    .concat(label(control)).filter(Boolean)
    .map(text => text.replace(/[\u200e\u200f]/g, '').trim());
const named = (control, pattern) => names(control).some(text => pattern.test(text));
const join = /^(پیوستن به صدا|Join audio)$/i;
const enabled = control => !control.matches(':disabled, [aria-disabled="true"]');
const attempted = window._autAudioControls ??= new WeakMap();
const click = (control, retryAfter = Infinity) => {
    if (!control || !enabled(control)) return null;
    const lastAttempt = attempted.get(control);
    const now = performance.now();
    if (lastAttempt !== undefined && now - lastAttempt < retryAfter) return null;
    attempted.set(control, now);
    control.click();
    return null;
};

const recover = controls.find(control => control.matches('[data-test="helpListenOnlyBtn"]'));
if (recover) return click(recover, 5000);

const listen = controls.find(control => control.matches('[data-test="listenOnlyBtn"]') ||
    named(control, /^(تنها شنونده|فقط شونده|فقط شنونده|فقط گوش دادن|Listen only)$/i));
if (listen) return click(listen);

const settings = document.querySelector('[data-test="audioSettingsModal"]');
if (settings && visible(settings)) {
    const microphone = settings.querySelector('select#inputDeviceSelector');
    if (!microphone || !enabled(microphone)) return null;
    const device = Array.from(microphone.options).find(option => !option.disabled && option.value === 'listen-only');
    if (!device) return null;
    if (microphone.value !== device.value) {
        microphone.value = device.value;
        microphone.dispatchEvent(new Event('change', { bubbles: true }));
        return null;
    }
    const dialog = settings.closest('[role="dialog"], [data-test="audioModal"], dialog');
    return click(controls.find(control => dialog?.contains(control) &&
        (control.matches('[data-test="joinEchoTestButton"]') || named(control, join))));
}

if (controls.some(control => control.matches(connected) || named(control, /^(ترک صدا|Leave audio)$/i))) return true;

return click(controls.find(control => !control.closest('[role="dialog"], [data-test="audioModal"], dialog') &&
    (control.matches('[data-test="joinAudio"]') || named(control, join) ||
        control.querySelector('.icon-bbb-no_audio'))));
""")

# "removed" covers being ejected and being replaced by the same person on another device.
MEETING_STATE = script(r"""
const text = Array.from(document.querySelectorAll(
    '[data-test="meetingEndedModal"], [data-test="meetingEndedModalTitle"], [role="dialog"], [role="alertdialog"], h1, h2'
)).filter(visible).map(label).join(' ');
if (/removed from the (meeting|session)|joined from another|duplicate|از (جلسه|کلاس|نشست) (حذف|اخراج)|اخراج شد/i.test(text)) return 'removed';
if (document.querySelector('[data-test="meetingEndedModal"], [data-test="meetingEndedModalTitle"]') ||
    /(meeting|session) (has )?ended|(جلسه|کلاس|نشست).{0,12}(پایان یافت|به پایان رسید|تمام شد|خاتمه یافت)/i.test(text)) return 'ended';
return null;
""")

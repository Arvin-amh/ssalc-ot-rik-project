const $ = selector => document.querySelector(selector);
const DAYS = [['sat', 'شنبه', 'ش'], ['sun', 'یکشنبه', 'ی'], ['mon', 'دوشنبه', 'د'], ['tue', 'سه‌شنبه', 'س'], ['wed', 'چهارشنبه', 'چ'], ['thu', 'پنجشنبه', 'پ'], ['fri', 'جمعه', 'ج']];
const PLATFORMS = { LMS: 'LMS', NIMA: 'نیما' };
const fa = value => String(value).replace(/\d/g, digit => '۰۱۲۳۴۵۶۷۸۹'[digit]);
const minutes = time => time.split(':').reduce((hours, part) => hours * 60 + Number(part), 0);

let state = null;
let selectedDay = null;
let clockOffset = 0;
let stream = null;
let editing = null;

function element(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function api(method, path, body) {
  let response;
  try {
    response = await fetch('/api/' + path, {
      method,
      headers: { 'X-Requested-With': 'class-runner', ...(body && { 'Content-Type': 'application/json' }) },
      body: body && JSON.stringify(body)
    });
  } catch {
    throw new Error('به سرور وصل نشدم. اینترنت را بررسی کنید و دوباره بزنید.');
  }
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  if (response.status === 401) showWelcome();
  throw new Error(typeof data.detail === 'string' ? data.detail : 'انجام نشد. دوباره امتحان کنید.');
}

// Time in Tehran, by the server's clock
function tehran() {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Tehran', weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
  }).formatToParts(Date.now() + clockOffset).map(part => [part.type, part.value]));
  return { day: parts.weekday.toLowerCase(), minute: Number(parts.hour) * 60 + Number(parts.minute) };
}

function duration(total) {
  const hours = Math.floor(total / 60), rest = total % 60;
  return fa([hours && `${hours} ساعت`, rest && `${rest} دقیقه`].filter(Boolean).join(' و ') || 'کمتر از یک دقیقه');
}

// Signing in
function showWelcome() {
  stream?.close();
  stream = state = null;
  document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close());
  document.body.dataset.tone = '';
  $('#app').hidden = true;
  $('#welcome').hidden = false;
}

function connect(first) {
  $('#welcome').hidden = true;
  $('#app').hidden = false;
  receive(first);
  stream?.close();
  stream = new EventSource('/api/stream');
  stream.onmessage = event => { $('#offline').hidden = true; receive(JSON.parse(event.data)); };
  stream.onerror = async () => {
    $('#offline').hidden = false;
    // The browser reconnects by itself unless the server refused, for example after signing out elsewhere.
    if (stream?.readyState === EventSource.CLOSED) setTimeout(start, 5000);
  };
  syncPush();
  if (!localStorage.toured) showTour();
}

async function start() {
  const token = location.hash.match(/^#login=([\w-]+)$/)?.[1];
  if (token) history.replaceState(null, '', '/');
  try {
    connect(token ? await api('POST', 'login/link', { token }) : await api('GET', 'state'));
  } catch (error) {
    if (state) return;
    showWelcome();
    if (token || error.message.includes('وصل نشدم')) showProblem('#sign-in', error.message);
  }
}

function showProblem(form, text) {
  const problem = $(form).querySelector('.problem');
  problem.textContent = text;
  problem.hidden = !text;
}

async function busy(button, work) {
  button.disabled = true;
  try { return await work(); } finally { button.disabled = false; }
}

$('#sign-in').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target, button = form.querySelector('.main');
  showProblem('#sign-in', '');
  button.textContent = 'در حال ورود به سامانه…';
  busy(button, async () => {
    const data = Object.fromEntries(new FormData(form));
    const first = await api('POST', 'login', { ...data, accept_terms: form.accept_terms.checked });
    form.reset();
    connect(first);
  }).catch(error => showProblem('#sign-in', error.message)).finally(() => { button.textContent = 'ورود'; });
});

// Drawing
const drawn = {};
function whenChanged(name, value, draw) {
  const key = JSON.stringify(value);
  if (drawn[name] === key) return;
  drawn[name] = key;
  draw();
}

function receive(next) {
  state = next;
  clockOffset = new Date(state.now) - Date.now();
  selectedDay ??= tehran().day;
  draw();
}

function draw() {
  if (!state) return;
  const now = tehran();
  drawStatus(now);
  whenChanged('week', [state.classes, selectedDay, now.day], () => drawWeek(now));
  whenChanged('events', state.events, drawEvents);
  $('#expired').hidden = state.user.credentials_ok;
  $('#live').hidden = !state.status.viewable;
  $('#automation').checked = state.user.automation;
  $('#reminder').value = state.user.reminder;
  $('#admin-row').hidden = !state.user.admin;
  $('#username').textContent = state.user.username;
  $('#telegram').hidden = !state.telegram.bot;
  $('#telegram-hint').textContent = state.telegram.linked ? 'وصل است و اعلان می‌گیرد.' : 'اعلان‌ها و کنترل کلاس در تلگرام';
  $('#connect-telegram').textContent = state.telegram.linked ? 'اتصال دوباره' : 'اتصال';
}

function runningClass(now) {
  return state.classes.filter(c => c.enabled && c.days.includes(now.day) && minutes(c.start) <= now.minute && now.minute < minutes(c.end))
    .sort((a, b) => minutes(b.start) - minutes(a.start))[0];
}

function drawStatus(now) {
  const { state: activity, class: current } = state.status;
  const running = runningClass(now);
  const next = state.classes.filter(c => c.enabled && c.days.includes(now.day) && minutes(c.start) > now.minute)
    .sort((a, b) => minutes(a.start) - minutes(b.start))[0];
  let tone = 'rest', headline, detail = '';
  if (activity === 'in_class') {
    [tone, headline, detail] = ['class', `در کلاس ${current.name}`, `${duration(Math.max(0, minutes(current.end) - now.minute))} تا پایان`];
  } else if (activity === 'waiting') {
    [tone, headline, detail] = ['busy', `منتظر شروع ${current.name}`, 'هر سی ثانیه دوباره بررسی می‌کنم.'];
  } else if (activity === 'signing_in') {
    [tone, headline, detail] = ['busy', `در حال ورود به ${current.name}`, `تا ساعت ${fa(current.end)}`];
  } else if (activity === 'discovering') {
    [tone, headline, detail] = ['busy', 'در حال دریافت برنامه', 'درس‌ها را از سامانهٔ دانشگاه می‌خوانم.'];
  } else if (!state.user.credentials_ok) {
    [tone, headline] = ['problem', 'گذرواژه پذیرفته نشد'];
  } else if (running) {
    [headline, detail] = [`الان وقت ${running.name} است`, `تا ساعت ${fa(running.end)}`];
  } else if (next) {
    [headline, detail] = [`${duration(minutes(next.start) - now.minute)} تا ${next.name}`, `ساعت ${fa(next.start)}`];
  } else {
    headline = state.classes.length ? 'امروز کلاس دیگری ندارید' : 'هنوز کلاسی در برنامه نیست';
  }
  if (!state.user.automation && activity === 'idle') detail = [detail, 'ورود خودکار خاموش است.'].filter(Boolean).join('\n');
  whenChanged('status', [headline, detail, tone], () => {
    $('#headline').textContent = headline;
    $('#detail').textContent = detail;
    document.body.dataset.tone = tone;
    $('meta[name=theme-color]').content = getComputedStyle(document.body).getPropertyValue('--field').trim();
  });
  $('#link').hidden = !running || activity === 'discovering';
  $('#join').hidden = !running || activity !== 'idle';
  $('#leave').hidden = !current;
  $('#cancel-discovery').hidden = activity !== 'discovering';
  $('#discover').disabled = activity !== 'idle';
  whenChanged('today', [now.day, new Date().getDate()], () => {
    $('#today').textContent = new Intl.DateTimeFormat('fa-IR', { timeZone: 'Asia/Tehran', weekday: 'long', day: 'numeric', month: 'long' })
      .format(Date.now() + clockOffset);
  });
  whenChanged('arc', [state.classes, selectedDay, now, current?.id, running?.id], () => drawArc(now, current ?? running));
}

// The day runs along a half circle from right to left, like the text.
function drawArc(now, active) {
  const today = state.classes.filter(c => c.days.includes(selectedDay));
  const from = Math.min(7 * 60, ...today.map(c => minutes(c.start)));
  const until = Math.max(21 * 60, ...today.map(c => minutes(c.end)));
  const point = (minute, radius = 160) => {
    const angle = Math.PI * (minute - from) / (until - from);
    return [180 + radius * Math.cos(angle), 184 - radius * Math.sin(angle)];
  };
  const line = (a, b) => `M${point(a)}A160 160 0 0 0 ${point(b)}`;
  const svg = (tag, attributes, text = '') => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    node.textContent = text;
    return node;
  };
  const isToday = selectedDay === now.day;
  const nodes = [svg('path', { class: 'track', d: line(from, until) })];
  for (const c of today) {
    const kind = !c.enabled ? 'off' : isToday && c.id === active?.id ? 'active' : isToday && minutes(c.end) <= now.minute ? 'past' : '';
    nodes.push(svg('path', { class: `class ${kind}`, d: line(minutes(c.start) + 2, minutes(c.end) - 2) }));
  }
  for (let hour = 8; hour <= 20; hour += 2) {
    const [x, y] = point(hour * 60, 136);
    nodes.push(svg('text', { class: 'hour', x, y }, fa(hour)));
  }
  if (isToday && now.minute >= from && now.minute <= until) {
    const [cx, cy] = point(now.minute);
    nodes.push(svg('circle', { class: 'hand', cx, cy, r: 9 }));
  }
  $('#arc').replaceChildren(...nodes);
  $('#arc').setAttribute('aria-label', `${DAYS.find(([id]) => id === selectedDay)[1]}: ${today.length ? today.map(c => `${c.name} ${fa(c.start)} تا ${fa(c.end)}`).join('، ') : 'بدون کلاس'}`);
}

function drawWeek(now) {
  $('#days').replaceChildren(...DAYS.map(([id, name, letter]) => {
    const count = state.classes.filter(c => c.enabled && c.days.includes(id)).length;
    const button = element('button', { className: id === now.day ? 'today' : '', onclick: () => { selectedDay = id; draw(); $(`#days [data-day=${id}]`).focus(); } },
      element('span', { className: 'full', textContent: name }), element('span', { className: 'letter', textContent: letter }),
      element('small', {}, count ? fa(count) : '-', element('span', { className: 'full', textContent: count ? ' کلاس' : '' })));
    button.ariaLabel = `${name}، ${count ? `${fa(count)} کلاس` : 'بدون کلاس'}`;
    button.dataset.day = id;
    button.setAttribute('aria-pressed', id === selectedDay);
    return button;
  }));
  const classes = state.classes.filter(c => c.days.includes(selectedDay));
  $('#classes').replaceChildren(...classes.map(c => {
    const toggle = element('input', { type: 'checkbox', checked: c.enabled, ariaLabel: `ورود خودکار به ${c.name}` });
    toggle.setAttribute('role', 'switch');
    toggle.onchange = () => api('PUT', `classes/${c.id}`, { ...c, enabled: toggle.checked }).catch(error => {
      toggle.checked = c.enabled;
      tell('تغییر ذخیره نشد', error.message);
    });
    return element('li', { className: c.enabled ? '' : 'off' },
      element('button', { onclick: () => openEditor(c), ariaLabel: `ویرایش ${c.name}، ${fa(c.start)} تا ${fa(c.end)}` },
        element('time', {}, fa(c.start), element('small', { textContent: fa(c.end) })),
        element('span', {}, element('span', { className: 'name', textContent: c.name }), element('small', { textContent: PLATFORMS[c.platform] }))),
      toggle);
  }));
  if (!classes.length) {
    $('#classes').append(element('li', { className: 'empty', textContent: state.classes.length ? 'این روز کلاسی ندارید.'
      : 'برنامه را از سامانه بگیرید یا کلاس را دستی اضافه کنید.' }));
  }
}

function drawEvents() {
  const time = new Intl.DateTimeFormat('fa-IR', { timeZone: 'Asia/Tehran', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  const day = new Intl.DateTimeFormat('fa-IR', { timeZone: 'Asia/Tehran', day: 'numeric', month: 'short' });
  $('#events').replaceChildren(...(state.events.length ? state.events.map(({ at, kind, text }) =>
    element('li', {}, element('time', {}, time.format(at * 1000), element('small', { textContent: day.format(at * 1000) })),
      element('span', { className: kind, textContent: fa(text) })))
    : [element('li', { className: 'empty', textContent: 'ورود و خروج کلاس‌ها اینجا ثبت می‌شود.' })]));
}

// Messages
function tell(title, body, ...actions) {
  const dialog = $('#message');
  $('#message-title').textContent = title;
  $('#message-body').textContent = body;
  $('#message-actions').replaceChildren(...actions, element('button', { textContent: actions.length ? 'انصراف' : 'باشه', onclick: () => dialog.close() }));
  if (!dialog.open) dialog.showModal();
  return dialog;
}

const confirmThen = (title, body, action, work) => tell(title, body, element('button', {
  className: 'main', textContent: action,
  onclick: event => busy(event.target, work).then(() => $('#message').close()).catch(error => tell('انجام نشد', error.message))
}));

for (const dialog of document.querySelectorAll('dialog')) {
  dialog.addEventListener('click', event => {
    if (event.target === dialog || event.target.closest('[data-close]')) dialog.close();
  });
}

function press(selector, work) {
  $(selector).addEventListener('click', event => busy(event.currentTarget, () => work())
    .catch(error => tell('انجام نشد', error.message)));
}

// Class controls
press('#join', () => api('POST', 'join'));
press('#leave', () => api('POST', 'leave'));
press('#discover', () => api('POST', 'discover'));
press('#cancel-discovery', () => api('POST', 'discover/cancel'));
press('#link', async () => {
  tell('در حال ساخت لینک', 'سرور با حساب شما لینک ورود را از سامانه می‌گیرد. تا دو دقیقه طول می‌کشد.');
  const { name, url } = await api('POST', 'link');
  if (!url.startsWith('https://')) throw new Error('لینک معتبری از سامانه نرسید.');
  const copy = element('button', { textContent: 'کپی لینک' });
  copy.onclick = () => navigator.clipboard.writeText(url).then(() => { copy.textContent = 'کپی شد'; }, () => { copy.textContent = 'کپی نشد'; });
  // A real link opens reliably on iOS, where a window opened after waiting is blocked.
  tell(name, 'این لینک با نام خود شما وارد کلاس می‌شود. آن را برای کسی نفرستید.',
    element('a', { href: url, target: '_blank', rel: 'noopener noreferrer', textContent: 'ورود به کلاس' }), copy);
});
press('#sign-in-again', async () => { const { username } = state.user; showWelcome(); $('#sign-in').username.value = username; $('#sign-in').password.focus(); });

$('#editor-days').append(...DAYS.map(([id, name]) =>
  element('label', {}, element('input', { type: 'checkbox', name: 'days', value: id }), element('span', { textContent: name }))));

function openEditor(spec) {
  editing = spec;
  const form = $('#editor form');
  form.reset();
  showProblem('#editor', '');
  $('#editor-title').textContent = spec ? 'ویرایش کلاس' : 'افزودن کلاس';
  $('#delete-class').hidden = !spec;
  const values = spec ?? { name: '', start: '', end: '', platform: 'LMS', days: [selectedDay] };
  for (const field of ['name', 'start', 'end', 'platform']) form.elements[field].value = values[field];
  for (const box of form.querySelectorAll('[name=days]')) box.checked = values.days.includes(box.value);
  $('#editor').showModal();
}
$('#add').onclick = () => openEditor(null);
$('#editor form').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target, data = new FormData(form);
  const body = { name: data.get('name'), start: data.get('start'), end: data.get('end'), platform: data.get('platform'),
    days: data.getAll('days'), url: editing?.url ?? '', enabled: editing?.enabled ?? true };
  busy(form.querySelector('.main'), () => api(editing ? 'PUT' : 'POST', editing ? `classes/${editing.id}` : 'classes', body))
    .then(() => $('#editor').close()).catch(error => showProblem('#editor', error.message));
});
$('#delete-class').onclick = () => {
  const { id, name } = editing;
  $('#editor').close();
  confirmThen('حذف کلاس', `«${name}» از برنامه حذف شود؟`, 'حذف', () => api('DELETE', `classes/${id}`));
};

// Settings
$('#open-settings').onclick = () => { showProblem('#settings', ''); $('#settings').showModal(); };
$('#reminder').onchange = event => busy(event.target, () => api('PUT', 'reminder', { minutes: +event.target.value }))
  .catch(error => { event.target.value = state.user.reminder; showProblem('#settings', error.message); });
$('#automation').onchange = event => busy(event.target, () => api('PUT', 'automation', { on: event.target.checked }))
  .catch(error => { event.target.checked = state.user.automation; showProblem('#settings', error.message); });
$('#connect-telegram').onclick = event => busy(event.target, async () => {
  const { url } = await api('POST', 'telegram');
  $('#settings').close();
  tell('اتصال تلگرام', 'بات را باز کنید و Start را بزنید. این لینک ده دقیقه اعتبار دارد.',
    element('a', { href: url, target: '_blank', rel: 'noopener noreferrer', textContent: 'باز کردن بات' }));
}).catch(error => showProblem('#settings', error.message));
$('#logout').onclick = async event => {
  await busy(event.target, async () => {
    await setPush(false).catch(() => {});
    await api('POST', 'logout');
    showWelcome();
  }).catch(error => showProblem('#settings', error.message));
};
$('#delete-account').onclick = () => {
  $('#settings').close();
  confirmThen('حذف حساب', 'گذرواژه، برنامه و سابقهٔ شما از سرور پاک می‌شود. این کار برگشت ندارد.', 'حذف حساب',
    async () => { await api('DELETE', 'account'); showWelcome(); });
};

// Admin: shows whether everything saved can be read back, never the passwords themselves
$('#open-admin').onclick = event => busy(event.target, async () => {
  const { database, accounts } = await api('GET', 'admin');
  const date = at => at ? new Date(at * 1000).toLocaleString('fa-IR', { timeZone: 'Asia/Tehran', dateStyle: 'medium', timeStyle: 'short' }) : 'ثبت نشده';
  $('#database').textContent = `${database.ok ? '✅ دیتابیس سالم است' : '❌ دیتابیس آسیب دیده است'}، ${fa(accounts.length)} حساب`;
  $('#accounts').replaceChildren(...accounts.map(account => {
    const facts = [
      ['گذرواژه', account.password_readable ? '✅ رمزنگاری‌شده و سالم' : '❌ باز نمی‌شود'],
      ['نظر دانشگاه', account.accepted ? '✅ پذیرفته' : '❌ رد شده'],
      ['آخرین تأیید', date(account.verified_at)],
      ['نشست دانشگاه', { true: '✅ سالم', false: '❌ باز نمی‌شود', null: 'ذخیره نشده' }[account.session_readable]],
      ['کلاس‌ها', `${fa(account.classes)}، روشن: ${fa(account.enabled)}`],
      ['تلگرام و دستگاه‌ها', `${fa(account.chats)} و ${fa(account.devices)}`],
      ['آخرین رویداد', date(account.last_event)]
    ];
    const input = element('input', { type: 'password', autocomplete: 'off', maxLength: 256, required: true });
    const result = element('output');
    const form = element('form', {}, element('label', {}, 'آزمون درستی گذرواژه', input), element('button', { textContent: 'مقایسه' }), result);
    form.onsubmit = submit => {
      submit.preventDefault();
      busy(form.querySelector('button'), () => api('POST', `admin/accounts/${account.id}/compare`, { password: input.value }))
        .then(({ same }) => { result.textContent = same ? '✅ دقیقاً یکی است.' : '❌ یکی نیست.'; form.reset(); })
        .catch(error => { result.textContent = error.message; });
    };
    return element('details', { open: accounts.length === 1 }, element('summary', { textContent: account.username, dir: 'ltr' }),
      element('dl', {}, ...facts.flatMap(([name, value]) => [element('dt', { textContent: name }), element('dd', { textContent: value })])), form);
  }));
  $('#settings').close();
  $('#admin').showModal();
}).catch(error => showProblem('#settings', error.message));
$('#show-tour').onclick = () => { $('#settings').close(); showTour(); };

// Notifications
const canPush = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
const onApple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

async function subscription() {
  // "ready" never settles when registration failed, so ask for the registration itself.
  const registration = canPush && await navigator.serviceWorker.getRegistration();
  return registration ? registration.pushManager.getSubscription() : null;
}
async function syncPush() {
  const current = await subscription().catch(() => null);
  $('#push').checked = Boolean(current);
  // Tell the server again: another account may have used this browser.
  if (current && state) api('POST', 'push', current.toJSON()).catch(() => {});
}
async function setPush(on) {
  const current = await subscription();
  if (!on) {
    if (current) { await api('POST', 'push/remove', { endpoint: current.endpoint }); await current.unsubscribe(); }
    return;
  }
  if (!canPush) {
    throw new Error(onApple ? 'در آیفون اول برنامه را نصب کنید: در سافاری دکمهٔ اشتراک‌گذاری را بزنید، «Add to Home Screen» را انتخاب کنید و میرزا را از صفحهٔ اصلی باز کنید.'
      : 'این مرورگر اعلان وب ندارد. از کروم، اج یا فایرفاکس استفاده کنید.');
  }
  if (await Notification.requestPermission() !== 'granted') throw new Error('اجازهٔ اعلان داده نشد. آن را در تنظیمات مرورگر برای این سایت روشن کنید.');
  const registration = await navigator.serviceWorker.ready;
  const key = Uint8Array.from(atob(state.push_key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
  const created = current ?? await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key })
    .catch(() => { throw new Error('سرویس اعلان مرورگر در دسترس نیست. اتصال اینترنت را بررسی کنید.'); });
  await api('POST', 'push', created.toJSON());
}
$('#push').onchange = event => {
  const box = event.target;
  showProblem('#settings', '');
  busy(box, () => setPush(box.checked)).catch(error => { box.checked = !box.checked; showProblem('#settings', error.message); });
};

// Live view: ask for a new picture only while someone is looking
setInterval(() => {
  if (state?.status.viewable && $('#live').open && !document.hidden) $('#screen').src = `/api/screen?${Date.now()}`;
}, 3000);
$('#live').ontoggle = () => { if ($('#live').open) $('#screen').src = `/api/screen?${Date.now()}`; };

// First-run guide
const TOUR = [
  ['.dial', 'قوس روز', 'کلاس‌های روز از راست به چپ روی قوس می‌نشینند و دایره، ساعت الان است. رنگ صفحه وضعیت را نشان می‌دهد: آبی یعنی منتظر، زرد یعنی در حال ورود، سبز یعنی در کلاس.'],
  ['#week-title', 'برنامهٔ هفته', 'روز را انتخاب کنید، کلاس را روشن یا خاموش کنید و برای تغییر ساعت یا سامانه روی نام آن بزنید.'],
  ['#discover', 'دریافت از سامانه', 'درس‌ها و ساعت‌ها را از پیشخوان دانشگاه می‌خواند. انتخاب‌های قبلی شما می‌ماند.'],
  ['#open-settings', 'تنظیمات', 'اعلان این دستگاه، اتصال تلگرام و ورود خودکار اینجاست.']
];
let tourStep = 0;
function showTour() {
  tourStep = 0;
  $('#tour').hidden = false;
  $('#app').inert = true;
  drawTour();
}
function drawTour() {
  const [selector, title, body] = TOUR[tourStep];
  const target = $(selector), card = $('#tour .card');
  target.scrollIntoView({ block: 'center' });
  const box = target.getBoundingClientRect();
  Object.assign($('#tour .spot').style, { left: `${box.left - 6}px`, top: `${box.top - 6}px`, width: `${box.width + 12}px`, height: `${box.height + 12}px` });
  $('#tour-title').textContent = title;
  card.querySelector('p').textContent = body;
  card.querySelector('[data-next]').textContent = tourStep === TOUR.length - 1 ? 'پایان' : 'بعدی';
  const below = box.bottom + card.offsetHeight + 28 < innerHeight;
  card.style.top = `${below ? box.bottom + 18 : Math.max(16, box.top - card.offsetHeight - 18)}px`;
  card.focus();
}
function endTour() {
  localStorage.toured = 'yes';
  $('#tour').hidden = true;
  $('#app').inert = false;
  scrollTo(0, 0);
}
$('#tour [data-next]').onclick = () => { if (++tourStep < TOUR.length) drawTour(); else endTour(); };
$('#tour [data-skip]').onclick = endTour;
addEventListener('keydown', event => { if (event.key === 'Escape' && !$('#tour').hidden) endTour(); });
addEventListener('resize', () => { if (!$('#tour').hidden) drawTour(); });

setInterval(draw, 10_000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) draw(); });
start();

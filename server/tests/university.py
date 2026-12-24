"""A stand-in for the university sites. It answers on their real addresses without any network."""
from urllib.parse import parse_qs, urlsplit

from app.portal import Portal

USERNAME, PASSWORD = "9931000", "correct-password"
COURSE = "https://lmshome.aut.ac.ir/panel/myLesson/4051/3106183/02"
JOIN = "https://blue10.aut.ac.ir/bigbluebutton/api/join?meetingID=1&fullName=me&checksum=abc"
CLIENT = "https://blue10.aut.ac.ir/html5client/?sessionToken=t1"

DASHBOARD = """
<div id="tutorial"><div>آشنایی با پیشخوان فراروم</div>
  <button aria-label="بستن" onclick="document.querySelector('#tutorial').remove()">×</button><button>رد شدن</button></div>
<div data-tour="tour-dash-term"><p>نیمسال انتخاب‌شده</p><p id="term">4042 — نیمسال دوم 1404</p>
  <button>تغییر نیمسال</button><button onclick="showCurrent()">ترم جاری</button></div>
<div data-tour="tour-dash-courses" id="old"><a class="course-row" href="/panel/myLesson/4042/3101000/01"><p>درس ترم قبل</p><p>گروه 01</p>
  <p>شنبه 08:00–10:00</p><span class="view-btn">مشاهده</span></a></div>
<script>function showCurrent() { setTimeout(() => {
  document.getElementById('term').innerHTML = '4051 — نیمسال اول 1405<span>(جاری)</span>';
  document.getElementById('old').outerHTML = document.getElementById('current').innerHTML; }, 300); }</script>
<template id="current"><div data-tour="tour-dash-courses">
  <a class="course-row" href="/panel/myLesson/4051/3107073/01"><span>دستیار</span><p>داده کاوی</p><p>گروه 01</p>
    <p>شنبه 09:15–10:45</p><span class="view-btn">مشاهده</span></a>
  <a class="course-row" href="/panel/myLesson/4042/3101000/01"><span>دانشجو</span><p>درس ترم قبل</p><p>گروه 01</p>
    <p>شنبه 08:00–10:00</p><span class="view-btn">مشاهده</span></a>
  <a class="course-row" href="/panel/myLesson/4051/3106183/01"><p>سیستم های عامل</p><p>گروه 01</p>
    <p>یکشنبه 15:00–16:30</p><span class="view-btn">مشاهده</span></a>
  <a class="course-row" href="/panel/myLesson/4051/3106183/02"><p>شبکه‌های کامپیوتری</p><p>گروه 02</p>
    <p>شنبه ۱۰:۰۰–۱۲:۰۰، دوشنبه ۱۰:۰۰–۱۲:۰۰</p><span class="view-btn">مشاهده</span></a>
</div></template>"""

MEETING = """
<div role="dialog" id="audio"><button data-test="microphoneBtn" onclick="window.microphone = true">میکروفون</button>
  <button data-test="listenOnlyBtn" onclick="audio.hidden = true; leave.hidden = false">تنها شنونده</button></div>
<button id="leave" data-test="leaveAudio" hidden>ترک صدا</button>
<div role="dialog" id="over" hidden><h1></h1></div>
<script src="/html5client/app.js"></script>
<script>
  const audio = document.getElementById('audio'), leave = document.getElementById('leave');
  window.closeWith = text => { document.querySelector('#over h1').textContent = text; document.getElementById('over').hidden = false; };
</script>"""


class University(Portal):
    sso_button = 'ورود با حساب دانشگاهی (SSO)'
    def __init__(self, chromium_path: str):
        super().__init__(chromium_path)
        self.live = True
        self.password_posts = []  # (host, username, password) for every sign-in form sent
        self.client_scripts = 0  # how many times a meeting client really started

    async def prepare(self, context):
        async def answer(route):
            request, parts = route.request, urlsplit(route.request.url)
            cookies = {c["name"] for c in await context.cookies(f"https://{parts.netloc}/")}
            body = self.page(parts, request, cookies)
            if body is None:
                await route.fulfill(status=404, body="")
            else:
                await route.fulfill(content_type="text/html; charset=utf-8", body="<!doctype html>" + body)
        await context.route("**/*", answer)

    @staticmethod
    def go(url):
        return f"<script>location.replace({url!r})</script>"

    def page(self, parts, request, cookies):
        host, path = parts.netloc, parts.path
        if host == "lmshome.aut.ac.ir":
            if path == "/login":
                # Everything but the named button leads away from the sign-in form.
                return f"""<script>const wrong = () => location.href = 'https://lms.aut.ac.ir/wrong'</script>
                  <button role="tab" onclick="wrong()">حساب دانشگاهی</button><button role="tab" onclick="wrong()">نام کاربری و رمز</button>
                  <button disabled>{self.sso_button}</button><button onclick="wrong()">ورود با Moodle</button>
                  <button onclick="location.href='https://accounts.aut.ac.ir/cas/login?service=lms'">
                  <span>{self.sso_button}</span></button>"""
            if path == "/signed-in":
                return "<script>document.cookie='lms=1; path=/; secure'; location.replace('/panel/dashboard')</script>"
            if "lms" not in cookies:
                return self.go("/login")
            if path == "/panel/dashboard":
                return DASHBOARD
            if path.startswith("/panel/myLesson/"):
                row = (f'<form action="{JOIN}" target="_blank" method="post"><button>ورود</button></form>'
                       if self.live else "هنوز شروع نشده")
                return f"<table><tr><td>۸:۰۰–۱۰:۰۰</td><td><button onclick='window.wrong=1'>ورود</button></td></tr>" \
                       f"<tr><td>۱۰:۰۰–۱۲:۰۰</td><td>{row}</td></tr></table>"
        if host == "lms.aut.ac.ir":
            if path == "/signed-in":
                return "<script>document.cookie='nima=1; path=/; secure'; location.replace('/users-panel/announcements-list')</script>"
            if "nima" not in cookies:
                return self.go("https://courses.aut.ac.ir/login/index.php")
            return f"""<app-users-panel-ongoing-meetings><table><tbody><tr><td>شبكه‌هاي كامپيوتري</td><td>10:00 - 12:00</td>
              <td><button name="join" onclick="location.href='{JOIN}'">پیوستن</button></td></tr></tbody></table>"""
        if host == "courses.aut.ac.ir" and path == "/login/index.php":
            return """<input id="username"><input id="password" type="password"><button type="submit">ورود</button>
              <a class="login-identityprovider-btn" href="https://accounts.aut.ac.ir/cas/login?service=nima">ورود با سامانه یکپارچه</a>"""
        if host == "accounts.aut.ac.ir" and path == "/cas/login":
            error = ""
            if request.method == "POST":
                form = {k: v[0] for k, v in parse_qs(request.post_data or "").items()}
                self.password_posts.append((host, form.get("username"), form.get("password")))
                if (form.get("username"), form.get("password")) == (USERNAME, PASSWORD):
                    service = parse_qs(parts.query)["service"][0]
                    return self.go({"lms": "https://lmshome.aut.ac.ir/signed-in",
                                    "nima": "https://lms.aut.ac.ir/signed-in"}[service])
                error = "<div id='msg'>نام کاربری یا گذرواژه نادرست است</div>"
            return f"""{error}<form method="post"><input id="username" name="username">
              <input id="password" name="password" type="password"><input type="submit" name="submit" value="ورود"></form>"""
        if host == "blue10.aut.ac.ir":
            if path.endswith("/api/join"):
                return self.go(CLIENT)
            if path.endswith("app.js"):
                self.client_scripts += 1
                return "/**/"
            return MEETING
        return None

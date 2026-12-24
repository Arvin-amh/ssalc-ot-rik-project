import pytest

from app import pages
from app.portal import BadCredentials, is_client_page, place
from app.schedule import ClassSpec
from university import CLIENT, COURSE, JOIN, PASSWORD, USERNAME

NETWORKS = ClassSpec("شبکه‌های کامپیوتری", ("sat",), "10:00", "12:00", "LMS", COURSE)


@pytest.mark.parametrize("url, name", [
    ("https://accounts.aut.ac.ir/cas/login?service=x", "cas"),
    ("http://accounts.aut.ac.ir/cas/login", "other"),
    ("https://accounts.aut.ac.ir.evil.test/cas/login", "other"),
    ("https://accounts.aut.ac.ir/casino", "other"),
    ("https://lmshome.aut.ac.ir/", "lms_landing"),
    ("https://lmshome.aut.ac.ir/panel/home", "lms"),
    ("https://courses.aut.ac.ir/login/index.php", "nima_login"),
    ("https://lms.aut.ac.ir/users-panel/announcements-list", "nima"),
    ("https://blue10.aut.ac.ir/fararoom4aut", "client"),
])
def test_names_pages_by_exact_host(url, name):
    assert place(url) == name


@pytest.mark.parametrize("platform", ["LMS", "NIMA"])
async def test_signs_in_and_reuses_the_session(core, platform):
    portal = core.portal
    async with portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.sign_in(platform)
        state = await visit.state()
    assert portal.password_posts == [("accounts.aut.ac.ir", USERNAME, PASSWORD)]
    async with portal.visit(USERNAME, PASSWORD, state) as visit:
        await visit.sign_in(platform)
    assert len(portal.password_posts) == 1


async def test_the_earlier_sign_in_button_still_works(core):
    core.portal.sso_button = "ورود از طریق احراز هویت مرکزی (SSO)"
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.sign_in("LMS")


async def test_a_wrong_password_is_sent_only_once(core):
    async with core.portal.visit(USERNAME, "wrong", None) as visit:
        with pytest.raises(BadCredentials):
            await visit.sign_in("LMS")
    assert len(core.portal.password_posts) == 1


async def test_reads_the_timetable(core):
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.sign_in("LMS")
        courses = await visit.courses()
        everything = await visit.courses(assisting=True)
    # The dashboard opens on last semester, and lists a course this person only assists.
    assert {c.name for c in everything} - {c.name for c in courses} == {"داده کاوی"}
    assert [(c.name, c.days, c.start, c.end) for c in courses] == [
        ("سیستم های عامل", ("sun",), "15:00", "16:30"),
        ("شبکه‌های کامپیوتری", ("sat", "mon"), "10:00", "12:00"),
    ]
    assert courses[1].url == COURSE


@pytest.mark.parametrize("spec", [
    NETWORKS,
    ClassSpec("شبكه‌هاي كامپيوتري", ("sat",), "10:00", "12:00"),
    ClassSpec("شبکه‌های کامپیوتری", ("sat",), "10:00", "12:00", "NIMA"),
], ids=["course address", "course name only", "nima"])
async def test_enters_the_class_as_a_listener(core, spec):
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.sign_in(spec.platform)
        page = await visit.join(spec)
        assert is_client_page(page.url)
        assert await visit.connect_audio(page, 10)
        assert await page.evaluate("window.microphone") is None
        assert visit.link == JOIN
        await page.evaluate("closeWith('جلسه به پایان رسید')")
        assert await visit.watch(page) == "ended"


async def test_personal_link_does_not_start_a_client(core):
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.sign_in("LMS")
        assert await visit.personal_link(NETWORKS) == JOIN
    assert core.portal.client_scripts == 0


async def test_chooses_listen_only_in_the_new_audio_settings(core):
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        page = visit.page
        await page.goto(CLIENT)
        await page.set_content("""
            <button id="open" aria-label="پیوستن به صدا"
                onclick="document.querySelector('[role=dialog]').hidden = false; this.hidden = true">صدا</button>
            <div role="dialog" data-test="audioModal" hidden>
                <div data-test="audioSettingsModal"><select id="inputDeviceSelector"
                    onchange="document.querySelector('#join').disabled = false">
                    <option value="device">Microphone</option><option value="listen-only">فقط گوش کردن</option></select></div>
                <button id="join" data-test="joinEchoTestButton" disabled onclick="
                    this.closest('[role=dialog]').hidden = true; document.querySelector('#leave').hidden = false;">پیوستن به صدا</button>
            </div><button id="leave" data-test="audioDropdownMenu" hidden>منو</button>""")
        results = [await page.evaluate(pages.CONNECT_AUDIO, {}) for _ in range(4)]
        assert results == [None, None, None, True]
        assert await page.evaluate("document.querySelector('select').value") == "listen-only"


@pytest.mark.parametrize("text, state", [
    ("You have been removed from the meeting", "removed"),
    ("شما از جلسه اخراج شدید", "removed"),
    ("This session has ended", "ended"),
    ("به کلاس خوش آمدید", None),
])
async def test_reads_how_the_meeting_closed(core, text, state):
    async with core.portal.visit(USERNAME, PASSWORD, None) as visit:
        await visit.page.set_content(f"<div role='dialog'>{text}</div>")
        assert await visit.page.evaluate(pages.MEETING_STATE, {}) == state

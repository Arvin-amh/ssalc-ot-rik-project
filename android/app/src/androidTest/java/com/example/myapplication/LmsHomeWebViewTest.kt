package com.example.myapplication

import android.annotation.SuppressLint
import android.content.ContextWrapper
import android.webkit.WebView
import android.webkit.WebViewClient
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.widget.FrameLayout
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.nio.file.Files
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(AndroidJUnit4::class)
class LmsHomeWebViewTest {

    @Test
    fun opensPortalLoginAndCentralSso() {
        withPage(
            LmsHomePage.HOME,
            """<a href="/login" onclick="event.preventDefault(); this.dataset.clicked = 'yes'">
                <button>ورود به سامانه</button>
            </a>"""
        ) { view ->
            assertEquals("true", evaluate(view, LmsHomePage.script(LmsHomePage.HOME, LmsHomePage.OPEN_LOGIN)))
            assertEquals("\"yes\"", evaluate(view, "document.querySelector('a').dataset.clicked"))
        }

        val url = LmsHomePage.HOME + "login"
        withPage(
            url,
            """<button type="button" disabled>ورود از طریق احراز هویت مرکزی (SSO)</button>
               <button type="button" onclick="this.dataset.clicked = 'yes'">
                   <span>ورود از طریق احراز هویت مرکزی (SSO)</span>
               </button>"""
        ) { view ->
            assertEquals("true", evaluate(view, LmsHomePage.script(url, LmsHomePage.OPEN_SSO)))
            assertEquals("\"yes\"", evaluate(view, "document.querySelector('button:not(:disabled)').dataset.clicked"))
        }
    }

    @Test
    fun opensBbbAudioAndConfirmsWithNoMicrophoneSelected() {
        val url = "https://bbb.example.test/html5client/join"
        withPage(
            url,
            """
                <button id="open" aria-label="پیوستن به صدا"
                    onclick="document.querySelector('[role=dialog]').hidden = false; this.hidden = true"></button>
                <div role="dialog" data-test="audioModal" hidden>
                    <div data-test="audioSettingsModal">
                        <select id="inputDeviceSelector" onchange="document.querySelector('#join').disabled = false">
                            <option value="device">Microphone</option>
                            <option value="listen-only">بدون میکروفون (فقط گوش کردن)</option>
                        </select>
                    </div>
                    <button id="join" data-test="joinEchoTestButton" disabled onclick="
                        this.closest('[role=dialog]').hidden = true;
                        document.querySelector('#leave').hidden = false;
                    ">پیوستن به صدا</button>
                </div>
                <button id="leave" data-test="audioDropdownMenu" hidden></button>
            """.trimIndent()
        ) { view ->
            val connect = LmsHomePage.script(url, BbbAudioPage.CONNECT_AUDIO)
            assertEquals("null", evaluate(view, connect))
            assertEquals("false", evaluate(view, "document.querySelector('[role=dialog]').hidden"))
            assertEquals("null", evaluate(view, connect))
            assertEquals("\"listen-only\"", evaluate(view, "document.querySelector('select').value"))
            assertEquals("null", evaluate(view, connect))
            assertEquals("true", evaluate(view, connect))
        }
    }

    @Test
    fun joinsLegacyBbbListenOnlyWhenAudioDialogOpensAutomatically() {
        val url = "https://bbb.example.test/html5client/join"
        withPage(
            url,
            """
                <div role="dialog">
                    <button aria-label="Microphone" onclick="window.microphone = true">Microphone</button>
                    <button aria-label="تنها شنونده" data-test="listenOnlyBtn"
                        onclick="window.listenOnly = true">تنها شنونده</button>
                </div>
            """.trimIndent()
        ) { view ->
            val connect = LmsHomePage.script(url, BbbAudioPage.CONNECT_AUDIO)
            assertEquals("null", evaluate(view, connect))
            assertEquals("true", evaluate(view, "window.listenOnly"))
            assertEquals("null", evaluate(view, "window.microphone"))
        }
    }

    @Test
    fun usesListenOnlyWhenTheBbbMicrophoneFails() {
        val url = "https://bbb.example.test/html5client/join"
        withPage(
            url,
            """
                <button data-test="joinAudio" onclick="window.joinToolbarClicked = true">پیوستن به صدا</button>
                <div role="dialog" data-test="audioModal">
                    <p>NotReadableError</p>
                    <button onclick="window.micRetry = true">دوباره امتحان کنید</button>
                    <button data-test="helpListenOnlyBtn" onclick="window.audioRetry = (window.audioRetry ?? 0) + 1">
                        تنها شنونده
                    </button>
                </div>
            """.trimIndent()
        ) { view ->
            val connect = LmsHomePage.script(url, BbbAudioPage.CONNECT_AUDIO)
            assertEquals("null", evaluate(view, connect))
            assertEquals("null", evaluate(view, connect))
            assertEquals("1", evaluate(view, "window.audioRetry"))
            assertEquals("null", evaluate(view, "window.micRetry"))
            assertEquals("null", evaluate(view, "window.joinToolbarClicked"))
        }
    }

    @Test
    fun dismissesTutorialAndOpensTheRequestedCourseGroup() {
        val url = LmsHomePage.HOME + "panel/dashboard"
        val secondCourse = LmsHomePage.HOME + "panel/myLesson/4051/3106183/02"
        withPage(
            url,
            """
                <div id="tutorial">
                    <div>آشنایی با پیشخوان فراروم</div>
                    <button aria-label="بستن" onclick="document.querySelector('#tutorial').remove()">×</button>
                    <button>رد شدن</button>
                </div>
                <div data-tour="tour-dash-courses">
                    <a class="course-row" href="/panel/myLesson/4051/3106183/01"
                       onclick="event.preventDefault(); this.dataset.clicked = 'yes'">
                        <p>سیستم های عامل</p><p>گروه 01</p><p>یکشنبه 15:00–16:30</p>
                        <span class="view-btn">مشاهده</span>
                    </a>
                    <a class="course-row" href="/panel/myLesson/4051/3106183/02"
                       onclick="event.preventDefault(); this.dataset.clicked = 'yes'">
                        <p>سیستم های عامل</p><p>گروه 02</p><p>یکشنبه 16:30–18:00، سه‌شنبه 16:30–18:00</p>
                        <span class="view-btn">مشاهده</span>
                    </a>
                </div>
            """.trimIndent()
        ) { view ->
            val read = LmsHomePage.script(url, LmsHomePage.READ_COURSES)
            assertEquals("null", evaluate(view, read))
            assertEquals("true", evaluate(view, "document.querySelector('#tutorial') === null"))

            val courses = JSONArray(evaluate(view, read))
            assertEquals(2, courses.length())
            val group = courses.getJSONObject(1)
            assertEquals(secondCourse, group.getString("url"))
            assertEquals(
                listOf(Triple("sun", "16:30", "18:00"), Triple("tue", "16:30", "18:00")),
                ClassDiscoveryManager.parseScheduleText(group.getString("schedule"))
            )
            assertEquals("true", evaluate(view, LmsHomePage.script(url, LmsHomePage.openCourse(secondCourse))))
            assertEquals("\"/panel/myLesson/4051/3106183/02\"", evaluate(view, "document.querySelector('[data-clicked]').getAttribute('href')"))
        }
    }

    @Test
    fun keepsCourseGroupsDistinctInTheSavedSchedule() {
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val directory = Files.createTempDirectory(app.cacheDir.toPath(), "schedule-test").toFile()
        val context = object : ContextWrapper(app) {
            override fun getFilesDir() = directory
        }
        try {
            val url = LmsHomePage.HOME + "panel/myLesson/4051/3106183/"
            val first = ClassDiscoveryManager.DiscoveredClass(
                "سیستم های عامل", url + "01", listOf("sun"), "15:00", "16:30"
            )
            val second = first.copy(url = url + "02")
            ClassDiscoveryManager.saveDiscoveredClasses(context, listOf(first, second))
            val saved = ClassDiscoveryManager.loadDiscoveredClasses(context)
            assertEquals(listOf(first, second), saved)

            ClassDiscoveryManager.generateScheduleJson(context, saved)
            val schedule = JSONArray(ClassDiscoveryManager.loadScheduleJson(context))
            assertEquals(2, schedule.length())
            assertEquals(url + "01", schedule.getJSONObject(0).getString("url"))
            assertEquals(url + "02", schedule.getJSONObject(1).getString("url"))
        } finally {
            directory.deleteRecursively()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun withPage(url: String, html: String, check: (WebView) -> Unit) {
        val loaded = CountDownLatch(1)
        lateinit var view: WebView
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val container = FrameLayout(activity)
                activity.addContentView(container, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
                view = WebView(activity)
                container.addView(view, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
                view.settings.javaScriptEnabled = true
                view.webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView, url: String) {
                        loaded.countDown()
                    }
                }
                view.loadDataWithBaseURL(url, "<meta charset='utf-8'>$html", "text/html", "UTF-8", url)
            }
            try {
                assertTrue("Fixture page did not load", loaded.await(15, TimeUnit.SECONDS))
                check(view)
            } finally {
                scenario.onActivity {
                    (view.parent as? FrameLayout)?.removeView(view)
                    view.destroy()
                }
            }
        }
    }

    private fun evaluate(view: WebView, script: String): String {
        val done = CountDownLatch(1)
        var result = ""
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            view.evaluateJavascript(script) {
                result = it
                done.countDown()
            }
        }
        assertTrue("WebView did not return a result", done.await(10, TimeUnit.SECONDS))
        return result
    }
}

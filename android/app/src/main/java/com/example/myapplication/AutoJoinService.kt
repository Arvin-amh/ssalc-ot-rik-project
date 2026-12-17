package com.example.myapplication

import android.annotation.SuppressLint
import android.app.*
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.net.Uri
import android.net.http.SslError
import android.os.*
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.*
import android.widget.FrameLayout
import androidx.core.app.NotificationCompat
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.*

data class ClassSpec(
    val name: String,
    val startTime: String,
    val endTime: String,
    val days: List<String>,
    val platform: String,
    val url: String = ""
)

class AutoJoinService : Service() {

    private lateinit var webView: WebView
    private lateinit var windowManager: WindowManager
    private lateinit var backgroundLayoutParams: WindowManager.LayoutParams
    private var isWebViewInBackground = false

    private enum class FlowState {
        IDLE,
        NAVIGATING_TO_HOME,
        LMS_LANDING,
        LMS_LOGIN,
        WAITING_SSO_BUTTON,
        ON_CAS_PAGE,
        LMS_DASHBOARD,
        LMS_COURSE_PAGE,
        LMS_BBB_JOINING,
        IN_CLASS,
        NIMA_DASHBOARD,
    }

    private var flowState = FlowState.IDLE
    private var activeSpec: ClassSpec? = null
    private var refreshCount = 0
    private val maxRefreshes = 30

    private val mainHandler = Handler(Looper.getMainLooper())
    private val discoveryAfterReset = Runnable { startDiscoveryFlow() }
    private var destroyed = false
    private var pendingReloadRunnable: Runnable? = null
    private var pendingClassEndRunnable: Runnable? = null
    private var casInjectedForUrl: String? = null
    private var lmsPageRequest = 0
    private var lmsPageUrl: String? = null
    private var wakeLock: PowerManager.WakeLock? = null

    // ── Schedule ─────────────────────────────────────────────────────────────
    private val schedule = mutableListOf<ClassSpec>()
    private val alarmTimers = mutableListOf<Timer>()

    // ── Discovery ────────────────────────────────────────────────────────────
    var isDiscovering = false
        private set
    private val discoveryTimeout = Runnable { lmsPageTimedOut("the signed-in dashboard") }
    var discoveryCompleteListener: ((count: Int?) -> Unit)? = null

    // ── Logging ──────────────────────────────────────────────────────────────
    private val logHistory = mutableListOf<String>()
    var logUpdateListener: ((String) -> Unit)? = null
    var portalPageListener: ((Boolean) -> Unit)? = null

    fun hasPortalPage(): Boolean = !webView.url.isNullOrBlank() && webView.url != "about:blank"

    fun log(msg: String) {
        val time = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        val line = "[$time] $msg"
        logHistory.add(line)
        if (logHistory.size > 200) logHistory.removeAt(0)
        mainHandler.post { logUpdateListener?.invoke(logHistory.joinToString("\n")) }
    }

    fun getFullLogs() = if (logHistory.isEmpty()) "System idle..." else logHistory.joinToString("\n")

    inner class LocalBinder : Binder() {
        fun getService(): AutoJoinService = this@AutoJoinService
    }
    private val binder = LocalBinder()

    override fun onCreate() {
        super.onCreate()
        windowManager = getSystemService(WINDOW_SERVICE) as WindowManager
        startForegroundNotification()
        setupWebView()
        attachToBackground()
        loadSchedule()
        registerAlarms()
        checkCatchUp()
        log("✅ Service started.")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when {
            intent?.getBooleanExtra("RESET_SESSION", false) == true -> {
                resetWebSession()
                if (intent.getBooleanExtra("DISCOVER_CLASSES", false)) {
                    mainHandler.postDelayed(discoveryAfterReset, 1_500L)
                }
            }
            intent?.getBooleanExtra("DISCOVER_CLASSES", false) == true -> {
                if (!isDiscovering) startDiscoveryFlow()
            }
            intent?.getBooleanExtra("CANCEL_DISCOVERY", false) == true -> cancelDiscovery()
            intent?.getBooleanExtra("RELOAD_SCHEDULE", false) == true -> {
                loadSchedule(); registerAlarms()
            }
            intent?.getBooleanExtra("GO_TO_CLASS", false) == true -> goToClass()
            intent?.getStringExtra("CLASS_SPEC_JSON") != null ->
                startJoinFlow(parseSpecFromJson(intent.getStringExtra("CLASS_SPEC_JSON")!!))
            intent?.getStringExtra("COURSE_URL") == "TEST" -> testLogin()
        }
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onUnbind(intent: Intent?): Boolean {
        logUpdateListener = null
        portalPageListener = null
        discoveryCompleteListener = null
        try { attachToBackground() } catch (_: Exception) {}
        return true
    }

    override fun onDestroy() {
        destroyed = true
        alarmTimers.forEach { it.cancel() }
        mainHandler.removeCallbacksAndMessages(null)
        releaseWakeLock()
        lmsPageRequest++
        webView.stopLoading()
        detachWebViewSafely()
        webView.destroy()
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }

    private fun loadSchedule() {
        schedule.clear()
        try {
            val arr = JSONArray(ClassDiscoveryManager.loadScheduleJson(this))
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val days = (0 until o.getJSONArray("days").length()).map { o.getJSONArray("days").getString(it) }
                schedule.add(ClassSpec(o.getString("name"), o.getString("start"), o.getString("end"), days, o.optString("platform", "LMS").uppercase(), o.optString("url")))
            }
            log("📅 Loaded ${schedule.size} class(es).")
        } catch (e: Exception) { log("⚠️ Schedule: ${e.message}") }
    }

    private fun registerAlarms() {
        alarmTimers.forEach { it.cancel() }
        alarmTimers.clear()
        if (schedule.isEmpty()) return

        val dayMap = mapOf(Calendar.SUNDAY to "sun", Calendar.MONDAY to "mon", Calendar.TUESDAY to "tue", Calendar.WEDNESDAY to "wed", Calendar.THURSDAY to "thu", Calendar.FRIDAY to "fri", Calendar.SATURDAY to "sat")
        val timer = Timer(true).also { alarmTimers.add(it) }
        timer.scheduleAtFixedRate(object : TimerTask() {
            override fun run() {
                val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
                val today = dayMap[cal.get(Calendar.DAY_OF_WEEK)] ?: return
                val nowStr = "%02d:%02d".format(Locale.ROOT, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))

                for (spec in schedule) {
                    if (today !in spec.days || spec.startTime != nowStr) continue
                    mainHandler.post {
                        if (destroyed) return@post
                        if (flowState != FlowState.IDLE) forceResetAndJoin(spec)
                        else startJoinFlow(spec)
                    }
                }
            }
        }, (60 - Calendar.getInstance().get(Calendar.SECOND)) * 1000L, 60_000L)
    }

    private fun checkCatchUp() {
        val dayMap = mapOf(Calendar.SUNDAY to "sun", Calendar.MONDAY to "mon", Calendar.TUESDAY to "tue", Calendar.WEDNESDAY to "wed", Calendar.THURSDAY to "thu", Calendar.FRIDAY to "fri", Calendar.SATURDAY to "sat")
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
        val today = dayMap[cal.get(Calendar.DAY_OF_WEEK)] ?: return
        val now = "%02d:%02d".format(Locale.ROOT, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))

        schedule.firstOrNull { today in it.days && now >= it.startTime && now < it.endTime }?.let {
            mainHandler.postDelayed({ startJoinFlow(it) }, 2_000L)
        }
    }

    private fun scheduleClassEndTimer(spec: ClassSpec) {
        cancelClassEndTimer()
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
        val endParts = spec.endTime.split(":")
        val endCal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran")).apply {
            set(Calendar.HOUR_OF_DAY, endParts[0].toInt()); set(Calendar.MINUTE, endParts[1].toInt()); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
        }
        val delayMs = endCal.timeInMillis - cal.timeInMillis
        if (delayMs <= 0) { onClassEnded(spec); return }

        val r = Runnable { pendingClassEndRunnable = null; onClassEnded(spec) }
        pendingClassEndRunnable = r
        mainHandler.postDelayed(r, delayMs)
    }

    private fun cancelClassEndTimer() {
        pendingClassEndRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingClassEndRunnable = null
    }

    private fun onClassEnded(endedSpec: ClassSpec) {
        cancelClassEndTimer()
        cancelPendingReload()

        if (activeSpec == endedSpec) {
            flowState = FlowState.IDLE
            activeSpec = null
            refreshCount = 0

            val nextClass = findCurrentlyActiveClass(exclude = endedSpec)
            if (nextClass != null) mainHandler.postDelayed({ startJoinFlow(nextClass) }, 2_000L)
            else { releaseWakeLock(); updateNotification("Watching your schedule..."); webView.loadUrl("about:blank") }
        }
    }

    private fun findCurrentlyActiveClass(exclude: ClassSpec? = null): ClassSpec? {
        val dayMap = mapOf(Calendar.SUNDAY to "sun", Calendar.MONDAY to "mon", Calendar.TUESDAY to "tue", Calendar.WEDNESDAY to "wed", Calendar.THURSDAY to "thu", Calendar.FRIDAY to "fri", Calendar.SATURDAY to "sat")
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
        val today = dayMap[cal.get(Calendar.DAY_OF_WEEK)] ?: return null
        val now = "%02d:%02d".format(Locale.ROOT, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))
        return schedule.firstOrNull { it != exclude && today in it.days && now >= it.startTime && now < it.endTime }
    }

    private fun findNextClassToday(): ClassSpec? {
        val dayMap = mapOf(Calendar.SUNDAY to "sun", Calendar.MONDAY to "mon", Calendar.TUESDAY to "tue", Calendar.WEDNESDAY to "wed", Calendar.THURSDAY to "thu", Calendar.FRIDAY to "fri", Calendar.SATURDAY to "sat")
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
        val today = dayMap[cal.get(Calendar.DAY_OF_WEEK)] ?: return null
        val now = "%02d:%02d".format(Locale.ROOT, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))
        return schedule.filter { today in it.days && it.startTime > now }.minByOrNull { it.startTime }
    }

    private fun forceResetAndJoin(spec: ClassSpec) {
        if (isDiscovering || (activeSpec == spec && flowState != FlowState.IDLE)) return
        cancelClassEndTimer(); cancelPendingReload()

        flowState = FlowState.IDLE
        activeSpec = spec
        refreshCount = 0
        casInjectedForUrl = null
        isDiscovering = false

        webView.stopLoading()
        acquireWakeLock()
        updateNotification("Joining: ${spec.name}")

        val homeUrl = if (spec.platform == "NIMA") "https://lms.aut.ac.ir/" else LmsHomePage.HOME
        flowState = FlowState.NAVIGATING_TO_HOME
        webView.loadUrl(homeUrl)
    }

    private fun goToClass() {
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        if (prefs.getString("USERNAME", "").isNullOrEmpty() || isDiscovering) return

        loadSchedule(); registerAlarms()
        if (schedule.isEmpty() || (flowState == FlowState.IN_CLASS && activeSpec != null)) return

        val currentClass = findCurrentlyActiveClass()
        if (currentClass != null) {
            if (flowState != FlowState.IDLE) forceResetAndJoin(currentClass) else startJoinFlow(currentClass)
        } else {
            findNextClassToday()?.let {
                updateNotification("⏳ کلاس بعدی: ${it.name} ساعت ${it.startTime}")
                mainHandler.postDelayed({ updateNotification("Watching your schedule...") }, 8_000L)
            }
        }
    }

    private fun startJoinFlow(spec: ClassSpec) {
        if (isDiscovering || (activeSpec == spec && flowState != FlowState.IDLE)) return
        val cal = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran"))
        val now = "%02d:%02d".format(Locale.ROOT, cal.get(Calendar.HOUR_OF_DAY), cal.get(Calendar.MINUTE))
        if (now >= spec.endTime) return

        activeSpec = spec; refreshCount = 0; casInjectedForUrl = null; isDiscovering = false
        cancelPendingReload(); cancelClassEndTimer(); acquireWakeLock()
        updateNotification("Joining: ${spec.name}")

        flowState = FlowState.NAVIGATING_TO_HOME
        webView.loadUrl(if (spec.platform == "NIMA") "https://lms.aut.ac.ir/" else LmsHomePage.HOME)
    }

    private fun testLogin() {
        activeSpec = null; casInjectedForUrl = null; isDiscovering = false
        lmsPageRequest++
        cancelPendingReload(); cancelClassEndTimer()
        flowState = FlowState.NAVIGATING_TO_HOME
        mainHandler.removeCallbacks(discoveryTimeout)
        webView.loadUrl(LmsHomePage.HOME)
    }

    private fun startDiscoveryFlow() {
        mainHandler.removeCallbacks(discoveryAfterReset)
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        if (prefs.getString("USERNAME", "").isNullOrEmpty()) return

        cancelClassEndTimer()
        isDiscovering = true; activeSpec = null; casInjectedForUrl = null
        lmsPageRequest++
        refreshCount = 0
        cancelPendingReload(); acquireWakeLock()

        updateNotification(getString(R.string.notif_discovering))
        flowState = FlowState.NAVIGATING_TO_HOME
        mainHandler.postDelayed(discoveryTimeout, 90_000L)
        webView.loadUrl(LmsHomePage.HOME)
    }

    fun cancelDiscovery() {
        mainHandler.removeCallbacks(discoveryAfterReset)
        if (!isDiscovering) return
        isDiscovering = false; flowState = FlowState.IDLE; releaseWakeLock()
        lmsPageRequest++
        cancelPendingReload()
        updateNotification("Watching your schedule...")
        mainHandler.removeCallbacks(discoveryTimeout)
        discoveryCompleteListener?.invoke(null)
    }

    private fun pollLmsPage(
        url: String,
        action: String,
        onTimeout: () -> Unit,
        onResult: (String) -> Unit = {}
    ) {
        val request = ++lmsPageRequest
        lmsPageUrl = url
        val state = flowState
        val deadline = SystemClock.uptimeMillis() + 20_000L
        val script = LmsHomePage.script(url, action)

        fun isCurrent() = request == lmsPageRequest && state == flowState && webView.url == url
        fun poll() {
            if (!isCurrent()) return
            webView.evaluateJavascript(script) { result ->
                if (!isCurrent()) return@evaluateJavascript
                when {
                    result != null && result != "null" -> onResult(result)
                    SystemClock.uptimeMillis() >= deadline -> onTimeout()
                    else -> mainHandler.postDelayed({ poll() }, 500L)
                }
            }
        }
        mainHandler.post { poll() }
    }

    private fun readTermCourses(url: String) {
        pollLmsPage(url, LmsHomePage.READ_COURSES, onTimeout = { lmsPageTimedOut("term courses") }) { result ->
            val rows = JSONArray(result)
            val courses = (0 until rows.length()).mapNotNull { index ->
                val row = rows.getJSONObject(index)
                val name = row.getString("name")
                val courseUrl = row.getString("url")
                if (name.isBlank() || !isLmsCoursePage(courseUrl)) return@mapNotNull null
                val sessions = ClassDiscoveryManager.parseScheduleText(row.getString("schedule"))
                Triple(name, courseUrl, sessions)
            }
            if (isDiscovering) {
                val classes = courses.flatMap { (name, courseUrl, sessions) ->
                    sessions.groupBy { (_, start, end) -> start to end }.map { (time, meetings) ->
                        ClassDiscoveryManager.DiscoveredClass(name, courseUrl, meetings.map { it.first }, time.first, time.second)
                    }
                }
                finishDiscovery(classes)
            } else {
                val spec = activeSpec ?: return@pollLmsPage
                val name = ClassDiscoveryManager.normalizePersian(spec.name)
                val candidates = courses.filter { (courseName, courseUrl, _) ->
                    if (spec.url.isNotBlank()) courseUrl == spec.url
                    else ClassDiscoveryManager.normalizePersian(courseName) == name
                }
                val matchingTime = candidates.filter { (_, _, sessions) ->
                    sessions.any { (day, start, end) ->
                        day in spec.days && start == spec.startTime && end == spec.endTime
                    }
                }
                val course = candidates.singleOrNull() ?: matchingTime.singleOrNull()
                if (course == null) {
                    lmsPageTimedOut("a unique course for ${spec.name}")
                    return@pollLmsPage
                }
                pollLmsPage(url, LmsHomePage.openCourse(course.second), onTimeout = {
                    lmsPageTimedOut("the view button for ${spec.name}")
                })
            }
        }
    }

    private fun lmsPageTimedOut(step: String) {
        log("LMS: Could not find $step.")
        if (isDiscovering) finishDiscovery(emptyList())
        else if (activeSpec != null) scheduleReload()
        else flowState = FlowState.IDLE
    }

    private fun finishDiscovery(classes: List<ClassDiscoveryManager.DiscoveredClass>) {
        isDiscovering = false; flowState = FlowState.IDLE; releaseWakeLock()
        cancelPendingReload()
        mainHandler.removeCallbacks(discoveryTimeout)
        if (classes.isNotEmpty()) {
            val previous = ClassDiscoveryManager.loadDiscoveredClasses(this)
            for (cls in classes) {
                val sameSession = previous.filter {
                    it.start == cls.start && it.end == cls.end
                }
                val match = sameSession.firstOrNull { it.url == cls.url }
                    ?: sameSession.singleOrNull {
                        it.url.isBlank() && it.days.toSet() == cls.days.toSet() &&
                            ClassDiscoveryManager.normalizePersian(it.name) == ClassDiscoveryManager.normalizePersian(cls.name)
                    }
                match?.let { cls.platform = it.platform; cls.enabled = it.enabled }
            }
            ClassDiscoveryManager.saveDiscoveredClasses(this, classes)
            ClassDiscoveryManager.generateScheduleJson(this, classes)
            loadSchedule(); registerAlarms()
            updateNotification(getString(R.string.notif_discovery_done, classes.size))
        } else {
            updateNotification("Watching your schedule...")
        }
        discoveryCompleteListener?.invoke(classes.size)
        mainHandler.postDelayed({ updateNotification("Watching your schedule...") }, 5_000L)
        mainHandler.postDelayed({ if (flowState == FlowState.IDLE) findCurrentlyActiveClass()?.let { startJoinFlow(it) } }, 3_000L)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun setupWebView() {
        webView = WebView(this).apply {
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                mediaPlaybackRequiresUserGesture = false
                setSupportZoom(true)
                builtInZoomControls = true
                displayZoomControls = false
                useWideViewPort = true
                loadWithOverviewMode = true
                isVerticalScrollBarEnabled = true
                isHorizontalScrollBarEnabled = true
                setSupportMultipleWindows(false)

                setOnTouchListener { v, _ -> v.parent?.requestDisallowInterceptTouchEvent(true); false }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP)
                    mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                userAgentString = userAgentString.replace("; wv", "").replace("Mobile", "Desktop")
            }
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) cm.setAcceptThirdPartyCookies(this, true)
            webViewClient = LmsWebViewClient()
            webChromeClient = object : WebChromeClient() {
                override fun onPermissionRequest(req: PermissionRequest) { req.grant(req.resources) }
                override fun onConsoleMessage(msg: ConsoleMessage): Boolean {
                    if (msg.message().startsWith("[AUT]")) log("   JS: ${msg.message().removePrefix("[AUT] ")}")
                    return true
                }
            }
        }
        backgroundLayoutParams = WindowManager.LayoutParams(
            1, 1,
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY else @Suppress("DEPRECATION") WindowManager.LayoutParams.TYPE_PHONE,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSPARENT
        ).apply { gravity = Gravity.TOP or Gravity.START }
    }

    private inner class LmsWebViewClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean = false

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
            portalPageListener?.invoke(!isBlankPage(url))
        }

        override fun onPageFinished(view: WebView, url: String) {
            view.evaluateJavascript("window.open = function(url){ window.location.href = url; return null; };", null)
            handlePageLoaded(url, pageFinished = true)
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) {
            super.doUpdateVisitedHistory(view, url, isReload)
            handlePageLoaded(url)
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            log("⚠️ SSL Error ignored."); handler.proceed()
        }

        override fun onReceivedError(view: WebView, req: WebResourceRequest, err: WebResourceError) {
            if (req.isForMainFrame && flowState != FlowState.IDLE) scheduleReload(30_000L)
        }

        override fun onReceivedHttpError(view: WebView, req: WebResourceRequest, errorResponse: WebResourceResponse) {
            if (req.isForMainFrame && errorResponse.statusCode >= 500 && flowState != FlowState.IDLE) scheduleReload(30_000L)
        }
    }

    private fun isCasUrl(url: String) = Uri.parse(url).let {
        it.scheme == "https" && it.host in setOf("accounts.aut.ac.ir", "cas.aut.ac.ir") &&
            (it.path == "/cas" || it.path.orEmpty().startsWith("/cas/"))
    }

    private fun isLmsCoursePage(url: String) = LmsHomePage.path(url).let {
        it?.startsWith("/panel/myLesson/") == true || it == "/course/view.php"
    }
    private fun isNimaDashboard(u: String): Boolean {
        if (!u.startsWith("https://lms.aut.ac.ir")) return false
        if (u.contains("lmshome.aut.ac.ir")) return false
        return u.contains("users-panel") || u.contains("dashboard") || u.contains("announcements-list") || u.contains("panel") || u.trimEnd('/') == "https://lms.aut.ac.ir"
    }
    private fun isBbbPage(u: String) = u.contains("html5client") || u.contains("bigbluebutton")
    private fun isLoginPage(u: String) = u.contains("login/index.php")
    private fun isBlankPage(u: String) = u == "about:blank"

    private fun handlePageLoaded(url: String, pageFinished: Boolean = false) {
        if (flowState == FlowState.IDLE || webView.url != url) return
        if (flowState == FlowState.IN_CLASS) {
            if (isLoginPage(url)) {
                log("⚠️ Session expired during class!")
                flowState = FlowState.WAITING_SSO_BUTTON
                clickSsoButton()
            }
            return
        }

        if (isBlankPage(url)) return

        when {
            LmsHomePage.path(url) == "/" -> {
                if (flowState == FlowState.LMS_LANDING && lmsPageUrl == url) return
                flowState = FlowState.LMS_LANDING
                pollLmsPage(url, LmsHomePage.OPEN_LOGIN, onTimeout = { lmsPageTimedOut("ورود به سامانه") })
            }
            LmsHomePage.path(url)?.trimEnd('/') == "/login" -> {
                if (flowState == FlowState.LMS_LOGIN && lmsPageUrl == url) return
                flowState = FlowState.LMS_LOGIN
                pollLmsPage(url, LmsHomePage.OPEN_SSO, onTimeout = { lmsPageTimedOut("the central SSO button") })
            }
            isLoginPage(url) -> {
                if (flowState == FlowState.WAITING_SSO_BUTTON) return
                flowState = FlowState.WAITING_SSO_BUTTON
                clickSsoButton()
            }
            isCasUrl(url) -> {
                if (!pageFinished || (flowState == FlowState.ON_CAS_PAGE && casInjectedForUrl == url)) return
                flowState = FlowState.ON_CAS_PAGE
                casInjectedForUrl = url
                injectCasCredentials(url)
            }
            LmsHomePage.path(url)?.trimEnd('/') in listOf("/panel/dashboard", "/panel/home") -> {
                if (flowState == FlowState.LMS_DASHBOARD && lmsPageUrl == url) return
                flowState = FlowState.LMS_DASHBOARD
                cancelPendingReload()
                when {
                    isDiscovering || activeSpec?.platform == "LMS" -> readTermCourses(url)
                    activeSpec?.platform == "NIMA" -> {
                        lmsPageUrl = url
                        webView.loadUrl("https://lms.aut.ac.ir/")
                    }
                    else -> pollLmsPage(url, LmsHomePage.READ_COURSES, onTimeout = {})
                }
            }
            isNimaDashboard(url) -> {
                if (flowState == FlowState.NIMA_DASHBOARD) return
                flowState = FlowState.NIMA_DASHBOARD
                if (activeSpec?.platform == "NIMA") scanNimaOngoingMeetings()
                else if (isDiscovering || activeSpec?.platform == "LMS") webView.loadUrl(LmsHomePage.HOME)
            }
            isLmsCoursePage(url) -> {
                if (flowState == FlowState.LMS_COURSE_PAGE || activeSpec == null) return
                flowState = FlowState.LMS_COURSE_PAGE
                scanLmsJoinButton()
            }
            isBbbPage(url) -> {
                if (flowState == FlowState.LMS_BBB_JOINING || flowState == FlowState.IN_CLASS) return
                flowState = FlowState.LMS_BBB_JOINING
                cancelPendingReload()
                joinBbbListenOnly()
            }
        }
    }

    private fun clickSsoButton() {
        val js = """
        (function(){
            var iv = setInterval(function(){
                var ssoBtn = document.querySelector('.login-identityprovider-btn');
                if (!ssoBtn) ssoBtn = document.querySelector('a[href*="CASattras"]');
                if (ssoBtn) { clearInterval(iv); ssoBtn.click(); }
            }, 500);
        })();
        """
        webView.evaluateJavascript(js, null)
    }

    private fun injectCasCredentials(url: String) {
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        val user = prefs.getString("USERNAME", "").orEmpty()
        val pass = prefs.getString("PASSWORD", "").orEmpty()
        if (user.isEmpty() || pass.isEmpty()) return

        val js = """
        (function(){
            if (location.href !== ${JSONObject.quote(url)}) return;
            var iv = setInterval(function(){
                var uf = document.getElementById('username');
                var pf = document.getElementById('password');
                if (uf && pf) {
                    clearInterval(iv);
                    uf.value = ${JSONObject.quote(user)}; pf.value = ${JSONObject.quote(pass)};
                    setTimeout(function(){
                        var sb = document.querySelector('input[name="submit"], button[type="submit"], input[type="submit"]');
                        if (sb) sb.click();
                        else { var form = uf.closest('form'); if (form) form.submit(); }
                    }, 500);
                }
            }, 500);
        })();
        """
        webView.evaluateJavascript(js, null)
    }

    private fun scanLmsJoinButton() {
        val spec = activeSpec ?: return
        val st = spec.startTime
        val stAlt = if (st.startsWith("0")) st.substring(1) else st

        val js = """
        (function(){
            var st='$st', stAlt='$stAlt', MAX=30, n=0;
            window._autNeedReload = false;

            var iv = setInterval(function(){
                n++;
                var rows = document.querySelectorAll('tr');
                for (var r = 0; r < rows.length; r++) {
                    var row = rows[r];
                    var text = (row.textContent || '').replace(/\s+/g,' ');
                    if (text.indexOf(st) === -1 && text.indexOf(stAlt) === -1) continue;
                    if (text.indexOf('\u0647\u0646\u0648\u0632 \u0628\u0631\u06AF\u0632\u0627\u0631 \u0646\u0634\u062F\u0647') !== -1) {
                        clearInterval(iv); window._autNeedReload = true; return;
                    }

                    var form = row.querySelector('form[action*="join"]');
                    if (form) { clearInterval(iv); form.submit(); return; }

                    var nextRow = row.nextElementSibling;
                    if (nextRow && nextRow.classList.contains('child')) {
                        form = nextRow.querySelector('form[action*="join"]');
                        if (form) { clearInterval(iv); form.submit(); return; }
                    }

                    var btns = row.querySelectorAll('button');
                    for (var i = 0; i < btns.length; i++) {
                        if ((btns[i].textContent || '').indexOf('\u0648\u0631\u0648\u062F') !== -1 && !btns[i].disabled) {
                            clearInterval(iv); 
                            btns[i].click(); 
                            btns[i].dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
                            return;
                        }
                    }

                    var expandBtn = row.querySelector('td.sorting_1, td[tabindex="0"], .dtr-control');
                    if (expandBtn && n % 3 === 0) expandBtn.click();
                }

                if (n >= MAX) { clearInterval(iv); window._autNeedReload = true; }
            }, 1000);
        })();
        """

        webView.evaluateJavascript(js, null)
        mainHandler.postDelayed({
            webView.evaluateJavascript("String(window._autNeedReload)") { r ->
                if (r?.contains("true") == true) {
                    webView.evaluateJavascript("window._autNeedReload=false;", null)
                    scheduleReload()
                }
            }
        }, 32_000L)
    }

    private fun scanNimaOngoingMeetings() {
        val spec = activeSpec ?: return
        val st = spec.startTime
        val stAlt = if (st.startsWith("0")) st.substring(1) else st
        val nameFrag = spec.name.take(8).replace("'", "\\'")

        val js = """
        (function(){
            var st = '$st', stAlt = '$stAlt', nameFrag = '$nameFrag';
            if (window._autNimaInterval) clearInterval(window._autNimaInterval);
            
            var MAX = 60, n = 0;
            window._autNimaResult = 'waiting';

            window._autNimaInterval = setInterval(function(){
                n++;
                var targetBtn = null;
                
                // Locate the correct row
                var rows = document.querySelectorAll('tr');
                for (var i = 0; i < rows.length; i++) {
                    var text = (rows[i].textContent || '').replace(/\s+/g, ' ');
                    if (text.indexOf(st) !== -1 || text.indexOf(stAlt) !== -1 || text.indexOf(nameFrag) !== -1) {
                        var btn = rows[i].querySelector('button[name="join"]:not([disabled]):not(.p-disabled)');
                        if (btn) { targetBtn = btn; break; }
                    }
                }
                
                // Fallbacks
                if (!targetBtn) {
                    var allJoinBtns = document.querySelectorAll('button[name="join"]:not([disabled]):not(.p-disabled)');
                    if (allJoinBtns.length > 0) targetBtn = allJoinBtns[0];
                }
                if (!targetBtn) {
                    var btns = document.querySelectorAll('button:not([disabled]):not(.p-disabled)');
                    for (var i = 0; i < btns.length; i++) {
                        if ((btns[i].textContent || '').indexOf('\u0648\u0631\u0648\u062F') !== -1) {
                            targetBtn = btns[i]; break;
                        }
                    }
                }

                if (targetBtn) {
                    clearInterval(window._autNimaInterval);
                    console.log('[AUT] NIMA join button found properly enabled');
                    
                    targetBtn.scrollIntoView({ behavior: 'instant', block: 'center' });
                    
                    setTimeout(function(){
                        targetBtn.focus();
                        var evObj = { bubbles: true, cancelable: true, view: window };
                        
                        targetBtn.dispatchEvent(new MouseEvent('mousedown', evObj));
                        targetBtn.dispatchEvent(new MouseEvent('mouseup', evObj));
                        targetBtn.click();
                        targetBtn.dispatchEvent(new MouseEvent('click', evObj));
                        
                        var spans = targetBtn.querySelectorAll('span');
                        for(var k=0; k<spans.length; k++){
                            spans[k].click();
                            spans[k].dispatchEvent(new MouseEvent('click', evObj));
                        }
                        window._autNimaResult = 'clicked';
                    }, 500);
                    return;
                }

                var pageText = document.body.innerText || '';
                if (pageText.indexOf('\u0647\u0646\u0648\u0632 \u0634\u0631\u0648\u0639 \u0646\u0634\u062F\u0647') !== -1 ||
                    pageText.indexOf('\u0647\u0646\u0648\u0632 \u0628\u0631\u06AF\u0632\u0627\u0631 \u0646\u0634\u062F\u0647') !== -1) {
                    clearInterval(window._autNimaInterval);
                    window._autNimaResult = 'notstarted';
                    return;
                }

                if (n >= MAX) {
                    clearInterval(window._autNimaInterval);
                    window._autNimaResult = 'notfound';
                }
            }, 1000);
        })();
        """

        webView.evaluateJavascript(js, null)

        mainHandler.postDelayed({
            webView.evaluateJavascript("window._autNimaResult || 'waiting'") { raw ->
                val result = raw?.trim('"') ?: "waiting"
                webView.evaluateJavascript("window._autNimaResult = 'waiting';", null)

                when (result) {
                    "clicked" -> log("✅ NIMA: join button clicked successfully.")
                    else -> scheduleNimaRetry()
                }
            }
        }, 65_000L)
    }

    private fun scheduleNimaRetry() {
        if (refreshCount >= maxRefreshes) return
        refreshCount++
        cancelPendingReload()

        val r = Runnable {
            pendingReloadRunnable = null
            if (activeSpec == null || flowState == FlowState.IN_CLASS) return@Runnable
            flowState = FlowState.NAVIGATING_TO_HOME
            webView.loadUrl("https://lms.aut.ac.ir/users-panel/announcements-list")
        }
        pendingReloadRunnable = r
        mainHandler.postDelayed(r, 60_000L)
    }

    private fun joinBbbListenOnly() {
        val js = """
            (function(){
                window._autBbbWaitingForModal = false;
                setInterval(function(){
                    var noAudioIcon = document.querySelector('.icon-bbb-no_audio');
                    if (noAudioIcon) {
                        var listenBtn = document.querySelector('button[aria-label="تنها شنونده"]') || document.querySelector('button[aria-label="Listen only"]');
                        if (listenBtn && !listenBtn.disabled) {
                            listenBtn.click();
                            window._autBbbWaitingForModal = false; 
                            return;
                        }
                        var joinAudioBtn = noAudioIcon.closest('button') || noAudioIcon.closest('span');
                        if (joinAudioBtn && !joinAudioBtn.disabled && !window._autBbbWaitingForModal) {
                            joinAudioBtn.click();
                            window._autBbbWaitingForModal = true;
                            setTimeout(function() { window._autBbbWaitingForModal = false; }, 5000);
                        }
                    } else { window._autBbbWaitingForModal = false; }
                }, 2500);
            })();
        """
        webView.evaluateJavascript(js) {
            flowState = FlowState.IN_CLASS
            activeSpec?.let { spec ->
                updateNotification("📚 In class: ${spec.name} (until ${spec.endTime})")
                scheduleClassEndTimer(spec)
                log("✅ IN_CLASS: '${spec.name}' until ${spec.endTime}")
            }
        }
    }

    private fun scheduleReload(delayMs: Long = 60_000L) {
        if (refreshCount >= maxRefreshes) return
        refreshCount++
        cancelPendingReload()
        val r = Runnable {
            pendingReloadRunnable = null
            flowState = FlowState.NAVIGATING_TO_HOME
            webView.reload()
        }
        pendingReloadRunnable = r
        mainHandler.postDelayed(r, delayMs)
    }

    private fun cancelPendingReload() {
        pendingReloadRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingReloadRunnable = null
    }

    fun attachToActivity(container: ViewGroup) {
        if (isWebViewInBackground) {
            try { windowManager.removeViewImmediate(webView) } catch (_: Exception) {}
            isWebViewInBackground = false
        } else detachWebViewSafely()

        webView.layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        try { container.addView(webView) } catch (_: Exception) {}
    }

    fun attachToBackground() {
        if (isWebViewInBackground) return
        webView.visibility = View.VISIBLE
        detachWebViewSafely()
        try {
            webView.layoutParams = FrameLayout.LayoutParams(1, 1)
            windowManager.addView(webView, backgroundLayoutParams)
            isWebViewInBackground = true
        } catch (_: Exception) {}
    }

    private fun detachWebViewSafely() {
        val parent = webView.parent ?: return
        if (parent is ViewGroup) try { parent.removeView(webView) } catch (_: Exception) {}
        else try { windowManager.removeViewImmediate(webView); isWebViewInBackground = false } catch (_: Exception) {}
    }

    @SuppressLint("WakelockTimeout")
    private fun acquireWakeLock() {
        if (wakeLock == null) wakeLock = (getSystemService(POWER_SERVICE) as PowerManager).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LmsAutoJoiner::Active")
        if (wakeLock?.isHeld == false) wakeLock?.acquire(4 * 60 * 60 * 1000L)
    }

    private fun releaseWakeLock() { if (wakeLock?.isHeld == true) wakeLock?.release() }

    private fun startForegroundNotification() {
        val cid = "AutoJoinChannel"
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(cid, "LMS Auto Joiner", NotificationManager.IMPORTANCE_LOW))
        startForeground(1, buildNotification("Watching your schedule..."))
    }

    private fun updateNotification(text: String) = getSystemService(NotificationManager::class.java).notify(1, buildNotification(text))

    private fun buildNotification(text: String): Notification {
        val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, "AutoJoinChannel").setContentTitle("LMS Auto Joiner").setContentText(text).setSmallIcon(android.R.drawable.ic_menu_agenda).setOngoing(true).setContentIntent(pi).build()
    }

    private fun parseSpecFromJson(json: String): ClassSpec {
        val o = JSONObject(json)
        val days = (0 until o.getJSONArray("days").length()).map { o.getJSONArray("days").getString(it) }
        return ClassSpec(o.getString("name"), o.getString("startTime"), o.getString("endTime"), days, o.optString("platform", "LMS").uppercase(), o.optString("url"))
    }

    fun resetWebSession() {
        mainHandler.removeCallbacks(discoveryAfterReset)
        try {
            webView.stopLoading(); CookieManager.getInstance().removeAllCookies(null); CookieManager.getInstance().flush()
            webView.clearCache(true); webView.clearHistory(); webView.clearFormData(); WebStorage.getInstance().deleteAllData()
            flowState = FlowState.IDLE; activeSpec = null; refreshCount = 0; casInjectedForUrl = null; isDiscovering = false
            lmsPageRequest++
            mainHandler.removeCallbacks(discoveryTimeout)
            cancelPendingReload(); cancelClassEndTimer(); webView.loadUrl("about:blank")
        } catch (_: Exception) { }
    }
}

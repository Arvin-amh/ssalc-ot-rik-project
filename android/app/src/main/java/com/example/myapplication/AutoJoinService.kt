package com.example.myapplication

import android.Manifest
import android.annotation.SuppressLint
import android.app.*
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.media.AudioManager
import android.net.Uri
import android.net.http.SslError
import android.os.*
import android.telecom.TelecomManager
import android.telephony.TelephonyManager
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.webkit.*
import android.widget.FrameLayout
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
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

internal const val AUTO_JOIN_WITH_MICROPHONE = "auto_join_with_microphone"
internal const val CLASS_AUDIO_VOLUME = "class_audio_volume"

internal fun Context.autoJoinUsesMicrophone(): Boolean =
    getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE).getBoolean(AUTO_JOIN_WITH_MICROPHONE, true)

internal fun Context.classAudioVolume(): Int =
    getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE).getInt(CLASS_AUDIO_VOLUME, 100).coerceIn(0, 100)

private val scheduleDays = listOf("sun", "mon", "tue", "wed", "thu", "fri", "sat")

private fun Calendar.scheduleDay(): String = scheduleDays[get(Calendar.DAY_OF_WEEK) - Calendar.SUNDAY]

private fun Calendar.scheduleTime(): String =
    "%02d:%02d".format(Locale.ROOT, get(Calendar.HOUR_OF_DAY), get(Calendar.MINUTE))

internal fun List<ClassSpec>.activeClassAt(now: Calendar): ClassSpec? {
    val day = now.scheduleDay()
    val time = now.scheduleTime()
    return filter { day in it.days && time >= it.startTime && time < it.endTime }
        .maxByOrNull { it.startTime }
}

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
        IN_CLASS,
        NIMA_DASHBOARD,
    }

    private var flowState = FlowState.IDLE
    private var activeSpec: ClassSpec? = null
    private var useMeetingMicrophone = true
    private var refreshCount = 0
    private val maxRefreshes = 30
    private val joinRetryDelay = 30_000L

    private val mainHandler = Handler(Looper.getMainLooper())
    private val discoveryAfterReset = Runnable { startDiscoveryFlow() }
    private var pendingReloadRunnable: Runnable? = null
    private var pendingClassEndRunnable: Runnable? = null
    private var casInjectedForUrl: String? = null
    private var lmsPageRequest = 0
    private var lmsPageUrl: String? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var notificationText = "Watching your schedule..."
    private var phoneCallActive = false
    private var connectingBbbAudio = false
    private var resumePendingAudio = false
    private val classAudioCheck = Runnable { refreshClassAudio() }
    private val phoneStateReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == TelephonyManager.ACTION_PHONE_STATE_CHANGED) refreshClassAudio()
        }
    }

    // ── Schedule ─────────────────────────────────────────────────────────────
    private val schedule = mutableListOf<ClassSpec>()
    private val tehranTime = TimeZone.getTimeZone("Asia/Tehran")
    private val scheduleCheck = object : Runnable {
        override fun run() {
            checkSchedule()
            scheduleNextCheck()
        }
    }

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
        ContextCompat.registerReceiver(
            this, phoneStateReceiver, IntentFilter(TelephonyManager.ACTION_PHONE_STATE_CHANGED),
            ContextCompat.RECEIVER_EXPORTED
        )
        attachToBackground()
        loadSchedule()
        scheduleNextCheck()
        mainHandler.postDelayed({ checkSchedule() }, 2_000L)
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
                loadSchedule(); scheduleNextCheck()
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
        unregisterReceiver(phoneStateReceiver)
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

    private fun scheduleNextCheck() {
        mainHandler.removeCallbacks(scheduleCheck)
        if (schedule.isNotEmpty()) {
            mainHandler.postDelayed(scheduleCheck, 60_000L - System.currentTimeMillis() % 60_000L)
        }
    }

    private fun checkSchedule() {
        findCurrentlyActiveClass()?.let { startJoinFlow(it) }
    }

    private fun scheduleClassEndTimer(spec: ClassSpec, now: Calendar) {
        val (hour, minute) = spec.endTime.split(":").map(String::toInt)
        val end = (now.clone() as Calendar).apply {
            set(Calendar.HOUR_OF_DAY, hour)
            set(Calendar.MINUTE, minute)
            set(Calendar.SECOND, 0)
            set(Calendar.MILLISECOND, 0)
        }
        val callback = Runnable {
            pendingClassEndRunnable = null
            onClassEnded(spec)
        }
        pendingClassEndRunnable = callback
        mainHandler.postDelayed(callback, end.timeInMillis - now.timeInMillis)
    }

    private fun cancelClassEndTimer() {
        pendingClassEndRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingClassEndRunnable = null
    }

    private fun onClassEnded(endedSpec: ClassSpec) {
        if (activeSpec != endedSpec) return

        val nextClass = findCurrentlyActiveClass()
        if (nextClass != null && nextClass != endedSpec) {
            startJoinFlow(nextClass)
            return
        }

        cancelPendingReload()
        lmsPageRequest++
        flowState = FlowState.IDLE
        activeSpec = null
        releaseWakeLock()
        updateNotification("Watching your schedule...")
        webView.stopLoading()
        webView.loadUrl("about:blank")
    }

    private fun findCurrentlyActiveClass(): ClassSpec? =
        schedule.activeClassAt(Calendar.getInstance(tehranTime))

    private fun findNextClassToday(): ClassSpec? {
        val now = Calendar.getInstance(tehranTime)
        val time = now.scheduleTime()
        val day = now.scheduleDay()
        return schedule.filter { day in it.days && it.startTime > time }
            .minByOrNull { it.startTime }
    }

    private fun goToClass() {
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        if (prefs.getString("USERNAME", "").isNullOrEmpty() || isDiscovering) return

        loadSchedule()
        scheduleNextCheck()
        val currentClass = findCurrentlyActiveClass()
        if (currentClass != null) {
            startJoinFlow(currentClass, manual = true)
        } else {
            findNextClassToday()?.let {
                updateNotification("⏳ کلاس بعدی: ${it.name} ساعت ${it.startTime}")
                mainHandler.postDelayed({
                    if (activeSpec == null && !isDiscovering) updateNotification("Watching your schedule...")
                }, 8_000L)
            }
        }
    }

    private fun startJoinFlow(spec: ClassSpec, manual: Boolean = false) {
        if (isDiscovering || (!manual && activeSpec == spec)) return
        val now = Calendar.getInstance(tehranTime)
        if (now.scheduleTime() >= spec.endTime) return

        cancelPendingReload()
        cancelClassEndTimer()
        lmsPageRequest++
        lmsPageUrl = null
        casInjectedForUrl = null
        refreshCount = 0
        activeSpec = spec
        useMeetingMicrophone = manual || autoJoinUsesMicrophone()
        flowState = FlowState.NAVIGATING_TO_HOME
        webView.stopLoading()
        acquireWakeLock()
        scheduleClassEndTimer(spec, now)
        updateNotification("Joining: ${spec.name}")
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

    private fun pollPage(
        url: String,
        action: String,
        onTimeout: () -> Unit,
        timeoutMs: Long = 20_000L,
        matchesPage: (String) -> Boolean = { it == url },
        onResult: (String) -> Unit = {}
    ) {
        val request = ++lmsPageRequest
        lmsPageUrl = url
        val state = flowState
        val deadline = SystemClock.uptimeMillis() + timeoutMs

        fun currentUrl(): String? {
            if (request != lmsPageRequest || state != flowState) return null
            return webView.url?.takeIf(matchesPage)
        }
        fun poll() {
            val page = currentUrl() ?: return
            webView.evaluateJavascript(LmsHomePage.script(page, action)) { result ->
                if (currentUrl() == null) return@evaluateJavascript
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
        pollPage(url, LmsHomePage.READ_COURSES, onTimeout = { lmsPageTimedOut("term courses") }) { result ->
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
                val spec = activeSpec ?: return@pollPage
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
                    return@pollPage
                }
                pollPage(url, LmsHomePage.openCourse(course.second), onTimeout = {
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
            loadSchedule(); scheduleNextCheck()
            updateNotification(getString(R.string.notif_discovery_done, classes.size))
        } else {
            updateNotification("Watching your schedule...")
        }
        discoveryCompleteListener?.invoke(classes.size)
        mainHandler.postDelayed({
            if (activeSpec == null && !isDiscovering) updateNotification("Watching your schedule...")
        }, 5_000L)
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
                override fun onPermissionRequest(req: PermissionRequest) {
                    val allowed = req.resources.filter {
                        it != PermissionRequest.RESOURCE_AUDIO_CAPTURE ||
                            (useMeetingMicrophone && canUseMeetingMicrophone() && !isPhoneCallActive())
                    }
                    if (allowed.isEmpty()) req.deny() else req.grant(allowed.toTypedArray())
                }
                override fun onConsoleMessage(msg: ConsoleMessage): Boolean {
                    if (msg.message().startsWith("[AUT]")) log("   JS: ${msg.message().removePrefix("[AUT] ")}")
                    return true
                }
            }
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, BbbAudioPage.installOutputControl, setOf("*"))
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
            if (BbbAudioPage.isClientPage(url) && url == view.url) refreshClassAudio()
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
                pollPage(url, LmsHomePage.OPEN_LOGIN, onTimeout = { lmsPageTimedOut("ورود به سامانه") })
            }
            LmsHomePage.path(url)?.trimEnd('/') == "/login" -> {
                if (flowState == FlowState.LMS_LOGIN && lmsPageUrl == url) return
                flowState = FlowState.LMS_LOGIN
                pollPage(url, LmsHomePage.OPEN_SSO, onTimeout = { lmsPageTimedOut("the central SSO button") })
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
                    else -> pollPage(url, LmsHomePage.READ_COURSES, onTimeout = {})
                }
            }
            isNimaDashboard(url) -> {
                if (flowState == FlowState.NIMA_DASHBOARD && lmsPageUrl == url) return
                flowState = FlowState.NIMA_DASHBOARD
                lmsPageUrl = url
                if (activeSpec?.platform == "NIMA") {
                    watchForJoinButton(url, "https://lms.aut.ac.ir/users-panel/announcements-list")
                } else if (isDiscovering || activeSpec?.platform == "LMS") {
                    webView.loadUrl(LmsHomePage.HOME)
                }
            }
            isLmsCoursePage(url) -> {
                if ((flowState == FlowState.LMS_COURSE_PAGE && lmsPageUrl == url) || activeSpec == null) return
                flowState = FlowState.LMS_COURSE_PAGE
                watchForJoinButton(url)
            }
            BbbAudioPage.isClientPage(url) -> {
                flowState = FlowState.IN_CLASS
                cancelPendingReload()
                joinBbbAudio(url)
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

    private fun watchForJoinButton(url: String, retryUrl: String = url) {
        val spec = activeSpec ?: return
        scheduleJoinRetry(retryUrl)
        pollPage(url, LmsHomePage.joinSession(spec), onTimeout = {}, timeoutMs = joinRetryDelay) {
            scheduleJoinRetry(retryUrl)
        }
    }

    private fun scheduleJoinRetry(url: String) {
        cancelPendingReload()
        val retry = Runnable {
            pendingReloadRunnable = null
            lmsPageRequest++
            flowState = FlowState.NAVIGATING_TO_HOME
            webView.loadUrl(url)
        }
        pendingReloadRunnable = retry
        mainHandler.postDelayed(retry, joinRetryDelay)
    }

    private fun joinBbbAudio(url: String) {
        activeSpec?.let { spec ->
            updateNotification(getString(R.string.notif_in_class, spec.name, spec.endTime))
            log("✅ IN_CLASS: '${spec.name}' until ${spec.endTime}")
        }
        phoneCallActive = false
        connectingBbbAudio = true
        resumePendingAudio = false
        refreshClassAudio()
        if (!phoneCallActive) connectBbbAudio(url)
    }

    fun refreshClassAudio() {
        mainHandler.removeCallbacks(classAudioCheck)
        val url = webView.url?.takeIf(BbbAudioPage::isClientPage) ?: return
        val duringCall = isPhoneCallActive()
        val callEnded = phoneCallActive && !duringCall
        if (duringCall && !phoneCallActive) {
            resumePendingAudio = connectingBbbAudio
            connectingBbbAudio = false
            lmsPageRequest++
        }
        phoneCallActive = duringCall

        val resume = callEnded && resumePendingAudio
        if (callEnded) resumePendingAudio = false
        val request = lmsPageRequest
        val volume = classAudioVolume()
        if (WebViewFeature.isFeatureSupported(WebViewFeature.MUTE_AUDIO)) {
            val mute = volume == 0 || duringCall
            if (WebViewCompat.isAudioMuted(webView) != mute) WebViewCompat.setAudioMuted(webView, mute)
        }
        val output = BbbAudioPage.applyOutput(volume, duringCall, resetConnection = callEnded)
        webView.evaluateJavascript(LmsHomePage.script(url, output, matchBbbOrigin = true)) { result ->
            if (callEnded && request == lmsPageRequest && flowState == FlowState.IN_CLASS &&
                !phoneCallActive && !isPhoneCallActive() && (resume || result == "true")
            ) {
                webView.url?.takeIf(BbbAudioPage::isClientPage)?.let { connectBbbAudio(it) }
            }
        }
        mainHandler.postDelayed(classAudioCheck, 1_000L)
    }

    private fun isPhoneCallActive(): Boolean {
        val mode = getSystemService(AudioManager::class.java)?.mode
        if (mode == AudioManager.MODE_IN_CALL || mode == AudioManager.MODE_RINGTONE) return true
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_PHONE_STATE) !=
            PackageManager.PERMISSION_GRANTED
        ) return false
        return try {
            getSystemService(TelecomManager::class.java)?.isInCall == true
        } catch (_: SecurityException) {
            false
        }
    }

    private fun connectBbbAudio(url: String) {
        connectingBbbAudio = true
        val origin = Uri.parse(url)
        pollPage(
            url,
            BbbAudioPage.connectAudio(useMeetingMicrophone && canUseMeetingMicrophone()),
            onTimeout = {
                connectingBbbAudio = false
                log("BBB: Audio connection could not be confirmed.")
            },
            timeoutMs = 180_000L,
            matchesPage = { candidate ->
                val page = Uri.parse(candidate)
                page.scheme == origin.scheme && page.authority == origin.authority &&
                    BbbAudioPage.isClientPage(candidate) && !isPhoneCallActive()
            }
        ) {
            connectingBbbAudio = false
            log("✅ BBB: Audio connected.")
        }
    }

    private fun scheduleReload(delayMs: Long = 60_000L) {
        if (pendingReloadRunnable != null || refreshCount >= maxRefreshes) return
        refreshCount++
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
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(1, buildNotification(notificationText), ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(1, buildNotification(notificationText))
        }
    }

    private fun hasMicrophonePermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun canUseMeetingMicrophone(): Boolean = hasMicrophonePermission() &&
        (Build.VERSION.SDK_INT < Build.VERSION_CODES.R ||
            foregroundServiceType and ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE != 0)

    fun enableMeetingMicrophone() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R || !hasMicrophonePermission() ||
            canUseMeetingMicrophone()) return
        try {
            startForeground(
                1,
                buildNotification(notificationText),
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
        } catch (_: SecurityException) {
            // Android can restrict microphone access if the activity has gone to the background.
        }
    }

    private fun updateNotification(text: String) {
        notificationText = text
        getSystemService(NotificationManager::class.java).notify(1, buildNotification(text))
    }

    private fun buildNotification(text: String): Notification {
        val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, "AutoJoinChannel").setContentTitle("LMS Auto Joiner")
            .setContentText(text).setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setSmallIcon(android.R.drawable.ic_menu_agenda).setOngoing(true).setContentIntent(pi).build()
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

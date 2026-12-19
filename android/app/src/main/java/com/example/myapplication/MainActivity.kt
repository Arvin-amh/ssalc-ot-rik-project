// MainActivity.kt
package com.example.myapplication

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.provider.Settings
import android.view.View
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.children
import androidx.core.view.isVisible
import androidx.core.view.updateLayoutParams
import com.google.android.material.button.MaterialButton
import com.google.android.material.slider.Slider
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout

class MainActivity : AppCompatActivity() {

    private var autoJoinService: AutoJoinService? = null
    private var isBound = false
    private var hasServiceBinding = false
    private var dashboardTour: DashboardTour? = null
    private var restoredTourStep: Int? = null
    private var waitingForOverlayPermission = false

    private lateinit var webViewContainer: FrameLayout
    private lateinit var portalCard: View
    private lateinit var portalStatus: TextView
    private lateinit var tvLogs: TextView
    private lateinit var logScrollView: ScrollView

    private lateinit var tvCredentialStatus: TextView
    private lateinit var btnShowCredentials: MaterialButton
    private lateinit var credentialInputSection: LinearLayout
    private lateinit var etUsername: TextInputEditText
    private lateinit var etPassword: TextInputEditText
    private lateinit var usernameField: TextInputLayout
    private lateinit var passwordField: TextInputLayout
    private lateinit var btnSave: MaterialButton
    private lateinit var btnCancel: MaterialButton
    private lateinit var btnDiscoverClasses: MaterialButton
    private lateinit var btnManageClasses: MaterialButton
    private lateinit var btnGoToClass: MaterialButton

    private lateinit var discoveryProgressSection: View
    private lateinit var discoveryResult: TextView
    private lateinit var btnCancelDiscovery: MaterialButton

    private var requestingLaunchPermissions = false
    private val microphonePermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            autoJoinService?.enableMeetingMicrophone()
        } else {
            Toast.makeText(this, R.string.auto_join_microphone_permission, Toast.LENGTH_LONG).show()
        }
    }

    private val launchPermissions = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        requestingLaunchPermissions = false
        autoJoinService?.enableMeetingMicrophone()
        showFirstRunTour()
    }

    private val overlayPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { _ ->
        waitingForOverlayPermission = false
        if (Settings.canDrawOverlays(this)) {
            startAutoJoinService()
        } else {
            Toast.makeText(this, R.string.permission_required, Toast.LENGTH_LONG).show()
        }
        requestLaunchPermissions()
    }

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(className: ComponentName, service: IBinder) {
            val binder = service as AutoJoinService.LocalBinder
            autoJoinService = binder.getService()
            isBound = true
            autoJoinService?.enableMeetingMicrophone()

            autoJoinService?.attachToActivity(webViewContainer)
            showPortalPage(autoJoinService?.hasPortalPage() == true)
            autoJoinService?.portalPageListener = ::showPortalPage
            tvLogs.text = autoJoinService?.getFullLogs()

            // Log listener
            autoJoinService?.logUpdateListener = { newLogs ->
                runOnUiThread {
                    tvLogs.text = newLogs
                    logScrollView.post { logScrollView.scrollTo(0, tvLogs.height) }
                }
            }

            autoJoinService?.discoveryCompleteListener = { count ->
                discoveryProgressSection.visibility = View.GONE
                btnDiscoverClasses.isEnabled = true
                val message = when (count) {
                    null -> getString(R.string.discovery_cancelled)
                    0 -> getString(R.string.discovery_error)
                    else -> getString(R.string.discovery_complete, count)
                }
                discoveryResult.text = message
                discoveryResult.visibility = View.VISIBLE
            }

            // If discovery is already running when we connect, show progress
            showDiscoveryProgress(autoJoinService?.isDiscovering == true)
        }

        override fun onServiceDisconnected(arg0: ComponentName) {
            isBound = false
            autoJoinService = null
            showPortalPage(false)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        restoredTourStep = savedInstanceState?.takeIf { it.containsKey("dashboardTourStep") }
            ?.getInt("dashboardTourStep")

        val mainLayout = findViewById<View>(R.id.main)
        ViewCompat.setOnApplyWindowInsetsListener(mainLayout) { v, insets ->
            val sys = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.setPadding(sys.left, sys.top, sys.right, sys.bottom)
            insets
        }

        webViewContainer = findViewById(R.id.webViewContainer)
        portalCard = findViewById(R.id.portalCard)
        portalStatus = findViewById(R.id.portalStatus)
        tvLogs = findViewById(R.id.tvLogs)
        logScrollView = findViewById(R.id.logScrollView)
        tvCredentialStatus = findViewById(R.id.tvCredentialStatus)
        btnShowCredentials = findViewById(R.id.btnShowCredentials)
        credentialInputSection = findViewById(R.id.credentialInputSection)
        etUsername = findViewById(R.id.etUsername)
        etPassword = findViewById(R.id.etPassword)
        usernameField = findViewById(R.id.usernameField)
        passwordField = findViewById(R.id.passwordField)
        btnSave = findViewById(R.id.btnSave)
        btnCancel = findViewById(R.id.btnCancel)
        btnDiscoverClasses = findViewById(R.id.btnDiscoverClasses)
        btnManageClasses = findViewById(R.id.btnManageClasses)
        btnGoToClass = findViewById(R.id.btnGoToClass)
        configureAutoJoinAudio()
        discoveryProgressSection = findViewById(R.id.discoveryProgressSection)
        discoveryResult = findViewById(R.id.tvDiscoveryResult)
        btnCancelDiscovery = findViewById(R.id.btnCancelDiscovery)

        updateCredentialStatusDisplay()

        findViewById<View>(R.id.btnExit).setOnClickListener {
            stopService(Intent(this, AutoJoinService::class.java))
            finishAndRemoveTask()
        }
        findViewById<View>(R.id.btnShowTour).setOnClickListener { showTour(0) }

        btnShowCredentials.setOnClickListener { authenticateAndShowCredentials() }

        btnSave.setOnClickListener {
            val user = etUsername.text.toString().trim()
            val pass = etPassword.text.toString().trim()
            usernameField.error = getString(R.string.username_required).takeIf { user.isEmpty() }
            passwordField.error = getString(R.string.password_required).takeIf { pass.isEmpty() }
            if (user.isEmpty() || pass.isEmpty()) {
                (if (user.isEmpty()) etUsername else etPassword).requestFocus()
                return@setOnClickListener
            }

            val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)

            val oldUser = prefs.getString("USERNAME", "") ?: ""
            val oldPass = prefs.getString("PASSWORD", "") ?: ""

            prefs.edit()
                .putString("USERNAME", user)
                .putString("PASSWORD", pass)
                .apply()

            if (oldUser != user || oldPass != pass) {
                startService(Intent(this, AutoJoinService::class.java).apply {
                    putExtra("RESET_SESSION", true)
                    putExtra("DISCOVER_CLASSES", true)
                })
                showDiscoveryProgress(true)
            }

            hideCredentialInputs()
            updateCredentialStatusDisplay()
        }

        btnCancel.setOnClickListener { hideCredentialInputs() }

        // ── Class Discovery ──────────────────────────────────────────────────
        btnDiscoverClasses.setOnClickListener {
            val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
            if (prefs.getString("USERNAME", "").isNullOrEmpty() ||
                prefs.getString("PASSWORD", "").isNullOrEmpty()
            ) {
                Toast.makeText(this, R.string.discovery_needs_credentials, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }

            if (autoJoinService?.isDiscovering == true) {
                Toast.makeText(this, R.string.discovery_in_progress, Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }

            showDiscoveryProgress(true)

            val intent = Intent(this, AutoJoinService::class.java).apply {
                putExtra("DISCOVER_CLASSES", true)
            }
            startService(intent)
        }

        // ── Cancel Discovery ─────────────────────────────────────────────────
        btnCancelDiscovery.setOnClickListener {
            val intent = Intent(this, AutoJoinService::class.java).apply {
                putExtra("CANCEL_DISCOVERY", true)
            }
            startService(intent)
            showDiscoveryProgress(false)
        }

        // ── Manage Classes ───────────────────────────────────────────────────
        btnManageClasses.setOnClickListener {
            startActivity(Intent(this, ManageClassesActivity::class.java))
        }

        // ── Go To Class (برو کلاس) ──────────────────────────────────────────
        btnGoToClass.setOnClickListener {
            val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
            if (prefs.getString("USERNAME", "").isNullOrEmpty() ||
                prefs.getString("PASSWORD", "").isNullOrEmpty()
            ) {
                Toast.makeText(this, "ابتدا اطلاعات ورود را وارد کنید", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }

            if (autoJoinService?.isDiscovering == true) {
                Toast.makeText(this, "لطفاً صبر کنید تا اکتشاف تمام شود", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }

            Toast.makeText(this, "در حال بررسی برنامه کلاسی...", Toast.LENGTH_SHORT).show()

            val intent = Intent(this, AutoJoinService::class.java).apply {
                putExtra("GO_TO_CLASS", true)
            }
            startService(intent)
        }

        // First launch prompt
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        if (prefs.getString("USERNAME", "").isNullOrEmpty() ||
            prefs.getString("PASSWORD", "").isNullOrEmpty()
        ) {
            showCredentialInputs(loadSaved = false, focus = false)
        }

        checkOverlayPermissionAndStartService()
    }

    override fun onResume() {
        super.onResume()
        // Refresh credential display whenever the activity comes back to the foreground
        updateCredentialStatusDisplay()
    }

    override fun onPostResume() {
        super.onPostResume()
        autoJoinService?.enableMeetingMicrophone()
        requestLaunchPermissions()
    }

    private fun requestLaunchPermissions() {
        if (isFinishing || waitingForOverlayPermission || requestingLaunchPermissions) return
        val preferences = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        val meetingPermissionsRequested = preferences.getBoolean("meeting_permissions_requested", false)
        val phonePermissionRequested = preferences.getBoolean("phone_permission_requested", false)
        if (!meetingPermissionsRequested || !phonePermissionRequested) {
            val permissions = buildList {
                if (!meetingPermissionsRequested) {
                    add(Manifest.permission.RECORD_AUDIO)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                        add(Manifest.permission.POST_NOTIFICATIONS)
                    }
                }
                if (!phonePermissionRequested) add(Manifest.permission.READ_PHONE_STATE)
            }.filter { ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED }
            preferences.edit().putBoolean("meeting_permissions_requested", true)
                .putBoolean("phone_permission_requested", true).apply()
            if (permissions.isNotEmpty()) {
                requestingLaunchPermissions = true
                launchPermissions.launch(permissions.toTypedArray())
                return
            }
        }
        showFirstRunTour()
    }

    private fun configureAutoJoinAudio() {
        val audioSwitch = findViewById<SwitchMaterial>(R.id.switchAutoJoinMicrophone)
        val preferences = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        fun updateLabel(useMicrophone: Boolean) {
            audioSwitch.setText(
                if (useMicrophone) R.string.auto_join_with_microphone else R.string.auto_join_listen_only
            )
        }

        audioSwitch.isChecked = autoJoinUsesMicrophone()
        updateLabel(audioSwitch.isChecked)
        audioSwitch.setOnCheckedChangeListener { _, useMicrophone ->
            preferences.edit().putBoolean(AUTO_JOIN_WITH_MICROPHONE, useMicrophone).apply()
            updateLabel(useMicrophone)
            if (useMicrophone) {
                if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
                    PackageManager.PERMISSION_GRANTED
                ) {
                    autoJoinService?.enableMeetingMicrophone()
                } else {
                    microphonePermission.launch(Manifest.permission.RECORD_AUDIO)
                }
            }
        }

        val volume = findViewById<Slider>(R.id.sliderClassVolume)
        volume.value = classAudioVolume().toFloat()
        volume.setLabelFormatter { getString(R.string.class_volume_percent, it.toInt()) }
        volume.addOnChangeListener { _, value, fromUser ->
            if (fromUser) {
                preferences.edit().putInt(CLASS_AUDIO_VOLUME, value.toInt()).apply()
                autoJoinService?.refreshClassAudio()
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        dashboardTour?.let { outState.putInt("dashboardTourStep", it.stepIndex) }
    }

    private fun showFirstRunTour() {
        val preferences = getSharedPreferences("DashboardTour", Context.MODE_PRIVATE)
        if (!preferences.getBoolean("completed", false) || restoredTourStep != null) {
            showTour(restoredTourStep ?: 0)
        }
    }

    private fun showTour(initialStep: Int) {
        if (isFinishing || waitingForOverlayPermission || dashboardTour != null) return
        val preferences = getSharedPreferences("DashboardTour", Context.MODE_PRIVATE)
        val dashboard = findViewById<ScrollView>(R.id.main)
        val tour = DashboardTour(this, dashboard, initialStep) {
            preferences.edit().putBoolean("completed", true).apply()
            dashboardTour = null
            restoredTourStep = null
        }
        dashboardTour = tour
        addContentView(tour, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
    }

    private fun showDiscoveryProgress(active: Boolean) {
        discoveryProgressSection.visibility = if (active) View.VISIBLE else View.GONE
        btnDiscoverClasses.isEnabled = !active
        if (active) discoveryResult.visibility = View.GONE
    }

    private fun showPortalPage(active: Boolean) {
        portalStatus.isVisible = !active
        portalStatus.setText(
            if (isBound) R.string.portal_idle else R.string.waiting_for_service
        )
        portalCard.updateLayoutParams {
            height = if (active) resources.getDimensionPixelSize(R.dimen.portal_page_height) else WRAP_CONTENT
        }
        webViewContainer.children.filterIsInstance<WebView>().firstOrNull()?.isVisible = active
    }

    // ── Credential helpers ───────────────────────────────────────────────────

    private fun updateCredentialStatusDisplay() {
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        val user = prefs.getString("USERNAME", "") ?: ""
        val pass = prefs.getString("PASSWORD", "") ?: ""
        if (user.isNotEmpty() && pass.isNotEmpty()) {
            tvCredentialStatus.setText(R.string.credential_status_saved)
            btnShowCredentials.setText(R.string.btn_edit)
        } else {
            tvCredentialStatus.setText(R.string.credential_status_empty)
            btnShowCredentials.setText(R.string.btn_setup)
        }
    }

    private fun showCredentialInputs(loadSaved: Boolean = true, focus: Boolean = true) {
        val prefs = getSharedPreferences("LMS_PREFS", Context.MODE_PRIVATE)
        if (loadSaved) {
            etUsername.setText(prefs.getString("USERNAME", "") ?: "")
            etPassword.setText(prefs.getString("PASSWORD", "") ?: "")
        } else {
            etUsername.setText("")
            etPassword.setText("")
        }
        credentialInputSection.visibility = View.VISIBLE
        btnShowCredentials.visibility = View.GONE
        if (focus) etUsername.requestFocus()
    }

    private fun hideCredentialInputs() {
        credentialInputSection.visibility = View.GONE
        btnShowCredentials.visibility = View.VISIBLE
        usernameField.error = null
        passwordField.error = null
        etPassword.setText("")
    }

    // ── Biometric ────────────────────────────────────────────────────────────

    private fun authenticateAndShowCredentials() {
        val bm = BiometricManager.from(this)
        when (bm.canAuthenticate(
            BiometricManager.Authenticators.BIOMETRIC_WEAK or
                    BiometricManager.Authenticators.DEVICE_CREDENTIAL
        )) {
            BiometricManager.BIOMETRIC_SUCCESS -> showBiometricPrompt()
            else -> showCredentialInputs()
        }
    }

    private fun showBiometricPrompt() {
        val executor = ContextCompat.getMainExecutor(this)
        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                showCredentialInputs()
            }
            override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                if (errorCode != BiometricPrompt.ERROR_USER_CANCELED &&
                    errorCode != BiometricPrompt.ERROR_NEGATIVE_BUTTON
                ) {
                    Toast.makeText(
                        this@MainActivity, getString(R.string.auth_error, errString),
                        Toast.LENGTH_SHORT
                    ).show()
                }
            }
            override fun onAuthenticationFailed() {
                Toast.makeText(this@MainActivity, R.string.auth_failed, Toast.LENGTH_SHORT).show()
            }
        }
        BiometricPrompt(this, executor, callback).authenticate(
            BiometricPrompt.PromptInfo.Builder()
                .setTitle(getString(R.string.biometric_title))
                .setSubtitle(getString(R.string.biometric_subtitle))
                .setAllowedAuthenticators(
                    BiometricManager.Authenticators.BIOMETRIC_WEAK or
                            BiometricManager.Authenticators.DEVICE_CREDENTIAL
                )
                .build()
        )
    }

    // ── Service ──────────────────────────────────────────────────────────────

    private fun checkOverlayPermissionAndStartService() {
        if (!Settings.canDrawOverlays(this)) {
            waitingForOverlayPermission = true
            overlayPermissionLauncher.launch(
                Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, "package:$packageName".toUri())
            )
            Toast.makeText(this, R.string.allow_overlay, Toast.LENGTH_LONG).show()
        } else {
            startAutoJoinService()
        }
    }

    private fun startAutoJoinService() {
        val si = Intent(this, AutoJoinService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(si)
        else startService(si)
    }

    override fun onStart() {
        super.onStart()
        if (Settings.canDrawOverlays(this)) {
            Intent(this, AutoJoinService::class.java).also {
                hasServiceBinding = bindService(it, connection, Context.BIND_AUTO_CREATE)
            }
        }
    }

    override fun onStop() {
        super.onStop()
        if (hasServiceBinding) {
            autoJoinService?.logUpdateListener = null
            autoJoinService?.portalPageListener = null
            autoJoinService?.discoveryCompleteListener = null
            autoJoinService?.attachToBackground()
            unbindService(connection)
            hasServiceBinding = false
            isBound = false
            autoJoinService = null
        }
    }
}

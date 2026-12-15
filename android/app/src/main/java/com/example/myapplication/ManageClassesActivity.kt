package com.example.myapplication

import android.app.TimePickerDialog
import android.content.Intent
import android.graphics.Rect
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.text.BidiFormatter
import androidx.core.text.TextDirectionHeuristicsCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import com.google.android.material.button.MaterialButton
import com.google.android.material.button.MaterialButtonToggleGroup
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.switchmaterial.SwitchMaterial
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import java.util.Calendar
import java.util.Locale

class ManageClassesActivity : AppCompatActivity() {
    private lateinit var classListContainer: LinearLayout
    private lateinit var tvClassCount: TextView
    private val classEntries = mutableListOf<ClassEntry>()

    private data class ClassEntry(
        val course: ClassDiscoveryManager.DiscoveredClass,
        val platformToggle: MaterialButtonToggleGroup,
        val switchEnabled: SwitchMaterial
    )

    private val dayNames = mapOf(
        "sat" to R.string.day_sat, "sun" to R.string.day_sun, "mon" to R.string.day_mon,
        "tue" to R.string.day_tue, "wed" to R.string.day_wed, "thu" to R.string.day_thu,
        "fri" to R.string.day_fri
    )
    private val rtlFormatter = BidiFormatter.getInstance(true)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_manage_classes)

        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.manageRoot)) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        classListContainer = findViewById(R.id.classListContainer)
        tvClassCount = findViewById(R.id.tvClassCount)
        findViewById<MaterialButton>(R.id.btnBack).setOnClickListener { finish() }

        findViewById<MaterialButton>(R.id.btnSaveSchedule).setOnClickListener {
            saveClassOptions()
            val classes = ClassDiscoveryManager.loadDiscoveredClasses(this)
            ClassDiscoveryManager.generateScheduleJson(this, classes)
            startService(Intent(this, AutoJoinService::class.java).putExtra("RELOAD_SCHEDULE", true))
            Toast.makeText(this, R.string.schedule_saved, Toast.LENGTH_SHORT).show()
            finish()
        }

        findViewById<MaterialButton>(R.id.btnAddManualClass).setOnClickListener {
            saveClassOptions()
            showClassDialog(null)
        }

        loadAndDisplay()
    }

    private fun loadAndDisplay() {
        classEntries.clear()
        classListContainer.removeAllViews()
        val classes = ClassDiscoveryManager.loadDiscoveredClasses(this)

        tvClassCount.text = if (classes.isEmpty()) getString(R.string.no_classes_found)
        else getString(R.string.class_count, classes.size)

        classes.forEachIndexed { index, course ->
            val card = layoutInflater.inflate(R.layout.item_class_card, classListContainer, false)
            card.findViewById<TextView>(R.id.tvClassName).text = course.name

            val group = course.url.takeIf { LmsHomePage.path(it)?.startsWith("/panel/myLesson/") == true }
                ?.let { Uri.parse(it).lastPathSegment }
            card.findViewById<TextView>(R.id.tvClassGroup).apply {
                isVisible = group != null
                if (group != null) text = getString(R.string.manage_group, group)
            }

            val time = rtlFormatter.unicodeWrap(
                "${course.start}–${course.end}", TextDirectionHeuristicsCompat.LTR
            )
            card.findViewById<TextView>(R.id.tvClassSchedule).text = course.days.joinToString("\n") { day ->
                "${dayNames[day]?.let(::getString) ?: day}  $time"
            }

            val platform = card.findViewById<MaterialButtonToggleGroup>(R.id.platformToggle)
            val enabled = card.findViewById<SwitchMaterial>(R.id.switchEnabled)
            platform.check(if (course.platform.equals("NIMA", true)) R.id.btnNima else R.id.btnLms)
            enabled.isChecked = course.enabled
            classEntries.add(ClassEntry(course, platform, enabled))

            card.findViewById<MaterialButton>(R.id.btnEditClass).setOnClickListener {
                saveClassOptions()
                showClassDialog(index)
            }

            classListContainer.addView(card)
        }
    }

    private fun showClassDialog(index: Int?) {
        val existing = index?.let { ClassDiscoveryManager.loadDiscoveredClasses(this).getOrNull(it) }
        val builder = MaterialAlertDialogBuilder(this)
        val inflater = layoutInflater.cloneInContext(builder.context)
        val editor = inflater.inflate(R.layout.dialog_add_class, null)
        val title = inflater.inflate(R.layout.dialog_class_title, null) as TextView
        title.setText(if (existing == null) R.string.editor_title_add else R.string.editor_title_edit)
        val nameField = editor.findViewById<TextInputLayout>(R.id.courseNameField)
        val nameInput = editor.findViewById<TextInputEditText>(R.id.etCourseName)
        val platform = editor.findViewById<MaterialButtonToggleGroup>(R.id.platformToggleDialog)
        val start = editor.findViewById<MaterialButton>(R.id.btnStartTime)
        val end = editor.findViewById<MaterialButton>(R.id.btnEndTime)
        val error = editor.findViewById<TextView>(R.id.editorError)

        val days = mapOf(
            "sat" to R.id.cbSat, "sun" to R.id.cbSun, "mon" to R.id.cbMon, "tue" to R.id.cbTue,
            "wed" to R.id.cbWed, "thu" to R.id.cbThu, "fri" to R.id.cbFri
        ).mapValues { (_, id) -> editor.findViewById<CheckBox>(id) }

        var startTime = existing?.start.orEmpty()
        var endTime = existing?.end.orEmpty()
        nameInput.setText(existing?.name.orEmpty())
        platform.check(if (existing?.platform.equals("NIMA", true)) R.id.btnNimaDialog else R.id.btnLmsDialog)
        existing?.days?.forEach { days[it]?.isChecked = true }

        if (startTime.isNotEmpty()) start.text = getString(R.string.editor_start_value, startTime)
        if (endTime.isNotEmpty()) end.text = getString(R.string.editor_end_value, endTime)
        start.setOnClickListener {
            showTimePicker(startTime) { selected ->
                startTime = selected
                start.text = getString(R.string.editor_start_value, selected)
            }
        }
        end.setOnClickListener {
            showTimePicker(endTime) { selected ->
                endTime = selected
                end.text = getString(R.string.editor_end_value, selected)
            }
        }

        builder.setCustomTitle(title)
            .setView(editor)
            .setNegativeButton(R.string.btn_cancel, null)
            .setPositiveButton(R.string.btn_save, null)

        if (existing != null) {
            builder.setNeutralButton(R.string.editor_delete) { _, _ ->
                val classes = ClassDiscoveryManager.loadDiscoveredClasses(this).toMutableList()
                if (index in classes.indices) {
                    classes.removeAt(index)
                    ClassDiscoveryManager.saveDiscoveredClasses(this, classes)
                    loadAndDisplay()
                    Toast.makeText(this, R.string.editor_deleted, Toast.LENGTH_SHORT).show()
                }
            }
        }

        val dialog = builder.show()
        dialog.window?.decorView?.layoutDirection = View.LAYOUT_DIRECTION_RTL
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL)?.setTextColor(getColor(R.color.ui_error))
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val name = nameInput.text.toString().trim()
            val selectedDays = days.filterValues { it.isChecked }.keys.toList()
            nameField.error = getString(R.string.editor_name_required).takeIf { name.isEmpty() }
            val issue = when {
                startTime.isEmpty() || endTime.isEmpty() -> R.string.editor_time_required
                startTime >= endTime -> R.string.editor_time_order
                selectedDays.isEmpty() -> R.string.editor_days_required
                else -> null
            }
            error.isVisible = issue != null
            if (issue != null) error.setText(issue)
            if (name.isEmpty() || issue != null) {
                if (name.isEmpty()) nameInput.requestFocus()
                else error.post { error.requestRectangleOnScreen(Rect(0, 0, error.width, error.height)) }
                return@setOnClickListener
            }

            val updated = ClassDiscoveryManager.DiscoveredClass(
                name = name,
                url = existing?.url.orEmpty(),
                days = selectedDays,
                start = startTime,
                end = endTime,
                platform = if (platform.checkedButtonId == R.id.btnNimaDialog) "NIMA" else "LMS",
                enabled = existing?.enabled ?: true
            )
            val classes = ClassDiscoveryManager.loadDiscoveredClasses(this).toMutableList()
            if (existing != null && index in classes.indices) classes[index] = updated
            else classes.add(updated)

            ClassDiscoveryManager.saveDiscoveredClasses(this, classes)
            loadAndDisplay()
            val message = if (existing == null) R.string.editor_added else R.string.editor_updated
            Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
            dialog.dismiss()
        }
    }

    private fun showTimePicker(initialTime: String, onTimeSelected: (String) -> Unit) {
        val selected = initialTime.split(':').mapNotNull(String::toIntOrNull)
        val now = Calendar.getInstance()
        TimePickerDialog(
            this,
            { _, hour, minute -> onTimeSelected("%02d:%02d".format(Locale.ROOT, hour, minute)) },
            selected.getOrElse(0) { now.get(Calendar.HOUR_OF_DAY) },
            selected.getOrElse(1) { now.get(Calendar.MINUTE) },
            true
        ).show()
    }

    private fun saveClassOptions() {
        if (classEntries.isEmpty()) return
        val updated = classEntries.map { entry ->
            entry.course.copy(
                platform = if (entry.platformToggle.checkedButtonId == R.id.btnNima) "NIMA" else "LMS",
                enabled = entry.switchEnabled.isChecked
            )
        }
        if (updated != classEntries.map { it.course }) ClassDiscoveryManager.saveDiscoveredClasses(this, updated)
    }
}

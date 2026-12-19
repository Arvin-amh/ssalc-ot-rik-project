package com.example.myapplication

import android.content.Context
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.google.android.material.button.MaterialButton
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DashboardTourUiTest {
    @Test
    fun explainsClassAudioAndLetsTheUserGoBackOrReopenTheTour() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences("DashboardTour", Context.MODE_PRIVATE)
        val wasCompleted = preferences.getBoolean("completed", false).takeIf { preferences.contains("completed") }
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                scenario.onActivity { activity ->
                    fun button(id: Int) = activity.findViewById<MaterialButton>(id)
                    fun title() = activity.findViewById<TextView>(R.id.tourTitle).text.toString()

                    button(R.id.btnShowTour).performClick()
                    assertEquals(activity.getString(R.string.tour_overview_title), title())
                    assertFalse(button(R.id.tourPrevious).isEnabled)

                    repeat(6) { button(R.id.tourNext).performClick() }
                    assertEquals(activity.getString(R.string.class_volume), title())
                    button(R.id.tourPrevious).performClick()
                    assertEquals(activity.getString(R.string.tour_audio_mode_title), title())
                    activity.onBackPressedDispatcher.onBackPressed()
                    assertEquals(activity.getString(R.string.home_join_action), title())

                    button(R.id.tourSkip).performClick()
                    assertNull(activity.findViewById<MaterialButton>(R.id.tourNext))
                    button(R.id.btnShowTour).performClick()
                    assertEquals(activity.getString(R.string.tour_overview_title), title())
                }
            }
        } finally {
            val editor = preferences.edit()
            if (wasCompleted == null) editor.remove("completed") else editor.putBoolean("completed", wasCompleted)
            editor.apply()
        }
    }
}

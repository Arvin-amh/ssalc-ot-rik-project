package com.example.myapplication

import android.content.res.Configuration
import android.text.TextPaint
import android.view.View
import android.widget.TextView
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.res.ResourcesCompat
import androidx.test.core.app.ActivityScenario
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.Espresso.closeSoftKeyboard
import androidx.test.espresso.UiController
import androidx.test.espresso.ViewAction
import androidx.test.espresso.action.ViewActions.scrollTo
import androidx.test.espresso.assertion.ViewAssertions.matches
import androidx.test.espresso.matcher.RootMatchers.isDialog
import androidx.test.espresso.matcher.ViewMatchers.hasFocus
import androidx.test.espresso.matcher.ViewMatchers.isChecked
import androidx.test.espresso.matcher.ViewMatchers.isDisplayed
import androidx.test.espresso.matcher.ViewMatchers.withId
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.hamcrest.Matcher
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ClassEditorUiTest {
    @Test
    fun editorOpensAndKeepsInvalidInputInLightTheme() = checkEditor(AppCompatDelegate.MODE_NIGHT_NO)

    @Test
    fun editorOpensAndKeepsInvalidInputInDarkTheme() = checkEditor(AppCompatDelegate.MODE_NIGHT_YES)

    private fun checkEditor(mode: Int) {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val previousMode = AppCompatDelegate.getDefaultNightMode()
        instrumentation.runOnMainSync { AppCompatDelegate.setDefaultNightMode(mode) }
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                scenario.onActivity {
                    val expected = if (mode == AppCompatDelegate.MODE_NIGHT_YES) {
                        Configuration.UI_MODE_NIGHT_YES
                    } else Configuration.UI_MODE_NIGHT_NO
                    assertEquals(expected, it.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK)
                    val join = it.findViewById<TextView>(R.id.btnGoToClass)
                    val reference = TextPaint(join.paint).apply {
                        typeface = ResourcesCompat.getFont(it, R.font.iran_sans_x)
                    }
                    val label = join.text.toString()
                    assertEquals(reference.measureText(label), join.paint.measureText(label), 0.1f)
                    it.findViewById<View>(R.id.btnManageClasses).performClick()
                }
                val activate = activateVisibleButton()
                onView(withId(R.id.btnAddManualClass)).perform(activate)
                dialogView(android.R.id.button1).perform(activate)
                dialogView(R.id.etCourseName).check(matches(hasFocus()))
                closeSoftKeyboard()

                dialogView(R.id.btnNimaDialog).perform(scrollTo(), activate).check(matches(isChecked()))
                dialogView(R.id.btnLmsDialog).perform(scrollTo(), activate).check(matches(isChecked()))
                dialogView(R.id.cbSat).perform(scrollTo(), activate).check(matches(isChecked()))

                dialogView(R.id.btnStartTime).perform(scrollTo(), activate)
                dialogView(android.R.id.button2).perform(activate)
                dialogView(R.id.btnEndTime).perform(scrollTo(), activate)
                dialogView(android.R.id.button2).perform(activate)

                dialogView(android.R.id.button2).perform(activate)
                onView(withId(R.id.btnSaveSchedule)).check(matches(isDisplayed()))
                onView(withId(R.id.btnBack)).perform(activate)
                onView(withId(R.id.btnGoToClass)).check(matches(isDisplayed()))
            }
        } finally {
            instrumentation.runOnMainSync { AppCompatDelegate.setDefaultNightMode(previousMode) }
        }
    }

    private fun dialogView(id: Int) = onView(withId(id)).inRoot(isDialog())

    private fun activateVisibleButton() = object : ViewAction {
        override fun getDescription() = "activate the visible button"
        override fun getConstraints(): Matcher<View> = isDisplayed()

        override fun perform(uiController: UiController, view: View) {
            view.performClick()
            uiController.loopMainThreadUntilIdle()
        }
    }
}

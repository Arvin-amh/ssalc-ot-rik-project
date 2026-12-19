package com.example.myapplication

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.Calendar
import java.util.TimeZone

class ClassScheduleTest {
    @Test
    fun switchesToTheNextClassAtTheSharedBoundary() {
        val first = ClassSpec("First", "08:00", "10:00", listOf("sat"), "LMS")
        val second = ClassSpec("Second", "10:00", "12:00", listOf("sat"), "NIMA")
        val schedule = listOf(first, second)
        val now = Calendar.getInstance(TimeZone.getTimeZone("Asia/Tehran")).apply {
            clear()
            set(2026, Calendar.DECEMBER, 19, 9, 59, 59)
        }

        assertEquals(first, schedule.activeClassAt(now))
        now.add(Calendar.SECOND, 1)
        assertEquals(second, schedule.activeClassAt(now))
        now.add(Calendar.HOUR_OF_DAY, 2)
        assertNull(schedule.activeClassAt(now))
    }

    @Test
    fun parsesDashboardSessionsWithPersianDaysAndTimes() {
        assertEquals(
            listOf(
                Triple("sun", "15:00", "17:00"),
                Triple("tue", "09:15", "10:45"),
                Triple("sat", "07:45", "09:15")
            ),
            ClassDiscoveryManager.parseScheduleText(
                "یکشنبه 15:00–17:00 (خيام2 (درب سعيد) كلاس 06)، سه‌شنبه ۰۹:۱۵–۱۰:۴۵، شنبه 7:45–09:15"
            )
        )
    }

    @Test
    fun supportsThePreviousScheduleFormatAndSkipsMissingOrInvalidTimes() {
        assertEquals(
            listOf(Triple("mon", "09:15", "10:45"), Triple("wed", "09:15", "10:45")),
            ClassDiscoveryManager.parseScheduleText(
                "دوشنبه 09:15 - 10:45 / چهار شنبه ٠٩:١٥ - ١٠:٤٥ / شنبه 25:00–26:00 / —"
            )
        )
    }
}

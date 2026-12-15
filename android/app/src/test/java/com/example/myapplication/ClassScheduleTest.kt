package com.example.myapplication

import org.junit.Assert.assertEquals
import org.junit.Test

class ClassScheduleTest {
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

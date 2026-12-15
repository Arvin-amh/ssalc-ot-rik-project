package com.example.myapplication

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

object ClassDiscoveryManager {

    private const val DISCOVERED_FILE = "discovered_classes.json"
    private const val SCHEDULE_FILE = "schedule.json"

    data class DiscoveredClass(
        val name: String,
        val url: String,
        val days: List<String>,
        val start: String,
        val end: String,
        var platform: String = "LMS",
        var enabled: Boolean = true
    )

    private val weekdays = mapOf(
        "شنبه" to "sat", "یکشنبه" to "sun", "دوشنبه" to "mon",
        "سهشنبه" to "tue", "چهارشنبه" to "wed", "پنجشنبه" to "thu", "جمعه" to "fri"
    )
    private val whitespace = Regex("""[\s\u00a0\u200c\u200d]+""")
    private val directionMarks = Regex("""[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]""")
    private val sessionPattern = Regex(
        """(?<!\p{L})(یک\s*شنبه|دو\s*شنبه|سه\s*شنبه|چهار\s*شنبه|پنج\s*شنبه|شنبه|جمعه)\s+(\d{1,2}:\d{2})\s*[-–—−]\s*(\d{1,2}:\d{2})(?!\d)"""
    )

    internal fun normalizePersian(text: String): String = text
        .replace('ي', 'ی')
        .replace('ك', 'ک')
        .replace(directionMarks, "")
        .replace(whitespace, " ")
        .trim()

    private fun normalizeTime(time: String): String? {
        val (hour, minute) = time.split(':').map(String::toInt)
        if (hour !in 0..23 || minute !in 0..59) return null
        return "%02d:%02d".format(java.util.Locale.ROOT, hour, minute)
    }

    fun parseScheduleText(raw: String): List<Triple<String, String, String>> {
        val text = normalizePersian(raw).map { char ->
            char.digitToIntOrNull()?.digitToChar() ?: char
        }.joinToString("")
        return sessionPattern.findAll(text).mapNotNull { match ->
            val (weekday, from, until) = match.destructured
            val start = normalizeTime(from) ?: return@mapNotNull null
            val end = normalizeTime(until) ?: return@mapNotNull null
            val day = weekdays.getValue(weekday.replace(" ", ""))
            Triple(day, start, end).takeIf { end > start }
        }.distinct().toList()
    }

    fun saveDiscoveredClasses(context: Context, classes: List<DiscoveredClass>) {
        val arr = JSONArray()
        for (c in classes) {
            val obj = JSONObject().apply {
                put("name", c.name)
                put("url", c.url)
                put("days", JSONArray(c.days))
                put("start", c.start)
                put("end", c.end)
                put("platform", c.platform)
                put("enabled", c.enabled)
            }
            arr.put(obj)
        }
        File(context.filesDir, DISCOVERED_FILE).writeText(arr.toString(2))
    }

    fun loadDiscoveredClasses(context: Context): List<DiscoveredClass> {
        val file = File(context.filesDir, DISCOVERED_FILE)
        if (!file.exists()) return emptyList()

        return try {
            val arr = JSONArray(file.readText())
            (0 until arr.length()).map { i ->
                val obj = arr.getJSONObject(i)
                val daysArr = obj.getJSONArray("days")
                DiscoveredClass(
                    name = obj.getString("name"),
                    url = obj.optString("url", ""),
                    days = (0 until daysArr.length()).map { daysArr.getString(it) },
                    start = obj.getString("start"),
                    end = obj.getString("end"),
                    platform = obj.optString("platform", "LMS"),
                    enabled = obj.optBoolean("enabled", true)
                )
            }
        } catch (e: Exception) {
            emptyList()
        }
    }

    fun generateScheduleJson(context: Context, classes: List<DiscoveredClass>) {
        val enabledClasses = classes.filter { it.enabled && it.days.isNotEmpty() }

        data class Key(
            val name: String,
            val start: String,
            val end: String,
            val platform: String,
            val url: String
        )

        val grouped = mutableMapOf<Key, MutableSet<String>>()

        for (c in enabledClasses) {
            val key = Key(c.name, c.start, c.end, c.platform, c.url)
            grouped.getOrPut(key) { mutableSetOf() }.addAll(c.days)
        }

        val arr = JSONArray()
        for ((key, days) in grouped) {
            arr.put(
                JSONObject().apply {
                    put("name", key.name)
                    put("days", JSONArray(days.toList()))
                    put("start", key.start)
                    put("end", key.end)
                    put("platform", key.platform)
                    put("url", key.url)
                }
            )
        }

        File(context.filesDir, SCHEDULE_FILE).writeText(arr.toString(2))
    }

    fun loadScheduleJson(context: Context): String {
        val internalFile = File(context.filesDir, SCHEDULE_FILE)
        if (internalFile.exists()) {
            return internalFile.readText()
        }

        return try {
            context.assets.open(SCHEDULE_FILE).bufferedReader().use { it.readText() }
        } catch (e: Exception) {
            "[]"
        }
    }

    /**
     * Optional helper: wipe discovered/schedule files so the user can rediscover cleanly.
     */
    fun clearSavedDiscovery(context: Context) {
        File(context.filesDir, DISCOVERED_FILE).delete()
        File(context.filesDir, SCHEDULE_FILE).delete()
    }
}
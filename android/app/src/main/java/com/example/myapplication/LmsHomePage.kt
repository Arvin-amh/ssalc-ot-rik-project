package com.example.myapplication

import android.net.Uri
import org.json.JSONObject

internal object LmsHomePage {
    private const val HOST = "lmshome.aut.ac.ir"
    const val HOME = "https://$HOST/"

    fun path(url: String): String? = Uri.parse(url).let {
        it.path.takeIf { _ -> it.scheme == "https" && it.host == HOST }
    }

    private val controls = """
        const visible = element => element.getClientRects().length > 0;
        const label = element => element.textContent.replace(/\s+/g, ' ').trim();
        const courseRows = () => Array.from(document.querySelectorAll(
            '[data-tour="tour-dash-courses"] a.course-row[href^="/panel/myLesson/"]'
        )).filter(row => row.querySelector('.view-btn'));
    """.trimIndent()

    const val OPEN_LOGIN = """
        const login = Array.from(document.querySelectorAll('a[href="/login"]'))
            .find(link => visible(link) && label(link) === 'ورود به سامانه');
        if (!login) return null;
        login.click();
        return true;
    """

    const val OPEN_SSO = """
        const button = Array.from(document.querySelectorAll('button:not(:disabled)'))
            .find(button => visible(button) && label(button).includes('ورود از طریق احراز هویت مرکزی'));
        if (!button) return null;
        button.click();
        return true;
    """

    private const val CLOSE_TUTORIAL = """
        const buttons = Array.from(document.querySelectorAll('button')).filter(visible);
        const skip = buttons.find(button => label(button) === 'رد شدن');
        if (skip) {
            for (let panel = skip.parentElement; panel && panel !== document.body; panel = panel.parentElement) {
                if (!label(panel).includes('آشنایی با پیشخوان')) continue;
                const close = buttons.find(button => panel.contains(button) &&
                    (button.querySelector('svg.lucide-x') ||
                     /^(بستن|close)$/i.test(button.getAttribute('aria-label') || '')));
                (close || skip).click();
                return null;
            }
        }
    """

    const val READ_COURSES = CLOSE_TUTORIAL + """
        const rows = courseRows();
        if (!rows.length) return null;
        return rows.map(row => {
            const paragraphs = row.querySelectorAll('p');
            return {
                name: paragraphs[0]?.textContent.trim() || '',
                schedule: paragraphs[2]?.textContent.trim() || '',
                url: row.href
            };
        });
    """

    fun openCourse(url: String) = CLOSE_TUTORIAL + """
        const row = courseRows().find(row => row.href === ${JSONObject.quote(url)});
        if (!row) return null;
        row.querySelector('.view-btn').click();
        return true;
    """

    fun script(url: String, action: String) = """
        (() => {
            if (location.href !== ${JSONObject.quote(url)}) return null;
            $controls
            $action
        })()
    """.trimIndent()
}

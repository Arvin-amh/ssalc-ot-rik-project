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

    fun joinSession(spec: ClassSpec) = """
        const nima = ${spec.platform == "NIMA"};
        const normalize = text => text.replace(/[۰-۹٠-٩]/g,
            digit => digit.charCodeAt(0) - (digit >= '۰' ? '۰' : '٠').charCodeAt(0))
            .replace(/ي/g, 'ی').replace(/ك/g, 'ک').replace(/[\s\u200c\u200e\u200f]+/g, ' ').trim();
        const start = ${JSONObject.quote(spec.startTime)};
        const name = normalize(${JSONObject.quote(spec.name)}).slice(0, 8);
        const matchesStart = element => Array.from(normalize(element.textContent)
            .matchAll(/(?:^|[^\d])(\d{1,2}:\d{2})(?:\s*(?:[-‐‑–—−]|تا)\s*\d{1,2}:\d{2})?/g))
            .some(match => match[1].padStart(5, '0') === start);
        const matchesSession = element => matchesStart(element) && (!nima || normalize(element.textContent).includes(name));
        const selector = 'button, a, [role="button"], input[type="submit"]';
        const joinLabel = control => normalize((control.matches('input') ? control.value : label(control)) ||
            control.getAttribute('aria-label') || '');
        const isLive = control => /^در حال برگزاری\s*[-–—]\s*ورود$/.test(joinLabel(control));
        const isJoin = control => isLive(control) ||
            /^(ورود|ورود به جلسه بیگبلوباتن)$/.test(joinLabel(control)) ||
            (nima && control.matches('button[name="join"]'));
        const enabled = control => visible(control) && !control.matches(':disabled, .p-disabled, [aria-disabled="true"]');
        const clickJoin = controls => {
            const available = controls.filter(enabled);
            const control = available.find(isLive) || available[0];
            if (!control) return null;
            control.click();
            return true;
        };
        const controlsIn = element => Array.from(element.querySelectorAll(selector)).filter(isJoin);

        const rows = Array.from(document.querySelectorAll('tr:not(.child)')).filter(matchesSession).map(row => {
            const child = row.nextElementSibling;
            const details = child?.classList.contains('child') ? child : null;
            const buttons = controlsIn(row).concat(details ? controlsIn(details) : []);
            return { row, details, buttons };
        });
        const cardButtons = controlsIn(document).filter(control => {
            if (control.closest('tr') || !enabled(control)) return false;
            for (let section = control.parentElement; section && section !== document.body; section = section.parentElement) {
                if (controlsIn(section).length > 1) return false;
                if (matchesSession(section)) return true;
            }
            return false;
        });
        if (clickJoin(rows.flatMap(({ buttons }) => buttons).concat(cardButtons))) return true;

        for (const { row, details, buttons } of rows) {
            if (!nima && !buttons.length && !/هنوز (?:شروع|برگزار) نشده/.test(normalize(row.textContent))) {
                const form = row.querySelector('form[action*="join"]') || details?.querySelector('form[action*="join"]');
                if (form) {
                    form.submit();
                    return true;
                }
            }
            const expand = row.querySelector('.dtr-control, td[tabindex="0"], td.sorting_1');
            if (!details && expand && !expand.dataset.autExpanded) {
                expand.dataset.autExpanded = 'true';
                expand.click();
            }
        }

        return null;
    """

    fun script(url: String, action: String, matchBbbOrigin: Boolean = false) = """
        (() => {
            const expected = ${JSONObject.quote(url)};
            if ($matchBbbOrigin) {
                if (location.origin !== new URL(expected).origin ||
                        !(${BbbAudioPage.matchesClientLocation})) return null;
            } else if (location.href !== expected) return null;
            $controls
            $action
        })()
    """.trimIndent()
}

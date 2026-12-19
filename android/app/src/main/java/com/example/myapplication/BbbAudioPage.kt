package com.example.myapplication

internal object BbbAudioPage {
    const val CONNECT_AUDIO = """
        const controls = Array.from(document.querySelectorAll('button, [role="button"]')).filter(visible);
        const names = control => ['aria-label', 'title', 'data-tooltip']
            .map(attr => control.getAttribute(attr))
            .concat(label(control)).filter(Boolean)
            .map(text => text.replace(/[\u200e\u200f]/g, '').trim());
        const named = (control, pattern) => names(control).some(text => pattern.test(text));
        const join = /^(پیوستن به صدا|Join audio)$/i;
        const enabled = control => !control.matches(':disabled, [aria-disabled="true"]');
        const attempted = window._autAudioControls ??= new WeakMap();
        const click = (control, retryAfter = Infinity) => {
            if (!control || !enabled(control)) return null;
            const lastAttempt = attempted.get(control);
            const now = performance.now();
            if (lastAttempt !== undefined && now - lastAttempt < retryAfter) return null;
            attempted.set(control, now);
            control.click();
            return null;
        };

        const recover = controls.find(control => control.matches('[data-test="helpListenOnlyBtn"]'));
        if (recover) return click(recover, 5000);

        const listen = controls.find(control => control.matches('[data-test="listenOnlyBtn"]') ||
            named(control, /^(تنها شنونده|فقط گوش دادن|Listen only)$/i));
        if (listen) return click(listen);

        const settings = document.querySelector('[data-test="audioSettingsModal"]');
        if (settings && visible(settings)) {
            const microphone = settings.querySelector('select#inputDeviceSelector');
            if (!microphone || !enabled(microphone) ||
                    !Array.from(microphone.options).some(option => option.value === 'listen-only')) return null;
            if (microphone.value !== 'listen-only') {
                microphone.value = 'listen-only';
                microphone.dispatchEvent(new Event('change', { bubbles: true }));
                return null;
            }
            const dialog = settings.closest('[role="dialog"], [data-test="audioModal"], dialog');
            return click(controls.find(control => dialog?.contains(control) &&
                (control.matches('[data-test="joinEchoTestButton"]') || named(control, join))));
        }

        if (controls.some(control => control.matches(
                '[data-test="leaveAudio"], [data-test="leaveListenOnly"], [data-test="audioDropdownMenu"], ' +
                '[data-test="muteMicButton"], [data-test="unmuteMicButton"]') ||
                named(control, /^(ترک صدا|Leave audio)$/i))) return true;

        return click(controls.find(control => !control.closest('[role="dialog"], [data-test="audioModal"], dialog') &&
            (control.matches('[data-test="joinAudio"]') || named(control, join) ||
                control.querySelector('.icon-bbb-no_audio'))));
    """
}

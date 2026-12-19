package com.example.myapplication

import android.net.Uri

internal object BbbAudioPage {
    private val clientPaths = setOf("html5client", "fararoom4aut")
    val matchesClientLocation = "location.pathname.split('/').some(segment => " +
        clientPaths.joinToString(prefix = "[", postfix = "]") { "'$it'" } + ".includes(segment))"

    fun isClientPage(url: String): Boolean = Uri.parse(url).let { uri ->
        uri.scheme == "https" && uri.pathSegments.any { it in clientPaths }
    }

    private const val MAX_MICROPHONE_RETRIES = 5
    private const val CONNECTED_CONTROLS = "[data-test='leaveAudio'], [data-test='leaveListenOnly'], " +
        "[data-test='audioDropdownMenu'], [data-test='muteMicButton'], [data-test='unmuteMicButton']"

    private const val OUTPUT_CONTROL = """
        const output = window._autClassOutput ??= {
            volume: 1,
            duringCall: false,
            previousMute: new WeakMap(),
            lastAudioAction: new WeakMap(),
            webAudioRoutes: new Map(),
            webAudioMedia: new WeakSet(),
            detachedMedia: new Set(),
            get muted() { return this.duringCall || this.volume === 0; },
            apply(media) {
                if (!(media instanceof HTMLMediaElement)) return;
                media.volume = this.webAudioMedia.has(media) ? 1 : this.volume;
                if (this.muted) {
                    if (!this.previousMute.has(media)) this.previousMute.set(media, media.muted);
                    media.muted = true;
                } else if (this.previousMute.has(media)) {
                    media.muted = this.previousMute.get(media);
                    this.previousMute.delete(media);
                }
            }
        };
        if (!output.watchingPlayback) {
            document.addEventListener('play', event => output.apply(event.target), true);
            const play = HTMLMediaElement.prototype.play;
            HTMLMediaElement.prototype.play = function() {
                if (!this.isConnected) output.detachedMedia.add(this);
                output.apply(this);
                return play.apply(this, arguments);
            };
            const audioContext = window.AudioContext || window.webkitAudioContext;
            if (audioContext && window.AudioNode) {
                const connect = AudioNode.prototype.connect;
                const disconnect = AudioNode.prototype.disconnect;
                const createMediaSource = audioContext.prototype.createMediaElementSource;
                audioContext.prototype.createMediaElementSource = function(media) {
                    const source = createMediaSource.call(this, media);
                    output.webAudioMedia.add(media);
                    output.apply(media);
                    return source;
                };
                // Scale the signal going to the speakers without touching microphone or recording connections.
                AudioNode.prototype.connect = function(destination, ...ports) {
                    const context = this.context;
                    if (!(context instanceof audioContext) || destination !== context.destination) {
                        return connect.call(this, destination, ...ports);
                    }
                    let gain = output.webAudioRoutes.get(context);
                    if (!gain) {
                        gain = context.createGain();
                        gain.gain.value = output.muted ? 0 : output.volume;
                        connect.call(gain, destination);
                        output.webAudioRoutes.set(context, gain);
                        context.addEventListener('statechange', () => {
                            if (context.state === 'closed') output.webAudioRoutes.delete(context);
                        });
                    }
                    connect.call(this, gain, ...ports);
                    return destination;
                };
                AudioNode.prototype.disconnect = function(destination, ...ports) {
                    if (arguments.length === 0) return disconnect.call(this);
                    const gain = output.webAudioRoutes.get(this.context);
                    if (gain && destination === this.context.destination) {
                        try {
                            return disconnect.call(this, gain, ...ports);
                        } catch (error) {
                            if (error.name !== 'InvalidAccessError') throw error;
                        }
                    }
                    return disconnect.call(this, destination, ...ports);
                };
            }
            output.watchingPlayback = true;
        }
    """

    val installOutputControl = """
        (() => {
            if (window !== window.top || !($matchesClientLocation)) return;
            $OUTPUT_CONTROL
        })()
    """.trimIndent()

    fun applyOutput(volumePercent: Int, duringCall: Boolean, resetConnection: Boolean = false) = """
        $OUTPUT_CONTROL
        output.volume = ${volumePercent.coerceIn(0, 100)} / 100;
        output.duringCall = $duringCall;
        document.querySelectorAll('audio, video').forEach(media => output.apply(media));
        output.detachedMedia.forEach(media => {
            if (media.paused || media.ended || media.isConnected) output.detachedMedia.delete(media);
            else output.apply(media);
        });
        output.webAudioRoutes.forEach(gain => { gain.gain.value = output.muted ? 0 : output.volume; });

        if ($resetConnection) {
            delete window._autAudioControls;
            delete window._autAudioSession;
        }
        if (!output.duringCall) {
            const interrupted = output.interrupted === true;
            output.interrupted = false;
            return interrupted;
        }

        const controls = Array.from(document.querySelectorAll(
            'button, [role="button"], [role="menuitem"], [data-test="leaveAudio"]'
        )).filter(control => visible(control) && !control.closest('[aria-hidden="true"]'));
        const disconnect = controls.find(control => control.matches('[data-test="leaveAudio"]') ||
            (!control.matches('[aria-haspopup="menu"]') &&
                /^(ترک صدا|Leave audio)$/i.test(control.getAttribute('aria-label') || label(control))));
        const menu = controls.find(control => control.matches('[data-test="audioDropdownMenu"]'));
        const listenOnly = controls.find(control =>
            control.matches('[data-test="leaveListenOnly"]:not([aria-haspopup="menu"])'));
        const action = disconnect || menu || listenOnly;
        if (action && !action.matches(':disabled, [aria-disabled="true"], [aria-expanded="true"]')) {
            const now = performance.now();
            if (now - (output.lastAudioAction.get(action) ?? -Infinity) >= 2000) {
                output.lastAudioAction.set(action, now);
                action.click();
            }
        }
        if (action || controls.some(control => control.matches("$CONNECTED_CONTROLS"))) output.interrupted = true;
        return null;
    """

    fun connectAudio(microphoneAllowed: Boolean) = """
        if (window._autClassOutput?.duringCall) return null;
        const controls = Array.from(document.querySelectorAll('button, [role="button"]')).filter(visible);
        const names = control => ['aria-label', 'title', 'data-tooltip']
            .map(attr => control.getAttribute(attr))
            .concat(label(control)).filter(Boolean)
            .map(text => text.replace(/[\u200e\u200f]/g, '').trim());
        const named = (control, pattern) => names(control).some(text => pattern.test(text));
        const join = /^(پیوستن به صدا|Join audio)$/i;
        const enabled = control => !control.matches(':disabled, [aria-disabled="true"]');
        const attempted = window._autAudioControls ??= new WeakMap();
        const audio = window._autAudioSession ??= {
            listenOnly: ${!microphoneAllowed},
            microphoneRetries: 0,
            nextRetryAt: 0
        };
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
        const retryMic = controls.find(control => control.matches('[data-test="helpRetryMicBtn"]'));
        if (recover || retryMic) {
            const now = performance.now();
            if (now < audio.nextRetryAt) return null;
            if (!audio.listenOnly && retryMic && audio.microphoneRetries < $MAX_MICROPHONE_RETRIES) {
                if (!enabled(retryMic)) return null;
                audio.microphoneRetries++;
                audio.nextRetryAt = now + 5000;
                retryMic.click();
                return null;
            }
            audio.listenOnly = true;
            return click(recover, 5000);
        }

        const listen = controls.find(control => control.matches('[data-test="listenOnlyBtn"]') ||
            named(control, /^(تنها شنونده|فقط شونده|فقط شنونده|فقط گوش دادن|Listen only)$/i));
        if (!audio.listenOnly) {
            const echo = controls.find(control => control.matches('[data-test="echoYesBtn"]'));
            if (echo) return click(echo);
            const mic = controls.find(control => control.matches('[data-test="microphoneBtn"]') ||
                named(control, /^(میکروفون|Microphone)$/i));
            if (mic && enabled(mic)) return click(mic);
        }
        if (listen) return click(listen);

        const settings = document.querySelector('[data-test="audioSettingsModal"]');
        if (settings && visible(settings)) {
            const microphone = settings.querySelector('select#inputDeviceSelector');
            if (!microphone || !enabled(microphone)) return null;
            const options = Array.from(microphone.options).filter(option => !option.disabled);
            const isMicrophone = option => option.value && !['listen-only', 'not-found', 'finding'].includes(option.value);
            const selected = microphone.selectedOptions[0];
            const device = audio.listenOnly
                ? options.find(option => option.value === 'listen-only')
                : (selected && isMicrophone(selected) ? selected : options.find(isMicrophone));
            if (!device) return null;
            if (microphone.value !== device.value) {
                microphone.value = device.value;
                microphone.dispatchEvent(new Event('change', { bubbles: true }));
                return null;
            }
            const dialog = settings.closest('[role="dialog"], [data-test="audioModal"], dialog');
            return click(controls.find(control => dialog?.contains(control) &&
                (control.matches('[data-test="joinEchoTestButton"]') || named(control, join))));
        }

        if (controls.some(control => control.matches("$CONNECTED_CONTROLS") ||
                named(control, /^(ترک صدا|Leave audio)$/i))) return true;

        return click(controls.find(control => !control.closest('[role="dialog"], [data-test="audioModal"], dialog') &&
            (control.matches('[data-test="joinAudio"]') || named(control, join) ||
                control.querySelector('.icon-bbb-no_audio'))));
    """
}

const formats = [
    ['audio/webm;codecs=opus', 'webm'], ['audio/mp4', 'm4a'], ['audio/ogg;codecs=opus', 'ogg'],
    ['audio/webm', 'webm'], ['audio/ogg', 'ogg'],
];

function release(stream) {
    for (const track of stream?.getTracks() ?? []) track.stop();
}

function elapsed(since) {
    const seconds = Math.floor((performance.now() - since) / 1000);
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

function startWaveform(stream, bars) {
    const AudioContext = window.AudioContext ?? window.webkitAudioContext;
    if (!AudioContext) return null;
    let context;
    try {
        context = new AudioContext();
        const analyser = context.createAnalyser();
        analyser.fftSize = 1024;
        context.createMediaStreamSource(stream).connect(analyser);
        void context.resume().catch(() => {});
        const samples = new Uint8Array(analyser.fftSize);
        const levels = bars.map(() => 0.12);
        let frame;
        let last = -Infinity;
        function draw(now) {
            if (now - last >= 60) {
                last = now;
                analyser.getByteTimeDomainData(samples);
                let energy = 0;
                for (const sample of samples) energy += ((sample - 128) / 128) ** 2;
                levels.shift();
                levels.push(Math.min(1, 0.12 + Math.sqrt(energy / samples.length) * 4));
                bars.forEach((bar, index) => bar.style.setProperty('--level', levels[index]));
            }
            frame = requestAnimationFrame(draw);
        }
        frame = requestAnimationFrame(draw);
        return () => {
            cancelAnimationFrame(frame);
            for (const bar of bars) bar.style.removeProperty('--level');
            void context.close().catch(() => {});
        };
    } catch {
        if (context) void context.close().catch(() => {});
        return null;
    }
}

export function bindChatRecorder(form, { getThread, canAttach, addFiles, saveRecording, captureLimit, changed, report }) {
    const button = form.querySelector('[data-chat-record]');
    const bar = form.querySelector('[data-chat-recording]');
    const label = bar.querySelector('[data-chat-recording-label]');
    const clock = bar.querySelector('[data-chat-recording-time]');
    const waveform = bar.querySelector('[data-chat-recording-waveform]');
    const finish = bar.querySelector('[data-chat-recording-finish]');
    const transcribe = bar.querySelector('[data-chat-recording-transcribe]');
    const discard = bar.querySelector('[data-chat-recording-discard]');
    const bars = Array.from({ length: 36 }, () => document.createElement('span'));
    waveform.append(...bars);
    const picker = form.querySelector('[data-chat-audio-picker]');
    const format = window.MediaRecorder && navigator.mediaDevices?.getUserMedia
        && formats.find(([mime]) => MediaRecorder.isTypeSupported(mime));
    if (!format) {
        button.title = 'Selecionar áudio';
        button.setAttribute('aria-label', button.title);
    }
    let session;
    let pickerThread;

    function render() {
        const active = session && session.thread === getThread();
        bar.hidden = !active;
        button.hidden = Boolean(active);
        button.disabled = Boolean(session) || !canAttach(getThread());
        const recording = active && session.recorder?.state === 'recording';
        clock.hidden = !recording;
        finish.hidden = !recording;
        transcribe.hidden = !recording;
        waveform.hidden = !recording || !session.stopWaveform;
        if (!active) return;
        const status = recording ? 'Gravando' : session.recorder ? 'Preparando áudio…' : 'Aguardando microfone…';
        if (label.textContent !== status) label.textContent = status;
        if (recording) clock.textContent = elapsed(session.started);
    }

    function releaseCapture(capture) {
        clearInterval(capture.timer);
        capture.stopWaveform?.();
        capture.stopWaveform = null;
        release(capture.stream);
    }

    function end(capture, action) {
        capture.action = action;
        capture.finishing = true;
        if (capture.recorder && capture.recorder.state !== 'inactive') capture.recorder.stop();
        releaseCapture(capture);
        if (!capture.recorder || action === 'discard') {
            if (session === capture) session = null;
        }
        render();
    }

    function leave() {
        if (!session || session.finishing) return;
        end(session, session.recorder && canAttach(session.thread) ? 'attach' : 'discard');
        changed();
    }

    function sync() {
        if (session && (session.thread !== getThread() || !canAttach(session.thread))) leave();
        render();
    }

    async function start() {
        const thread = getThread();
        if (session || !canAttach(thread)) return;
        if (!format) {
            pickerThread = thread;
            picker.click();
            return;
        }
        const capture = { thread, action: 'attach', parts: [], bytes: 0 };
        session = capture;
        if (thread.sendFeedback?.source === 'attachments') report(thread, '');
        changed();
        discard.focus({ preventScroll: true });
        let limits;
        try {
            limits = await captureLimit(thread);
        } catch {
            limits = null;
        }
        if (capture !== session) return;
        if (!limits || !(limits.bytes > 0)) {
            session = null;
            report(thread, limits ? 'O rascunho já atingiu o limite de anexos.' : 'Não foi possível consultar os limites de gravação.');
            changed();
            return;
        }
        try {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            if (capture !== session || thread !== getThread() || !canAttach(thread)) {
                release(stream);
                return;
            }
            capture.stream = stream;
            const recorder = new MediaRecorder(stream, { mimeType: format[0], audioBitsPerSecond: 64000 });
            capture.recorder = recorder;
            recorder.addEventListener('dataavailable', ({ data }) => {
                if (capture.action === 'discard' || !data.size) return;
                capture.parts.push(data);
                capture.bytes += data.size;
                if (capture.bytes >= limits.bytes * 0.97 && recorder.state === 'recording') end(capture, 'attach');
            });
            recorder.addEventListener('error', () => {
                if (capture !== session) return;
                end(capture, 'discard');
                report(thread, 'A gravação foi interrompida. Tente gravar novamente.');
                changed();
            });
            recorder.addEventListener('stop', () => {
                releaseCapture(capture);
                if (capture !== session) return;
                const returnFocus = thread === getThread() && bar.contains(document.activeElement);
                session = null;
                if (capture.action !== 'discard' && canAttach(thread)) {
                    if (capture.bytes) {
                        const now = new Date();
                        const day = now.toLocaleDateString('pt-BR').replaceAll('/', '-');
                        const time = now.toLocaleTimeString('pt-BR', { hour12: false }).replaceAll(':', '-');
                        const file = new File(capture.parts, `Voz ${day} ${time}.${format[1]}`, { type: recorder.mimeType });
                        saveRecording(thread, file, capture.action === 'transcribe');
                    } else report(thread, 'A gravação ficou vazia. Tente gravar novamente.');
                }
                changed();
                if (returnFocus) button.focus({ preventScroll: true });
            }, { once: true });
            recorder.start(500);
            capture.started = performance.now();
            capture.stopWaveform = startWaveform(stream, bars);
            capture.timer = setInterval(() => {
                clock.textContent = elapsed(capture.started);
                if (limits.seconds && performance.now() - capture.started >= limits.seconds * 1000 - 500) {
                    end(capture, 'attach');
                }
            }, 250);
            render();
            finish.focus({ preventScroll: true });
        } catch (error) {
            if (capture !== session) return;
            session = null;
            releaseCapture(capture);
            const message = error.name === 'NotAllowedError' ? 'Permita o acesso ao microfone no navegador ou anexe um arquivo de áudio.'
                : 'Não foi possível usar o microfone. Confira o dispositivo ou anexe um arquivo de áudio.';
            report(thread, message);
            changed();
            button.focus({ preventScroll: true });
        }
    }

    button.addEventListener('click', () => { void start(); });
    finish.addEventListener('click', () => {
        if (!session) return;
        if (document.activeElement === finish) discard.focus({ preventScroll: true });
        end(session, 'attach');
    });
    transcribe.addEventListener('click', () => {
        if (!session) return;
        form.querySelector('[data-chat-input]').focus({ preventScroll: true });
        end(session, 'transcribe');
    });
    discard.addEventListener('click', () => {
        if (session) end(session, 'discard');
        changed();
        button.focus({ preventScroll: true });
    });
    picker.addEventListener('change', () => {
        if (pickerThread === getThread() && canAttach(pickerThread)) addFiles(pickerThread, [...picker.files]);
        picker.value = '';
        pickerThread = null;
    });
    window.addEventListener('pagehide', () => { if (session) end(session, 'discard'); });
    document.addEventListener('visibilitychange', () => { if (document.hidden && session?.recorder) leave(); });
    return { sync, leave, active: (thread) => Boolean(session && session.thread === thread) };
}

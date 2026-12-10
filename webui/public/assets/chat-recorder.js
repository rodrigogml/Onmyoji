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

export function bindChatRecorder(form, { getThread, canAttach, addFiles, captureLimit, changed, report }) {
    const button = form.querySelector('[data-chat-record]');
    const bar = form.querySelector('[data-chat-recording]');
    const label = bar.querySelector('[data-chat-recording-label]');
    const clock = bar.querySelector('[data-chat-recording-time]');
    const finish = bar.querySelector('[data-chat-recording-finish]');
    const discard = bar.querySelector('[data-chat-recording-discard]');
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
        if (!active) return;
        const recording = session.recorder?.state === 'recording';
        const status = recording ? 'Gravando' : session.recorder ? 'Preparando áudio…' : 'Aguardando microfone…';
        if (label.textContent !== status) label.textContent = status;
        clock.hidden = !recording;
        finish.hidden = !recording;
        if (recording) clock.textContent = elapsed(session.started);
    }

    function end(capture, keep) {
        capture.keep = keep;
        capture.finishing = true;
        clearInterval(capture.timer);
        if (capture.recorder && capture.recorder.state !== 'inactive') capture.recorder.stop();
        release(capture.stream);
        if (!capture.recorder || !keep) {
            if (session === capture) session = null;
        }
        render();
    }

    function leave() {
        if (!session || session.finishing) return;
        end(session, Boolean(session.recorder && canAttach(session.thread)));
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
        const capture = { thread, keep: true, parts: [], bytes: 0 };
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
                if (!capture.keep || !data.size) return;
                capture.parts.push(data);
                capture.bytes += data.size;
                if (capture.bytes >= limits.bytes * 0.97 && recorder.state === 'recording') end(capture, true);
            });
            recorder.addEventListener('error', () => {
                if (capture !== session) return;
                end(capture, false);
                report(thread, 'A gravação foi interrompida. Tente gravar novamente.');
                changed();
            });
            recorder.addEventListener('stop', () => {
                release(stream);
                clearInterval(capture.timer);
                if (capture !== session) return;
                session = null;
                if (capture.keep && canAttach(thread)) {
                    if (capture.bytes) {
                        const now = new Date();
                        const day = now.toLocaleDateString('pt-BR').replaceAll('/', '-');
                        const time = now.toLocaleTimeString('pt-BR', { hour12: false }).replaceAll(':', '-');
                        const file = new File(capture.parts, `Voz ${day} ${time}.${format[1]}`, { type: recorder.mimeType });
                        addFiles(thread, [file], [file]);
                    } else report(thread, 'A gravação ficou vazia. Tente gravar novamente.');
                }
                changed();
                if (thread === getThread() && bar.contains(document.activeElement)) button.focus({ preventScroll: true });
            }, { once: true });
            recorder.start(500);
            capture.started = performance.now();
            capture.timer = setInterval(() => {
                clock.textContent = elapsed(capture.started);
                if (limits.seconds && performance.now() - capture.started >= limits.seconds * 1000 - 500) {
                    end(capture, true);
                }
            }, 250);
            render();
            finish.focus({ preventScroll: true });
        } catch (error) {
            if (capture !== session) return;
            session = null;
            release(capture.stream);
            const message = error.name === 'NotAllowedError' ? 'Permita o acesso ao microfone no navegador ou anexe um arquivo de áudio.'
                : 'Não foi possível usar o microfone. Confira o dispositivo ou anexe um arquivo de áudio.';
            report(thread, message);
            changed();
            button.focus({ preventScroll: true });
        }
    }

    button.addEventListener('click', () => { void start(); });
    finish.addEventListener('click', () => { if (session) end(session, true); });
    discard.addEventListener('click', () => {
        if (session) end(session, false);
        changed();
        button.focus({ preventScroll: true });
    });
    picker.addEventListener('change', () => {
        if (pickerThread === getThread() && canAttach(pickerThread)) addFiles(pickerThread, [...picker.files]);
        picker.value = '';
        pickerThread = null;
    });
    window.addEventListener('pagehide', () => { if (session) end(session, false); });
    document.addEventListener('visibilitychange', () => { if (document.hidden && session?.recorder) leave(); });
    return { sync, leave, active: (thread) => Boolean(session && session.thread === thread) };
}

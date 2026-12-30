export function narratedAttachment(message) {
    if (message.voice_state === 'ready') {
        // O sintetizador registra o áudio depois dos demais anexos da resposta.
        return message.attachments?.findLast(file => file.media_type.startsWith('audio/'));
    }
    return undefined;
}

export function bindReplyAudio(player, retry) {
    const controls = player.querySelector('[data-chat-reply-audio-controls]');
    const toggle = player.querySelector('[data-chat-reply-audio-toggle]');
    const playIcon = player.querySelector('[data-chat-reply-audio-play]');
    const pauseIcon = player.querySelector('[data-chat-reply-audio-pause]');
    const seek = player.querySelector('[data-chat-reply-audio-seek]');
    const time = player.querySelector('[data-chat-reply-audio-time]');
    const rate = player.querySelector('[data-chat-reply-audio-rate]');
    const download = player.querySelector('[data-chat-reply-audio-download]');
    const feedback = player.querySelector('[data-chat-reply-audio-feedback]');
    const status = player.querySelector('[data-chat-reply-audio-status]');
    const spinner = player.querySelector('[data-chat-reply-audio-spinner]');
    const settings = player.querySelector('[data-chat-reply-audio-settings]');
    const retryButton = player.querySelector('[data-chat-reply-audio-retry]');
    const excerpt = player.querySelector('[data-chat-reply-audio-excerpt]');
    const audio = document.createElement('audio');
    audio.hidden = true;
    audio.preload = 'metadata';
    let source;

    function notice(text, { loading = false, retryable = false, configurable = false } = {}) {
        player.hidden = false;
        if (status.textContent !== text) status.textContent = text;
        feedback.hidden = !text;
        spinner.hidden = !loading;
        settings.hidden = !configurable;
        retryButton.hidden = !retryable;
    }

    function formatTime(value) {
        const seconds = Math.floor(value);
        return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    }

    function updateTime() {
        const duration = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
        const elapsed = formatTime(audio.currentTime);
        const total = duration ? formatTime(duration) : '—';
        time.textContent = `${elapsed} / ${total}`;
        seek.disabled = !duration || Boolean(audio.error);
        seek.max = String(duration);
        seek.value = String(audio.currentTime);
        seek.setAttribute('aria-valuetext', `${elapsed} de ${total}`);
    }

    function updateToggle() {
        const paused = audio.paused || audio.ended;
        playIcon.hidden = !paused;
        pauseIcon.hidden = paused;
        toggle.title = paused ? 'Reproduzir' : 'Pausar';
        toggle.setAttribute('aria-label', toggle.title);
    }

    function play() {
        if (audio.error) {
            notice('Carregando áudio…', { loading: true });
            audio.load();
        }
        return audio.play().catch(error => {
            updateToggle();
            if (!audio.error && error.name !== 'AbortError') notice('Toque em Reproduzir para ouvir.');
        });
    }

    function togglePlayback() {
        if (audio.paused || audio.ended) play();
        else audio.pause();
    }

    for (const event of ['timeupdate', 'durationchange', 'emptied']) audio.addEventListener(event, updateTime);
    for (const event of ['play', 'pause', 'ended']) audio.addEventListener(event, updateToggle);
    audio.addEventListener('loadedmetadata', () => {
        updateTime();
        if (status.textContent === 'Carregando áudio…') notice('');
    });
    audio.addEventListener('waiting', () => {
        if (!audio.paused) notice('Carregando áudio…', { loading: true });
    });
    audio.addEventListener('pause', () => {
        if (audio.readyState >= HTMLMediaElement.HAVE_METADATA && status.textContent === 'Carregando áudio…') notice('');
    });
    audio.addEventListener('playing', () => notice(''));
    audio.addEventListener('error', () => {
        updateTime();
        notice('Não foi possível carregar o áudio. Tente reproduzir novamente.');
    });

    toggle.addEventListener('click', togglePlayback);
    seek.addEventListener('input', () => {
        if (!seek.disabled) {
            audio.currentTime = seek.valueAsNumber;
            updateTime();
        }
    });
    rate.addEventListener('change', () => { audio.playbackRate = Number(rate.value); });
    retryButton.addEventListener('click', retry);

    return {
        audio,
        get hasSource() { return Boolean(source); },
        setSource(file, href) {
            if (source === href) return;
            source = href;
            controls.hidden = false;
            excerpt.hidden = !file.name.startsWith('Trecho da resposta.');
            download.href = href.replace(/\?view=audio$/, '');
            download.download = file.name;
            notice('Carregando áudio…', { loading: true });
            audio.src = href;
            audio.playbackRate = Number(rate.value);
            if (!audio.parentNode) player.append(audio);
        },
        notice,
        play,
        toggle: togglePlayback,
    };
}

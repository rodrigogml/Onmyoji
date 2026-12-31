export function bindBrowserNavigation(dialog, send, message) {
    const bar = dialog.querySelector('.browser-navigation');
    if (!bar) return;
    const control = name => bar.querySelector(`[data-browser-nav="${name}"]`);
    const toggle = dialog.querySelector('[data-browser-nav-toggle]');
    const addressForm = bar.querySelector('[data-browser-nav-address]');
    const address = addressForm.elements.address;
    const history = bar.querySelector('.browser-nav-history');
    const search = bar.querySelector('.browser-nav-find');
    const query = search.elements.query;
    const output = bar.querySelector('[data-browser-nav-count]');
    const feedback = bar.querySelector('[data-browser-nav-feedback]');
    const reload = control('reload');
    const reloadIcon = reload.querySelector('[data-browser-nav-reload]');
    const stopIcon = reload.querySelector('[data-browser-nav-stop]');
    let remote;
    let controlling = false;
    let compact = false;
    let expanded = false;
    let dirty = false;
    let addressEdit = 0;
    let pending;
    let searchTimer;
    let searched = '';
    let remoteError;

    function tell(text = '') {
        feedback.textContent = text;
        feedback.hidden = !text;
    }

    function render() {
        const available = remote && 'address' in remote;
        const busy = Boolean(remote?.loading);
        bar.hidden = !remote || (compact && !expanded);
        toggle.hidden = !compact || !remote;
        toggle.setAttribute('aria-expanded', String(compact && expanded));
        address.readOnly = !available || !controlling;
        if (!dirty && address.value !== (remote?.address || '')) address.value = remote?.address || '';
        address.title = remote?.trimmed ? 'Endereço exibido com partes ocultadas' : '';
        control('go').disabled = address.readOnly || busy || Boolean(pending) || !address.value.trim();
        for (const name of ['back', 'forward']) {
            control(name).disabled = !controlling || busy || Boolean(pending) || !remote?.[name]?.length;
        }
        control('copy').disabled = !remote?.address;
        control('history').disabled = control('back').disabled && control('forward').disabled;
        control('search').disabled = !available || !controlling || busy || Boolean(pending);
        reload.disabled = !controlling || !available || Boolean(pending) || (!busy && !remote.address);
        reloadIcon.hidden = busy;
        stopIcon.hidden = !busy;
        const reloadLabel = busy ? 'Parar carregamento' : 'Recarregar';
        reload.title = reloadLabel;
        reload.setAttribute('aria-label', reloadLabel);
        if (control('history').disabled) closeHistory();
        renderFind();
    }

    function closeHistory(restoreFocus = false) {
        if (history.hidden) return false;
        history.hidden = true;
        history.replaceChildren();
        control('history').setAttribute('aria-expanded', 'false');
        if (restoreFocus) control('history').focus({ preventScroll: true });
        return true;
    }

    function openHistory(direction) {
        closeHistory();
        for (const name of (direction ? [direction] : ['back', 'forward'])) {
            const entries = remote?.[name];
            if (!entries?.length) continue;
            const heading = document.createElement('p');
            heading.textContent = name === 'back' ? 'Páginas anteriores' : 'Páginas seguintes';
            history.append(heading);
            for (const entry of entries) {
                const button = document.createElement('button');
                button.type = 'button';
                button.textContent = entry.address;
                button.title = entry.address;
                button.addEventListener('click', () => {
                    closeHistory(true);
                    void go('history', { entry: entry.id });
                });
                history.append(button);
            }
        }
        history.hidden = !history.childElementCount;
        control('history').setAttribute('aria-expanded', String(!history.hidden));
        history.querySelector('button')?.focus({ preventScroll: true });
    }

    async function go(command, fields = {}) {
        if (pending || !controlling) return;
        if (command !== 'stop') clearFind(false, false);
        const request = { action: 'navigate', command, ...fields };
        const submittedEdit = addressEdit;
        pending = request;
        tell();
        render();
        const reply = await send(request);
        if (pending !== request) return;
        pending = undefined;
        if (reply && command !== 'stop' && submittedEdit === addressEdit) {
            dirty = false;
            if (command === 'go') address.blur();
        }
        render();
    }

    function clearFind(restoreFocus = false, notify = true) {
        if (search.hidden) return false;
        search.hidden = true;
        query.value = '';
        searched = '';
        output.textContent = '';
        clearTimeout(searchTimer);
        control('search').setAttribute('aria-expanded', 'false');
        if (notify && controlling) void send({ action: 'find', command: 'clear' });
        if (restoreFocus) control('search').focus({ preventScroll: true });
        return true;
    }

    function renderFind() {
        control('previous').disabled = !query.value.trim() || Boolean(remote?.loading);
        control('next').disabled = control('previous').disabled;
    }

    async function find(direction) {
        clearTimeout(searchTimer);
        if (search.hidden || !controlling || remote?.loading) return;
        const term = query.value.trim();
        const previous = searched;
        searched = term;
        const operation = !term ? { command: 'clear' }
            : term === previous && direction ? { command: direction } : { query: term };
        const result = await send({ action: 'find', ...operation });
        if (search.hidden || term !== query.value.trim()) return;
        if (!term) output.textContent = '';
        else if (result?.find) {
            const { index, total } = result.find;
            output.textContent = total ? `${index}/${total === 1000 ? '1000+' : total}` : '0 resultados';
        } else searched = '';
    }

    function sync(info, hasControl) {
        if (info && remote?.document !== info.document) {
            clearFind(false, false);
            closeHistory();
        }
        if (info) remote = info;
        if (info?.error !== undefined && remoteError !== info.error) {
            remoteError = info.error;
            tell(remoteError ? message(remoteError) : '');
        }
        if (controlling && !hasControl) {
            dirty = false;
            pending = undefined;
            clearFind(false, false);
            closeHistory();
        }
        controlling = hasControl;
        render();
    }

    address.addEventListener('input', () => {
        dirty = true;
        ++addressEdit;
        render();
    });
    address.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape' || !dirty) return;
        event.preventDefault();
        event.stopPropagation();
        dirty = false;
        render();
    });
    addressForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (control('go').disabled) return;
        const typed = address.value.trim();
        const url = /^[a-z][a-z0-9+.-]*:/i.test(typed) && !/^[^/]+:\d+(?:[/?#]|$)/.test(typed) ? typed : `https://${typed}`;
        void go('go', { url });
    });
    reload.addEventListener('click', () => void go(remote?.loading ? 'stop' : 'reload'));
    control('copy').addEventListener('click', async () => {
        if (!remote?.address) return;
        try {
            await navigator.clipboard.writeText(remote.address);
            tell(remote.trimmed ? 'Endereço com partes ocultadas copiado.' : 'Endereço copiado.');
        } catch {
            tell('Não foi possível copiar o endereço.');
        }
    });
    control('history').addEventListener('click', () => {
        if (!closeHistory()) openHistory();
    });
    control('search').addEventListener('click', () => {
        if (clearFind(true)) return;
        closeHistory();
        search.hidden = false;
        control('search').setAttribute('aria-expanded', 'true');
        query.focus({ preventScroll: true });
        renderFind();
    });
    control('end-search').addEventListener('click', () => clearFind(true));
    bar.addEventListener('keydown', event => {
        if (event.key === 'Escape' && (closeHistory(true) || clearFind(true))) {
            event.preventDefault();
            event.stopPropagation();
        }
    });
    query.addEventListener('input', () => {
        clearTimeout(searchTimer);
        renderFind();
        searchTimer = setTimeout(() => void find(), 250);
    });
    control('previous').addEventListener('click', () => void find('previous'));
    search.addEventListener('submit', (event) => {
        event.preventDefault();
        void find('next');
    });

    for (const name of ['back', 'forward']) {
        const button = control(name);
        let timer;
        let held = false;
        const cancel = () => clearTimeout(timer);
        button.addEventListener('pointerdown', event => {
            if (event.button !== 0 || button.disabled) return;
            held = false;
            timer = setTimeout(() => {
                held = true;
                openHistory(name);
            }, 500);
        });
        for (const event of ['pointerup', 'pointerleave', 'pointercancel']) button.addEventListener(event, cancel);
        button.addEventListener('contextmenu', event => {
            if (button.disabled) return;
            event.preventDefault();
            cancel();
            held = true;
            openHistory(name);
        });
        button.addEventListener('click', event => {
            if (held && event.detail) { held = false; return; }
            held = false;
            void go(name);
        });
    }
    toggle.addEventListener('click', () => {
        expanded = !expanded;
        if (!expanded) {
            clearFind();
            closeHistory();
        }
        render();
    });

    return {
        sync,
        mode(floating) {
            compact = floating;
            expanded = false;
            closeHistory();
            if (floating) clearFind();
            render();
        },
        reset() {
            remote = remoteError = pending = undefined;
            dirty = false;
            controlling = false;
            clearFind(false, false);
            closeHistory();
            tell();
            render();
        },
        error(code) { tell(message(code)); },
        dismiss() { return closeHistory(true) || clearFind(true); },
    };
}

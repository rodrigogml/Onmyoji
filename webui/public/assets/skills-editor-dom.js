export function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

export function button(label, onClick, { primary = false, className = '' } = {}) {
    const node = element('button', `${primary ? 'primary-button' : 'skills-tool-button'} ${className}`.trim(), label);
    node.type = 'button';
    if (onClick) node.addEventListener('click', onClick);
    return node;
}

function followVisualViewport(modal, content) {
    const viewport = window.visualViewport;
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    let frame = 0;

    function update() {
        frame = 0;
        if (!modal.open) return;
        const height = viewport?.height || window.innerHeight;
        const width = viewport?.width || window.innerWidth;
        modal.style.setProperty('--skills-dialog-viewport-height', height + 'px');
        modal.style.setProperty('--skills-dialog-viewport-width', width + 'px');
        modal.style.setProperty('--skills-dialog-center-y', ((viewport?.offsetTop ?? 0) + height / 2) + 'px');
        modal.style.setProperty('--skills-dialog-center-x', ((viewport?.offsetLeft ?? 0) + width / 2) + 'px');
        const short = height < 176;
        modal.toggleAttribute('data-skills-short-viewport', short);

        const field = document.activeElement;
        if (!field || !content.contains(field) || !field.matches('input, textarea')) return;
        const scroller = short ? modal : content;
        const area = scroller.getBoundingClientRect();
        const bounds = field.getBoundingClientRect();
        const top = area.top + 6;
        const bottom = area.bottom - 6;
        if (bounds.top < top || bounds.height > bottom - top) {
            scroller.scrollTop += bounds.top - top;
        } else if (bounds.bottom > bottom) {
            scroller.scrollTop += bounds.bottom - bottom;
        }
    }

    function schedule() {
        if (!frame) frame = requestAnimationFrame(update);
    }

    viewport?.addEventListener('resize', schedule, options);
    viewport?.addEventListener('scroll', schedule, options);
    window.addEventListener('resize', schedule, options);
    modal.addEventListener('focusin', schedule, options);
    update();
    return () => {
        listeners.abort();
        cancelAnimationFrame(frame);
    };
}

export function dialog(root, { title, description, controls = [], confirm, danger = false, body, keyboardAware = false,
    discard = false, confirmDisabled = false }) {
    const modal = element('dialog', 'skills-editor-dialog');
    if (discard) modal.setAttribute('role', 'alertdialog');
    const opener = document.activeElement;
    const form = element('form', 'skills-dialog-body');
    form.method = 'dialog';
    const content = keyboardAware ? element('div') : form;
    if (keyboardAware) {
        modal.classList.add('skills-keyboard-dialog');
        content.setAttribute('data-skills-dialog-scroll', '');
        form.append(content);
    }
    const heading = element('h3', '', title);
    heading.id = `${root.id || 'skills-editor'}-dialog-heading`;
    modal.setAttribute('aria-labelledby', heading.id);
    content.append(heading);
    if (description) {
        const detail = element('p', '', description);
        detail.id = `${heading.id}-description`;
        modal.setAttribute('aria-describedby', detail.id);
        content.append(detail);
    }
    if (body) content.append(body);
    for (const { name, label, value = '', type = 'text' } of controls) {
        const field = element('label', 'form-field', label);
        const input = element(type === 'textarea' ? 'textarea' : 'input');
        input.name = name;
        if (type === 'textarea') input.rows = 4;
        else input.type = type;
        input.value = value;
        input.required = true;
        field.append(input);
        content.append(field);
    }
    const footer = element('div', 'skills-dialog-footer');
    let finish;
    const cancel = button(confirm ? 'Cancelar' : 'Fechar', () => finish(null));
    footer.append(cancel);
    if (discard) footer.append(button('Descartar', () => finish('discard'), { className: 'skills-danger-button' }));
    if (confirm) {
        const ok = button(confirm, null, { primary: true, className: danger ? 'skills-danger-button' : '' });
        ok.type = 'submit';
        ok.disabled = confirmDisabled;
        if (danger || discard) cancel.autofocus = true;
        footer.append(ok);
    }
    form.append(footer);
    modal.append(form);
    root.append(modal);
    return new Promise((resolve) => {
        let stopFollowing;
        let settled = false;
        const settle = (value) => {
            if (settled) return;
            settled = true;
            stopFollowing?.();
            modal.remove();
            if (opener?.isConnected) opener.focus({ preventScroll: true });
            resolve(value);
        };
        finish = (value) => {
            modal.close();
            settle(value);
        };
        form.addEventListener('submit', (event) => {
            event.preventDefault();
            if (confirm && !confirmDisabled) finish(Object.fromEntries(new FormData(form)));
        });
        modal.addEventListener('close', () => settle(null), { once: true });
        modal.showModal();
        if (keyboardAware) stopFollowing = followVisualViewport(modal, content);
    });
}

export function fileComparison(before, after, leftTitle, rightTitle) {
    const box = element('div', 'skills-file-comparison');
    for (const [title, text] of [[leftTitle, before], [rightTitle, after]]) {
        const pane = element('section');
        const code = element('pre', '', text);
        code.tabIndex = 0;
        code.setAttribute('aria-label', title);
        pane.append(element('h4', '', title), code);
        box.append(pane);
    }
    return box;
}

export function parentPath(path) {
    return path.slice(0, Math.max(0, path.lastIndexOf('/')));
}

export function leafName(path) {
    return path.slice(path.lastIndexOf('/') + 1);
}

export function normalizeLink(path, input) {
    let source = input.trim().replace(/^<|>$/g, '').replace(/\\([()[\]<>])/g, '$1');
    if (/^https?:\/\//i.test(source)) {
        try {
            const url = new URL(source);
            if (url.hostname) return { external: url.href };
        } catch { return null; }
    }
    if (!source || /^(?:\/|\\|[\w+.-]+:)/.test(source)) return null;
    const hash = source.indexOf('#');
    let anchor = '';
    if (hash >= 0) {
        anchor = source.slice(hash + 1);
        source = source.slice(0, hash);
    }
    try {
        anchor = decodeURIComponent(anchor);
        if (!source) return { path, anchor };
        const result = parentPath(path).split('/').filter(Boolean);
        for (const raw of source.split('/')) {
            const segment = decodeURIComponent(raw);
            if (!segment || segment === '.') continue;
            if (segment === '..') {
                if (result.length === 0) return null;
                result.pop();
            } else {
                if (/[\/\\\u0000-\u001f]/u.test(segment)) return null;
                result.push(segment);
            }
        }
        return { path: result.join('/'), anchor };
    } catch { return null; }
}

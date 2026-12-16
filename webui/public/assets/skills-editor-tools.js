import { button, dialog, element } from './skills-editor-dom.js';
import { alertLabels, formatFileSelection } from './skills-markdown.js';

const svgNamespace = 'http://www.w3.org/2000/svg';
const outlines = {
    'arrow-left': 'M20 12H4m6-6-6 6 6 6',
    'arrow-right': 'M4 12h16m-6-6 6 6-6 6',
    'chevron-down': 'm6 9 6 6 6-6',
    'chevron-up': 'm6 15 6-6 6 6',
    'more-vertical': 'M12 5.5h.01M12 12h.01m-.01 6.5h.01',
    check: 'm5 12 4 4L19 6',
    save: 'M5 3.5h11l4.5 4.5v11.5a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1ZM7 3.5v6h10V4.5m0 16v-7H7v7',
    download: 'M12 3.5v11m-4-4 4 4 4-4m-11.5 5v4a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4',
    upload: 'M12 15V4m-4 4 4-4 4 4m-11.5 7.5v4a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4',
    move: 'M4 12h16m-4-4 4 4-4 4M8 8l-4 4 4 4',
    trash: 'M4.5 7h15M9 7V4h6v3M6.5 7l1 13h9l1-13m-7 3.5v6m3-6v6',
    file: 'M6 3.5h8l4 4v13H6V3.5Zm8 0v5h4M9 12h6m-6 4h6',
    'file-plus': 'M6 3.5h8l4 4v13H6V3.5Zm8 0v5h4M12 11v6m-3-3h6',
    folder: 'M3.5 6A1.5 1.5 0 0 1 5 4.5h5l2 2h7A1.5 1.5 0 0 1 20.5 8v10A1.5 1.5 0 0 1 19 19.5H5A1.5 1.5 0 0 1 3.5 18Z',
    'folder-plus': 'M3.5 6A1.5 1.5 0 0 1 5 4.5h5l2 2h7A1.5 1.5 0 0 1 20.5 8v10A1.5 1.5 0 0 1 19 19.5H5A1.5 1.5 0 0 1 3.5 18ZM12 10.5v6m-3-3h6',
    refresh: 'M20 11a8 8 0 0 0-13.6-5.4L4 8m0-4v4h4m-4 5a8 8 0 0 0 13.6 5.4L20 16m0 4v-4h-4',
    plus: 'M12 5v14M5 12h14',
    search: 'M16.3 10.6a5.7 5.7 0 1 1-11.4 0 5.7 5.7 0 0 1 11.4 0Zm-1.5 4.2 4.7 4.7',
    markdown: 'M3.5 6h17v12h-17zM7 14.3v-5l2.5 2.5L12 9.3v5m5-5v5m-2-2 2 2 2-2',
    code: 'm8 7-5 5 5 5m8-10 5 5-5 5m-3-12-2 14',
    heading: 'M5 5v14m0-7h10m0-7v14m4-10h2m-1-1v9',
    bold: 'M7 12V5h5a3.5 3.5 0 0 1 0 7H7Zm0 0h6a3.5 3.5 0 0 1 0 7H7v-7Z',
    italic: 'M10 5h8M6 19h8m1-14-6 14',
    underline: 'M6 4v7a6 6 0 0 0 12 0V4M4 21h16',
    details: 'M4 5h16v14H4zM4 10h16m-12 4 2 2 2-2',
    alert: 'M11 4 2.5 18.5A1 1 0 0 0 3.4 20h17.2a1 1 0 0 0 .9-1.5L13 4a1 1 0 0 0-2 0Zm1 5v4m0 3h.01',
    strike: 'M16 6.5A4.9 4.9 0 0 0 12.1 5C9.7 5 8 6.2 8 8c0 1.2.9 2.1 2 2.5M6 17.4c1.1 1.2 3 1.6 5.2 1.6 2.6 0 4.8-1.3 4.8-3.2 0-.8-.5-1.3-1.2-1.8M4 12h16',
    'inline-code': 'm8 8-4 4 4 4m8-8 4 4-4 4m-2-11-4 14',
    list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
    'list-ordered': 'M10 6h10m-10 6h10m-10 6h10M5 8V4L3.5 5M3.5 12a1.5 1.5 0 1 1 2.4 1.1L3.5 15h3M3.5 19h2.2l-1.3 1.2a1 1 0 1 1-.9 1.1',
    'list-checks': 'm3.5 6 1.5 1.5L8 4.5M11 6h9m-16.5 6L5 13.5l3-3M11 12h9m-16.5 6L5 19.5l3-3M11 18h9',
    quote: 'M10 5.5H4.5v7H9c0 2.5-1.5 4.5-4 6m15-13h-5.5v7H19c0 2.5-1.5 4.5-4 6',
    'code-block': 'M4 5h16v14H4zM9 9l-3 3 3 3m6-6 3 3-3 3m-2-7-2 8',
    table: 'M4 5h16v14H4zM4 10h16M4 14.5h16M9.3 10v9m5.4-9v9',
    link: 'm10 14 4-4m-6 6-1.2 1.2a3.5 3.5 0 1 1-5-5l4-4a3.5 3.5 0 0 1 5 0m5 0 1.4-1.4a3.5 3.5 0 1 1 5 5l-4 4a3.5 3.5 0 0 1-5 0',
    'link-actions': 'm8 15-1 1a3 3 0 0 1-4.3-4.3L7 7.5a3 3 0 0 1 4.3 0m.7 4.5 4-4m0 5 4.2-4.3a3 3 0 1 0-4.3-4.3l-1 1m-1 10.5h6m-3-3v6',
    image: 'M4 4h16v16H4zM4 17l4.5-4.5 2.5 2.5 4-5L20 16M9.5 8.4h.01',
};

export async function applyMarkdownAction(root, editor, command, isCurrent) {
    const selection = editor.state.selection.main;
    if (command === 'fence' || command === 'details') {
        const fence = command === 'fence';
        const result = await dialog(root, {
            title: fence ? 'Bloco de código' : 'Bloco recolhível', confirm: 'Inserir', keyboardAware: true,
            controls: [{ name: 'value', label: fence ? 'Linguagem (opcional)' : 'Título', value: fence ? '' : 'Detalhes',
                required: !fence, pattern: fence ? '[A-Za-z0-9_+#.\\-]{1,48}' : undefined, maxLength: fence ? 48 : 160 }],
        });
        if (result && isCurrent()) formatFileSelection(editor, command, result.value, selection);
    } else if (command === 'alert') {
        const field = element('label', 'form-field', 'Tipo de alerta');
        const select = element('select');
        select.name = 'kind';
        for (const [kind, label] of Object.entries(alertLabels)) select.add(new Option(label, kind));
        field.append(select);
        const result = await dialog(root, { title: 'Alerta', confirm: 'Inserir', body: field });
        if (result && isCurrent()) formatFileSelection(editor, command, result.kind, selection);
    } else formatFileSelection(editor, command);
}

export function askMarkdownLink(root, kind, label, url = '') {
    return dialog(root, {
        title: kind === 'image' ? 'Imagem Markdown' : 'Link Markdown',
        controls: [{ name: 'label', label: kind === 'image' ? 'Texto alternativo' : 'Texto do link', value: label },
            { name: 'url', label: 'Endereço ou caminho relativo', value: url }], confirm: 'Inserir',
    });
}

export function editorIcon(name) {
    const svg = document.createElementNS(svgNamespace, 'svg');
    for (const [name, value] of Object.entries({ width: '24', height: '24', viewBox: '0 0 24 24', fill: 'none',
        stroke: 'currentColor', 'stroke-width': '1.6', 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
        'aria-hidden': 'true', focusable: 'false', class: 'skills-editor-icon' })) svg.setAttribute(name, value);
    const path = document.createElementNS(svgNamespace, 'path');
    path.setAttribute('d', outlines[name] ?? outlines.file);
    svg.append(path);
    return svg;
}

export function withEditorIcon(control, icon, label, { visible = false, description = label, shortcuts } = {}) {
    control.classList.add('skills-editor-icon-action');
    if (visible) control.classList.add('skills-editor-labeled-action');
    control.title = description;
    control.setAttribute('aria-label', label);
    if (shortcuts) control.setAttribute('aria-keyshortcuts', shortcuts);
    control.replaceChildren(editorIcon(icon), element('span', 'skills-editor-action-label', label));
    return control;
}

export function blockStyleMenu(readLevel, applyLevel) {
    const wrapper = element('div', 'skills-block-style');
    const toggle = withEditorIcon(button('Estilo de bloco'), 'heading', 'Estilo de bloco');
    toggle.setAttribute('data-skills-block-style', '');
    toggle.setAttribute('aria-haspopup', 'menu');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.append(editorIcon('chevron-down'));
    const panel = element('div', 'skills-block-style-popover');
    panel.id = 'skills-block-style-options';
    panel.setAttribute('data-skills-block-style-options', '');
    panel.setAttribute('role', 'menu');
    panel.setAttribute('aria-label', 'Estilo de bloco');
    toggle.setAttribute('aria-controls', panel.id);
    const native = typeof panel.showPopover === 'function';
    if (native) {
        panel.setAttribute('popover', 'auto');
        toggle.setAttribute('popovertarget', panel.id);
    }
    else panel.hidden = true;
    let listeners;

    const options = Array.from({ length: 7 }, (_, level) => {
        const option = button(level ? `Título ${level}` : 'Parágrafo', () => {
            close();
            applyLevel(level);
        }, { className: 'skills-block-style-option' });
        option.setAttribute('role', 'menuitemradio');
        option.setAttribute('aria-checked', 'false');
        option.dataset.blockLevel = level;
        option.tabIndex = -1;
        return option;
    });
    panel.append(...options);
    wrapper.append(toggle, panel);

    function place() {
        const visual = window.visualViewport;
        const x = visual?.offsetLeft ?? 0;
        const y = visual?.offsetTop ?? 0;
        const width = visual?.width ?? window.innerWidth;
        const height = visual?.height ?? window.innerHeight;
        const trigger = toggle.getBoundingClientRect();
        const panelWidth = Math.min(208, width - 16);
        const left = Math.min(Math.max(trigger.left, x + 8), x + width - panelWidth - 8);
        const below = y + height - trigger.bottom - 12;
        const above = trigger.top - y - 12;
        const goesAbove = below < panel.scrollHeight && above > below;
        const panelHeight = Math.max(64, Math.min(height - 16, goesAbove ? above : below));
        const top = goesAbove ? trigger.top - Math.min(panelHeight, panel.scrollHeight) - 4 : trigger.bottom + 4;
        panel.style.setProperty('--skills-block-menu-left', `${left}px`);
        panel.style.setProperty('--skills-block-menu-top', `${Math.max(y + 8, Math.min(top, y + height - panelHeight - 8))}px`);
        panel.style.setProperty('--skills-block-menu-width', `${panelWidth}px`);
        panel.style.setProperty('--skills-block-menu-height', `${panelHeight}px`);
    }

    function clear() {
        toggle.setAttribute('aria-expanded', 'false');
        listeners?.abort();
        listeners = undefined;
    }

    function close(restoreFocus = false) {
        if (native && panel.matches(':popover-open')) panel.hidePopover();
        if (!native) panel.hidden = true;
        clear();
        if (restoreFocus) toggle.focus({ preventScroll: true });
    }

    function open(last = false) {
        if (listeners) return;
        const active = readLevel();
        for (const [level, option] of options.entries()) option.setAttribute('aria-checked', String(level === active));
        if (native) panel.showPopover({ source: toggle });
        else panel.hidden = false;
        toggle.setAttribute('aria-expanded', 'true');
        place();
        listeners = new AbortController();
        const settings = { signal: listeners.signal };
        const reposition = () => place();
        window.visualViewport?.addEventListener('resize', reposition, settings);
        window.visualViewport?.addEventListener('scroll', reposition, settings);
        window.addEventListener('resize', reposition, settings);
        window.addEventListener('scroll', reposition, { ...settings, capture: true });
        if (!native) document.addEventListener('pointerdown', (event) => {
            if (!wrapper.contains(event.target)) close();
        }, settings);
        options[last ? options.length - 1 : active]?.focus({ preventScroll: true });
    }

    toggle.addEventListener('click', (event) => {
        event.preventDefault();
        if (listeners) close(true);
        else open();
    });
    toggle.addEventListener('keydown', (event) => {
        if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
        event.preventDefault();
        open(event.key === 'ArrowUp');
    });
    panel.addEventListener('toggle', () => {
        if (native && !panel.matches(':popover-open')) clear();
    });
    panel.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' || event.key === 'Tab') {
            if (event.key === 'Escape') event.preventDefault();
            close(true);
            return;
        }
        const index = options.indexOf(document.activeElement);
        if ((event.key === 'Enter' || event.key === ' ') && index >= 0) {
            event.preventDefault();
            options[index].click();
            return;
        }
        const last = options.length - 1;
        const next = { ArrowUp: index > 0 ? index - 1 : last, ArrowDown: index < last ? index + 1 : 0, Home: 0, End: last }[event.key];
        if (next == null) return;
        event.preventDefault();
        options[next].focus();
    });
    return { element: wrapper, dispose: close };
}

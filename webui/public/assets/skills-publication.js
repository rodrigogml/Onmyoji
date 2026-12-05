const catalogUrl = '/?section=skills&api=catalog';
const publicationUrl = '/?section=skills&api=publication';

const queued = new Map();
const recorded = new Map();
const feedback = new Map();
let activeView;
let current;
let revision;
let processing = false;
let refreshRequested = false;

async function getData(url, options) {
    const response = await fetch(url, { cache: 'no-store', ...options });
    const reply = await response.json();
    if (!response.ok || !reply.ok) {
        throw new Error(reply.error?.message || reply.message?.text || 'Não foi possível confirmar a publicação.');
    }
    return reply.data;
}

function render() {
    for (const panel of activeView?.querySelectorAll('[data-skill-publication]') || []) {
        const id = panel.dataset.skillPublication;
        const state = recorded.get(id);
        const control = panel.querySelector('[data-skill-switch]');
        const status = panel.querySelector('[data-skill-status]');
        const retry = panel.querySelector('[data-skill-retry]');
        const pending = queued.get(id) ?? (current?.id === id ? current : null);
        const note = feedback.get(id);
        control.checked = pending?.enabled ?? state?.enabled ?? false;
        control.disabled = !state || (!state.canEnable && !control.checked);
        status.textContent = pending ? 'Salvando…' : note?.message
            ?? (control.checked ? 'Publicação habilitada' : 'Publicação desabilitada');
        status.toggleAttribute('data-error', !pending && Boolean(note?.failed));
        retry.hidden = Boolean(pending) || !note?.failed;
    }
}

async function readCatalogue() {
    const data = await getData(catalogUrl, { headers: { Accept: 'application/json' } });
    revision = data.revision;
    recorded.clear();
    for (const skill of data.skills) {
        recorded.set(skill.id, { enabled: skill.enabled, canEnable: skill.definitionAvailable });
        const note = feedback.get(skill.id);
        if (note && !note.failed && note.enabled !== skill.enabled) feedback.delete(skill.id);
    }
    return data;
}

function confirm(id, enabled) {
    const state = recorded.get(id);
    if (state) state.enabled = enabled;
    feedback.set(id, { enabled, message: 'Salvo para a próxima sincronização.' });
}

async function processQueue() {
    if (processing) return;
    processing = true;
    try {
        while (queued.size > 0 || refreshRequested) {
            if (!queued.size) {
                refreshRequested = false;
                try {
                    await readCatalogue();
                    render();
                } catch {
                    // A próxima gravação revalida a disponibilidade.
                }
                continue;
            }
            current = queued.values().next().value;
            const { id, enabled, csrf } = current;
            queued.delete(id);
            render();
            try {
                if (!revision) await readCatalogue();
                const saved = await getData(publicationUrl, {
                    method: 'POST',
                    headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
                    body: JSON.stringify({ skill: id, enabled, revision }),
                });
                revision = saved.revision;
                confirm(id, saved.enabled);
            } catch (error) {
                revision = null;
                try {
                    await readCatalogue();
                } catch {
                    // A próxima tentativa consulta o catálogo antes de gravar.
                }
                if (revision && recorded.get(id)?.enabled === enabled) {
                    confirm(id, enabled);
                } else {
                    feedback.set(id, {
                        enabled, failed: true,
                        message: error instanceof SyntaxError || error instanceof TypeError
                            ? 'Não foi possível confirmar a gravação. Confira a conexão e tente novamente.'
                            : error.message,
                    });
                }
            } finally {
                current = null;
                render();
            }
        }
    } finally {
        processing = false;
    }
}

export function mountSkillsPublication(root) {
    if (!root) return () => {};
    activeView = root;
    if (!processing && !queued.size) {
        if (revision !== root.dataset.revision) feedback.clear();
        revision = root.dataset.revision;
    }
    for (const panel of root.querySelectorAll('[data-skill-publication]')) {
        const id = panel.dataset.skillPublication;
        const input = panel.querySelector('[data-skill-switch]');
        if (!processing || !recorded.has(id)) recorded.set(id, { enabled: input.checked, canEnable: input.dataset.canEnable === '1' });
    }
    render();

    function enqueue(panel, enabled) {
        const id = panel.dataset.skillPublication;
        feedback.delete(id);
        queued.set(id, { id, enabled, csrf: root.dataset.csrf });
        render();
        void processQueue();
    }

    function change(event) {
        if (event.target.matches('[data-skill-switch]')) {
            enqueue(event.target.closest('[data-skill-publication]'), event.target.checked);
        }
    }

    function click(event) {
        const button = event.target.closest('[data-skill-retry]');
        if (!button) return;
        const panel = button.closest('[data-skill-publication]');
        const note = feedback.get(panel.dataset.skillPublication);
        if (note?.failed) {
            panel.querySelector('[data-skill-switch]').focus();
            enqueue(panel, note.enabled);
        }
    }

    function filesChanged() {
        refreshRequested = true;
        void processQueue();
    }

    root.addEventListener('change', change);
    root.addEventListener('click', click);
    window.addEventListener('skills:files-changed', filesChanged);
    return () => {
        root.removeEventListener('change', change);
        root.removeEventListener('click', click);
        window.removeEventListener('skills:files-changed', filesChanged);
        if (activeView === root) activeView = null;
    };
}

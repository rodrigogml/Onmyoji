const stylesheetPath = '/assets/skills-diff.css';
const loading = new WeakMap();

function stylesApplied(document) {
    return document.defaultView.getComputedStyle(document.documentElement)
        .getPropertyValue('--skills-diff-style').trim() === 'continuous';
}

function loadStyles(document) {
    const declared = [...document.querySelectorAll('link[rel~="stylesheet"][data-skills-diff-style][href]')].at(-1);
    const fallback = new URL(stylesheetPath, document.location.origin);
    const address = declared ? new URL(declared.href) : fallback;
    const url = address.origin === fallback.origin && address.pathname === stylesheetPath ? address : fallback;
    url.searchParams.set('reload', Date.now().toString(36));
    return new Promise((resolve, reject) => {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = url.href;
        link.setAttribute('data-skills-diff-style', '');

        function finish() {
            clearTimeout(timeout);
            if (stylesApplied(document)) {
                resolve();
            } else {
                link.remove();
                reject(new Error('Não foi possível carregar o estilo da comparação. Tente novamente.'));
            }
        }

        const timeout = setTimeout(finish, 6500);
        link.addEventListener('load', finish, { once: true });
        link.addEventListener('error', finish, { once: true });
        document.head.append(link);
    });
}

/** Aguarda a folha quando uma aba aberta carregou a tela antes da atualização. */
export async function ensureSkillsDiffStyle(parent) {
    const document = parent.ownerDocument;
    if (stylesApplied(document)) return;
    let pending = loading.get(document);
    if (!pending) {
        pending = loadStyles(document);
        loading.set(document, pending);
    }
    try {
        await pending;
    } finally {
        if (loading.get(document) === pending) loading.delete(document);
    }
}

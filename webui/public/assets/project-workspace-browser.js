export function bindProjectWorkspaceBrowser(dialog, trigger, { request, currentWorkspace, selectWorkspace }) {
    const find = (name) => dialog.querySelector(`[data-projects-browser-${name}]`);
    const roots = find('roots');
    const parent = find('parent');
    const folderName = find('name');
    const path = find('path');
    const loading = find('loading');
    const status = find('status');
    const list = find('list');
    const template = find('entry');
    const confirm = find('confirm');
    const more = find('more');
    let page;
    let pending;

    async function browse(workspace, after = null) {
        pending?.abort();
        const controller = new AbortController();
        const previousFocus = document.activeElement;
        pending = controller;
        loading.hidden = false;
        confirm.disabled = more.disabled = true;
        status.textContent = '';
        try {
            const result = await request('/api/projects/workspace/browse', {
                method: 'POST', body: { workspace, after }, signal: controller.signal,
            });
            if (controller.signal.aborted) return;
            page = result;
            folderName.textContent = result.name ?? 'Raízes do servidor';
            path.textContent = result.workspace && result.workspace !== result.name ? result.workspace : '';
            path.title = path.textContent;
            parent.disabled = result.workspace === null;
            const entries = result.directories.map(({ name, workspace: child }) => {
                const entry = template.content.firstElementChild.cloneNode(true);
                const button = entry.querySelector('button');
                button.querySelector('span').textContent = name;
                button.addEventListener('click', () => void browse(child));
                return entry;
            });
            if (after === null) list.replaceChildren(...entries);
            else list.append(...entries);
            more.hidden = result.after === null;
            if (!list.childElementCount) {
                status.textContent = result.workspace ? 'Esta pasta não tem subpastas acessíveis.' : 'Nenhuma raiz local acessível.';
            } else if (result.workspace && !result.selectable) {
                status.textContent = 'Navegue até uma pasta que o Gateway possa usar como diretório de trabalho.';
            }
            const nextFocus = entries[0]?.querySelector('button') || (result.selectable ? confirm : roots);
            confirm.disabled = !result.selectable;
            if (document.activeElement === previousFocus || document.activeElement === document.body) nextFocus.focus();
        } catch (error) {
            if (!controller.signal.aborted) status.textContent = error.message;
        } finally {
            if (!controller.signal.aborted) {
                pending = undefined;
                loading.hidden = true;
                confirm.disabled = !page?.selectable;
                more.disabled = false;
            }
        }
    }

    trigger.addEventListener('click', () => {
        page = undefined;
        folderName.textContent = '';
        path.textContent = '';
        path.removeAttribute('title');
        list.replaceChildren();
        parent.disabled = more.hidden = true;
        dialog.showModal();
        void browse(currentWorkspace());
    });
    roots.addEventListener('click', () => void browse(null));
    parent.addEventListener('click', () => { if (page?.workspace) void browse(page.parent); });
    more.addEventListener('click', () => { if (page?.after) void browse(page.workspace, page.after); });
    confirm.addEventListener('click', () => {
        if (!page?.selectable) return;
        selectWorkspace(page.workspace);
        dialog.close();
    });
    dialog.addEventListener('close', () => pending?.abort());
}

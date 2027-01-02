import { exportBlob, nativeAvailable, nativeCall, nativeReady } from './native-bridge.js';

const api = '/?section=android&api=android';

function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
}

async function downloadBackup(blob) {
    const name = 'android-identity.backup';
    if (await nativeReady() && nativeAvailable('downloads')) {
        await exportBlob(name, blob, 'application/octet-stream');
        return;
    }
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

function mountAdmin(root) {
    const field = key => root.querySelector('[data-android="' + key + '"]');
    const button = key => root.querySelector('button[data-action="' + key + '"]');
    const current = () => !disposed && root.isConnected;
    const dialog = field('confirm-dialog');
    let status, busy = false, dirty = false, timer, disposed = false;
    let proof, expiry;

    function discardProof(reason = '') {
        clearTimeout(expiry);
        proof = null;
        field('proof').hidden = true;
        field('link').removeAttribute('href');
        field('link').textContent = '';
        field('validation').textContent = reason;
    }

    function showProof(data) {
        const origin = status.settings.origin;
        const delay = data.expires_at * 1000 - Date.now();
        if (!origin.startsWith('https://') || new URL(origin).origin !== origin
            || !/^[0-9a-f]{48}$/.test(data.nonce) || data.url !== origin + '/.well-known/onmyoji-host-proof/' + data.nonce
            || !Number.isFinite(delay) || delay <= 0) {
            throw new Error('Confira o endereço salvo e gere outro link de validação.');
        }
        proof = data;
        field('link').textContent = proof.url;
        field('link').href = proof.url;
        field('proof').hidden = false;
        expiry = setTimeout(() => discardProof('O link expirou. Gere outro para validar.'), delay);
    }

    function message(text = '', failed = false) {
        field('message').textContent = text;
        field('message').hidden = !text;
        field('message').dataset.state = failed ? 'error' : '';
    }

    function controls() {
        const running = status?.job?.running === true;
        field('progress').hidden = !running && !busy;
        field('stage').parentElement.hidden = !busy && !running && !field('stage').textContent;
        button('status').disabled = busy;
        field('controls').disabled = !status || busy || running;
        if (!status) return;
        const selected = field('origin').value;
        const saved = selected && selected === status.settings.origin && status.hosts.includes(selected);
        const ready = status.environment.ready;
        field('migration').hidden = !selected || !status.published || status.published.origin === selected;
        button('probe').disabled = !saved || dirty;
        button('confirm').disabled = !saved || dirty || !proof;
        if (proof && (!saved || dirty || !proof.url.startsWith(selected + '/'))) discardProof();
        button('save').disabled = !selected;
        button('prepare').disabled = !field('licenses').checked;
        button('build').disabled = !saved || !ready || dirty || !!status.identityError;
        field('build-hint').textContent = !saved || dirty ? 'Selecione e salve um host verificado antes de compilar.'
            : !ready ? 'Prepare o ambiente de compilação.'
            : status.identityError ? 'Restaure a identidade de assinatura antes de compilar.'
            : status.settings.policy === 'publish' ? 'O APK será publicado automaticamente após a verificação.'
            : 'O APK gerado ficará disponível para revisão antes da publicação.';
    }

    function versionInfo(item) {
        return 'Versão ' + item.version + ' · ' + item.origin;
    }

    function render(data) {
        status = data;
        const { settings, hosts, environment, identity, job, published, candidate, history } = data;
        if (!dirty) {
            field('origin').replaceChildren(new Option(hosts.length ? 'Selecione o host do painel' : 'Cadastre e verifique um host', ''));
            hosts.forEach(host => field('origin').add(new Option(host, host)));
            field('origin').value = hosts.includes(settings.origin) ? settings.origin : '';
            field('policy').value = settings.policy || 'prepare';
        }
        field('published').textContent = published ? versionInfo(published) : 'Nenhum APK publicado nesta instância.';
        field('bundle').hidden = !published?.bundle;
        if (published?.bundle) field('bundle').download = published.bundle.file;
        field('outdated').hidden = !data.outdated;
        field('components').replaceChildren(...environment.components.map(item => {
            const row = document.createElement('li');
            const value = element('span', item.status);
            value.dataset.state = item.ready ? 'ready' : '';
            row.append(element('strong', item.name), value);
            return row;
        }));
        field('ready').hidden = !environment.ready;
        field('setup').hidden = environment.ready;
        field('stage').textContent = job.error || job.stage || '';
        field('stage').dataset.state = job.error ? 'error' : '';
        field('details').hidden = !job.log?.length;
        field('log').textContent = (job.log || []).join('\n');
        field('log').scrollTop = field('log').scrollHeight;

        field('identity').dataset.state = data.identityError ? 'error' : '';
        field('identity').textContent = identity
            ? identity.applicationId + '\nSHA-256 do certificado\n' + identity.certificateSha256
            : data.identityError || 'A primeira compilação cria a identidade. Se você já tem uma cópia de segurança, restaure-a antes de compilar.';
        field('backup').hidden = !identity;
        field('candidate').textContent = candidate ? versionInfo(candidate) : 'Nenhuma versão aguardando publicação.';
        field('review').hidden = !candidate;
        field('changes').textContent = candidate?.notes || '';
        field('digest').textContent = candidate ? 'SHA-256 do APK · ' + candidate.sha256 : '';

        field('history').replaceChildren(...history.map(item => {
            const row = document.createElement('li');
            const title = document.createElement('div');
            title.append(element('strong', item.version));
            const date = item.publishedAt ? new Date(item.publishedAt * 1000).toLocaleDateString('pt-BR') + ' · ' : '';
            title.append(element('small', date + 'Base ' + item.setupVersion));
            if (item.notes) {
                const details = document.createElement('details');
                details.append(element('summary', 'Notas da versão'), element('p', item.notes));
                title.append(details);
            }
            row.append(title);
            if (item.versionCode === published?.versionCode) {
                row.append(element('span', 'Publicada'));
            } else {
                const previous = element('button', 'Gerar revisão anterior');
                previous.type = 'button';
                previous.dataset.action = 'rollback';
                previous.dataset.code = item.versionCode;
                previous.className = 'primary-button secondary-button';
                previous.disabled = !environment.ready;
                previous.setAttribute('aria-label', 'Gerar revisão anterior de ' + item.version);
                row.append(previous);
            }
            return row;
        }));
        if (!history.length) field('history').append(element('li', 'Nenhuma publicação anterior.'));
    }

    async function run(action, fields = {}) {
        if (busy || !current()) return;
        clearTimeout(timer);
        busy = true;
        controls();
        const validation = action === 'probe' || action === 'confirm';
        if (action === 'probe') discardProof();
        if (validation) field('validation').textContent = 'Consultando o endereço…';
        else if (action !== 'status') message('Enviando solicitação…');
        try {
            const options = { cache: 'no-store', headers: { Accept: 'application/json' } };
            if (action !== 'status') {
                options.method = 'POST';
                options.headers['Content-Type'] = 'application/json';
                options.headers['X-CSRF-Token'] = root.dataset.csrf;
                options.body = JSON.stringify({ action, ...fields });
            }
            const response = await fetch(api, options);
            if (!current()) return;
            if (action === 'backup' && response.ok && response.headers.get('Content-Type') === 'application/octet-stream') {
                await downloadBackup(await response.blob());
                message();
                return;
            }
            const data = await response.json().catch(() => null);
            if (response.status === 401) throw new Error('Sessão expirada. Entre novamente no painel.');
            if (!response.ok || !data?.ok) throw new Error(data?.message || 'Não foi possível consultar o aplicativo.');
            if (action === 'probe') {
                showProof(data);
                field('validation').textContent = '';
                return;
            }
            if (action === 'confirm') discardProof('Acesso externo confirmado.');
            if (action === 'save') dirty = false;
            if (action === 'build') {
                field('notes').value = '';
                field('store').checked = false;
                field('bump').value = 'patch';
            }
            if (action === 'prepare') field('licenses').checked = false;
            render(data);
            const result = {
                save: 'Configurações salvas.', prepare: 'Preparação solicitada.', build: 'Compilação solicitada.',
                publish: 'Versão publicada.', rollback: 'Revisão anterior solicitada.', restore: 'Identidade restaurada.',
            };
            message(result[action]);
        } catch (error) {
            if (validation) field('validation').textContent = error.message;
            else message(error.message, true);
        } finally {
            busy = false;
            if (current()) {
                controls();
                if (status?.job?.running) timer = setTimeout(() => run('status'), 3000);
                if (!validation && action !== 'status' && !field('message').hidden) {
                    field('message').scrollIntoView({ block: 'nearest' });
                }
            }
        }
    }

    function confirm(question, accept) {
        field('question').textContent = question;
        dialog.returnValue = '';
        dialog.onclose = () => {
            dialog.onclose = null;
            if (dialog.returnValue === 'accept') accept();
        };
        dialog.showModal();
    }

    async function identity(action) {
        const backup = action === 'backup';
        const password = field(backup ? 'new-password' : 'password');
        if (!password.reportValidity()) return;
        const fields = { password: password.value };
        if (backup) {
            if (field('confirm').value !== fields.password) {
                field('confirm').setCustomValidity('As senhas devem ser iguais.');
                field('confirm').reportValidity();
                return;
            }
            field('confirm').value = '';
        } else {
            const file = field('file').files[0];
            if (!file || !file.size || file.size > 65536) throw new Error('Escolha uma cópia válida de até 64 KiB.');
            fields.backup = await file.text();
            field('file').value = '';
        }
        password.value = '';
        await run(action, fields);
    }

    field('confirm').addEventListener('input', () => field('confirm').setCustomValidity(''));
    field('copy').onclick = async () => {
        if (!proof) return;
        try {
            await navigator.clipboard.writeText(proof.url);
            field('validation').textContent = 'Link copiado.';
        } catch {
            field('validation').textContent = 'Selecione e copie o endereço exibido acima.';
        }
    };
    field('cancel').onclick = () => dialog.close();
    field('proceed').onclick = () => dialog.close('accept');
    root.addEventListener('change', event => {
        if (['origin', 'policy'].includes(event.target.dataset.android)) dirty = true;
        controls();
    });
    root.addEventListener('click', event => {
        const trigger = event.target.closest('button[data-action]');
        if (!trigger || busy) return;
        const action = trigger.dataset.action;
        switch (action) {
            case 'status': void run(action); break;
            case 'probe': void run(action); break;
            case 'confirm': if (proof) void run(action, { nonce: proof.nonce }); break;
            case 'save': {
                const fields = { origin: field('origin').value, policy: field('policy').value };
                if (fields.policy === 'publish' && status.settings.policy !== 'publish') {
                    confirm('Disponibilizar novas versões automaticamente, sem revisão manual?', () => run(action, fields));
                } else void run(action, fields);
                break;
            }
            case 'prepare': void run(action, { acceptLicenses: field('licenses').checked }); break;
            case 'build': {
                const fields = { bump: field('bump').value, notes: field('notes').value, store: field('store').checked };
                if (status.settings.policy === 'publish') {
                    confirm('Gerar e publicar automaticamente esta versão?', () => run(action, fields));
                } else void run(action, fields);
                break;
            }
            case 'publish': {
                const { version, versionCode } = status.candidate;
                confirm('Publicar a versão ' + version + ' para os aparelhos desta instância?', () => run(action, { versionCode }));
                break;
            }
            case 'rollback': {
                const versionCode = Number(trigger.dataset.code);
                confirm('Gerar uma revisão a partir desta versão do histórico?', () => run(action, { versionCode }));
                break;
            }
            case 'backup': case 'restore': {
                const submit = () => identity(action).catch(error => {
                    message(error.message, true);
                    field('message').scrollIntoView({ block: 'nearest' });
                });
                if (action === 'restore') confirm('Restaurar a identidade de assinatura desta cópia?', submit);
                else void submit();
                break;
            }
        }
    });
    void run('status');
    return () => { disposed = true; clearTimeout(timer); clearTimeout(expiry); };
}

let mounted, dispose;
function activate() {
    const root = document.querySelector('[data-android-admin], .android-applications');
    if (mounted === root) return;
    dispose?.();
    mounted = root;
    dispose = null;
    if (!root) return;
    if (root.hasAttribute('data-android-admin')) {
        dispose = mountAdmin(root);
        return;
    }
    const updates = root.querySelector('[data-android-updates]');
    nativeReady().then(() => { updates.hidden = !nativeAvailable('instanceUpdates'); });
    updates.onclick = async () => {
        const error = root.querySelector('[data-android-error]');
        error.hidden = true;
        try { await nativeCall('updates.settings'); }
        catch {
            error.textContent = 'Não foi possível abrir as configurações de atualização no aparelho.';
            error.hidden = false;
        }
    };
}
document.addEventListener('portal:section', activate);
activate();

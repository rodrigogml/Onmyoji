(() => {
    const editor = 'form[data-eccovox-editor]';
    const profileField = 'fields[voice_profile]';
    const requests = new WeakMap();

    function updateStaging(form) {
        const grant = form.querySelector('[data-eccovox-staging]');
        if (!grant) return;
        const name = form.elements.namedItem(profileField).value;
        const needed = JSON.parse(grant.dataset.eccovoxStaging).includes(name);
        const accept = form.elements.confirm_staging;
        grant.hidden = !needed;
        accept.checked = false;
        accept.disabled = !needed;
        accept.required = needed;
    }

    function setOptions(select, options, checked = false) {
        const selected = select.value;
        select.replaceChildren(new Option(select.dataset.eccovoxInherit, ''));
        for (const option of options) select.add(new Option(option.label, option.value));
        if (selected && !options.some(option => option.value === selected)) {
            select.add(new Option(selected + (checked ? ' (fora do catálogo)' : ''), selected));
        }
        select.value = selected;
    }

    document.addEventListener('input', ({target}) => {
        const form = target.form;
        if (!form?.matches(editor) || ![profileField, 'base_url', 'allow_private_network'].includes(target.name)) return;
        requests.get(form)?.abort();
        form.querySelector('[data-eccovox-capability-status]').textContent = '';
        for (const select of form.querySelectorAll('[data-eccovox-choice]')) setOptions(select, []);
        if (target.name === profileField) updateStaging(form);
    });

    document.addEventListener('click', async ({target}) => {
        const button = target.closest('[data-eccovox-capabilities]');
        if (!button?.form) return;
        const form = button.form;
        const status = form.querySelector('[data-eccovox-capability-status]');
        const body = new URLSearchParams({
            action: 'eccovox:capabilities', csrf: form.elements.csrf.value, revision: form.elements.revision.value,
        });
        if (form.dataset.eccovoxEditor === 'gateway') {
            const profile = form.elements.namedItem(profileField).value;
            if (!profile) {
                status.textContent = 'Selecione um perfil EccoVox ativo.';
                return;
            }
            body.set('source', 'gateway');
            body.set('name', profile);
        } else {
            if (!form.elements.base_url.reportValidity()) return;
            body.set('base_url', form.elements.base_url.value);
            body.set('allow_private_network', form.elements.allow_private_network.checked ? '1' : '0');
        }
        const controller = new AbortController();
        requests.set(form, controller);
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
        status.textContent = 'Consultando o runtime…';
        try {
            const response = await fetch(form.getAttribute('action'), {
                method: 'POST', headers: {'Accept': 'application/json'}, body, signal: controller.signal,
            });
            const result = await response.json();
            if (controller.signal.aborted || !form.isConnected) return;
            if (!response.ok || !result.eccovoxCapabilities) {
                status.textContent = result.message?.text || 'Não foi possível consultar o EccoVox.';
                return;
            }
            const capabilities = result.eccovoxCapabilities;
            for (const select of form.querySelectorAll('[data-eccovox-choice]')) {
                setOptions(select, capabilities[select.dataset.eccovoxChoice], true);
            }
            status.textContent = 'Síntese: ' + capabilities.tts + '. Transcrição: ' + capabilities.stt + '.';
        } catch {
            if (!controller.signal.aborted) status.textContent = 'Não foi possível consultar o EccoVox.';
        } finally {
            if (requests.get(form) === controller) {
                requests.delete(form);
                button.disabled = false;
                button.removeAttribute('aria-busy');
            }
        }
    });
})();

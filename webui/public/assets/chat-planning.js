function element(tag, text = '', className = '') {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = className;
    return node;
}

function questionField(question, index) {
    const group = element('fieldset');
    group.append(element('legend', question.question || question.header));
    const options = question.options ?? [];
    const choices = element('div', '', 'chat-block-choices');
    const radios = options.map((option) => {
        const field = element('input');
        field.type = 'radio';
        field.name = `planning-${index}`;
        field.value = option.label;
        const label = element('label', '', 'chat-block-choice');
        const caption = element('span');
        caption.append(element('strong', option.label));
        if (option.description) caption.append(element('span', option.description, 'chat-planning-option-description'));
        label.append(field, caption);
        choices.append(label);
        return field;
    });
    if (radios.length) group.append(choices);
    let free;
    if (question.isOther || !radios.length) {
        const label = element('label', radios.length ? 'Ou escreva sua resposta' : 'Sua resposta', 'chat-block-label');
        free = element(question.isSecret ? 'input' : 'textarea');
        if (question.isSecret) free.type = 'password';
        else free.rows = 2;
        free.maxLength = 4000;
        free.autocomplete = 'off';
        free.addEventListener('input', () => {
            free.setCustomValidity('');
            if (free.value.trim()) radios.forEach((radio) => { radio.checked = false; });
        });
        radios.forEach((radio) => radio.addEventListener('change', () => {
            free.value = '';
            free.setCustomValidity('');
        }));
        label.append(free);
        group.append(label);
    }
    return {
        group,
        read() {
            const value = radios.find((radio) => radio.checked)?.value || free?.value.trim();
            if (value) return value;
            if (free) {
                free.setCustomValidity('Responda a esta pergunta.');
                free.reportValidity();
            } else {
                radios[0].required = true;
                radios[0].reportValidity();
            }
            return null;
        },
    };
}

export function bindPlanningQuestions(panel, { answer, refresh, restoreFocus }) {
    const forms = new WeakMap();
    const announcement = element('p', '', 'chat-planning-announcement');
    announcement.setAttribute('role', 'status');
    panel.before(announcement);

    function buildForm(thread, pending) {
        const form = element('form', '', 'chat-block-form');
        const fields = pending.questions.map(questionField);
        const status = element('p', '', 'chat-block-status');
        status.setAttribute('role', 'status');
        const send = element('button', 'Enviar respostas');
        send.type = 'submit';
        form.append(element('p', 'O Codex precisa da sua resposta', 'chat-planning-heading'),
            ...fields.map(({ group }) => group), send, status);
        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (send.disabled) return;
            const results = [];
            for (const [index, field] of fields.entries()) {
                const value = field.read();
                if (value === null) return;
                results.push([pending.questions[index].id, { answers: [value] }]);
            }
            send.disabled = true;
            fields.forEach(({ group }) => { group.disabled = true; });
            status.textContent = 'Enviando…';
            try {
                await answer(thread, pending.id, Object.fromEntries(results));
                form.reset();
                status.textContent = 'Respostas enviadas.';
            } catch (error) {
                if (error.code === 'planning_question_stale') {
                    form.reset();
                    status.textContent = 'Essas perguntas já foram encerradas.';
                } else {
                    status.textContent = 'Não foi possível enviar as respostas. Tente novamente.';
                    send.disabled = false;
                    fields.forEach(({ group }) => { group.disabled = false; });
                }
            } finally {
                refresh(thread);
            }
        });
        return form;
    }

    return function sync(thread) {
        const pending = !thread?.record.archived && thread?.planningQuestions;
        const nextId = pending?.id;
        if (!nextId || !pending.questions?.length) {
            if (thread) forms.delete(thread);
            if (panel.contains(document.activeElement)) restoreFocus();
            if (!panel.hidden) {
                panel.replaceChildren();
                panel.hidden = true;
                announcement.textContent = '';
            }
            return;
        }
        let current = forms.get(thread);
        if (current?.id !== nextId) {
            current = { id: nextId, form: buildForm(thread, pending) };
            forms.set(thread, current);
        }
        if (panel.firstChild === current.form) return;
        panel.replaceChildren(current.form);
        panel.hidden = false;
        announcement.textContent = 'O Codex está aguardando respostas para continuar.';
    };
}

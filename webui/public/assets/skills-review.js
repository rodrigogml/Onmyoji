const changesPerPage = 25;
let dialogSequence = 0;

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(text, handler, className = "") {
    const node = element("button", text, "skills-review-button " + className);
    node.type = "button";
    node.addEventListener("click", handler);
    return node;
}

function lines(text) {
    return text.match(/[^\n\u0085\u2028\u2029]*(?:[\n\u0085\u2028\u2029]|$)/gu)?.filter(Boolean) || [];
}

function compose(originalLines, proposedLines, chunks, decisions) {
    const result = [];
    let cursor = 0;
    for (const chunk of chunks) {
        if (decisions[chunk.id] !== "accepted") continue;
        result.push(originalLines.slice(cursor, chunk.original_start - 1).join(""));
        result.push(proposedLines.slice(chunk.proposed_start - 1, chunk.proposed_end - 1).join(""));
        cursor = chunk.original_end - 1;
    }
    result.push(originalLines.slice(cursor).join(""));
    return result.join("");
}

function panel(label, text) {
    const section = element("section", undefined, "skills-review-source");
    const heading = element("h4", label);
    const content = element("pre", text || "(arquivo vazio)", "skills-review-full-text");
    content.tabIndex = 0;
    section.append(heading, content);
    return section;
}

function excerpt(label, documentLines, start, end, kind) {
    const section = element("section", undefined, "skills-review-source");
    const heading = element("h4", label);
    const content = element("ol", undefined, "skills-review-excerpt");
    const firstLine = Math.max(0, start - 3);
    const lastLine = Math.min(documentLines.length, end + 1);
    for (let index = firstLine; index < lastLine; index += 1) {
        const changed = index + 1 >= start && index + 1 < end;
        const row = element("li", undefined, changed ? "skills-review-line-" + kind : "");
        const marker = element("span", changed ? (kind === "removed" ? "−" : "+") : " ");
        marker.setAttribute("aria-hidden", "true");
        const line = documentLines[index];
        const ending = /[\n\u0085\u2028\u2029]$/u;
        const lineText = line.replace(ending, "");
        const code = element("code", lineText || " ");
        if (changed && !ending.test(line)) {
            code.append(element("small", "Sem quebra de linha no fim", "skills-review-line-note"));
        }
        row.append(marker, element("span", String(index + 1)), code);
        content.append(row);
    }
    section.append(heading, content);
    return section;
}

export function mountReview({root, request, onChange = () => {}, notify = () => {}}) {
    let target = null;
    let view = null;
    let decisions = {};
    let originalLines = [];
    let proposalLines = [];
    let manualResult = null;
    let page = 0;
    let busy = false;
    let failure = "";
    let closed = false;
    let dialog = null;

    root.classList.add("skills-review");
    root.setAttribute("role", "region");
    root.setAttribute("aria-label", "Revisão de proposta");

    function parameters(extra) {
        const ids = view ? {reviewId: view.review_id, revision: view.revision} : {};
        return {...target, ...ids, ...extra};
    }

    function composed() {
        return compose(originalLines, proposalLines, view?.chunks || [], decisions);
    }

    function result() {
        return manualResult ?? composed();
    }

    function isDirty() {
        return Boolean(view?.chunks && (
            view.chunks.some(chunk => decisions[chunk.id] !== chunk.decision) || result() !== view.result
        ));
    }

    function adopt(next) {
        view = next;
        originalLines = lines(view.original || "");
        proposalLines = lines(view.proposed || "");
        decisions = Object.fromEntries((view.chunks || []).map(chunk => [chunk.id, chunk.decision]));
        manualResult = view.chunks && view.result !== composed() ? view.result : null;
    }

    function render() {
        if (closed) return;
        const contents = element("div", undefined, "skills-review-content");
        const header = element("header", undefined, "skills-review-header");
        const heading = element("h3", "Revisar proposta");
        heading.tabIndex = -1;
        header.append(heading, element("p", target ? target.proposal : "", "skills-review-path"));
        contents.append(header);
        if (failure) {
            const error = element("p", failure, "skills-review-error");
            error.setAttribute("role", "alert");
            contents.append(error);
        }
        if (!view) {
            if (!failure) {
                const loading = element("p", "Carregando comparação…");
                loading.setAttribute("role", "status");
                contents.append(loading);
            } else if (target) {
                contents.append(button("Tentar abrir revisão", () => open(target)));
            }
            root.replaceChildren(contents);
            return;
        }
        if (view.status === "applied") {
            renderReceipt(contents);
        } else if (view.chunks) {
            renderComparison(contents);
        }
        root.replaceChildren(contents);
        setBusyState();
    }

    function renderReceipt(container) {
        const receipt = view.receipt;
        const status = element("p", receipt.disposition === "discarded"
            ? (receipt.proposed_removed ? "Proposta descartada. O arquivo original foi mantido." : "O arquivo original foi mantido.")
            : "O resultado foi gravado no arquivo original.", "skills-review-message");
        status.setAttribute("role", "status");
        container.append(status);
        if (receipt.cleanup_warning) {
            const changed = receipt.cleanup_code === "proposal_changed";
            const warning = changed
                ? "A proposta mudou no disco e foi preservada."
                : "A proposta continua no disco. Sua remoção está pendente.";
            container.append(element("p", warning, "skills-review-warning"));
            const actions = element("div", undefined, "skills-review-actions");
            if (!changed) actions.append(button("Tentar remover proposta", () => perform(() => finalize("review-cleanup"))));
            actions.append(button("Revisar arquivo atual", restartReview));
            container.append(actions);
        }
    }

    function renderComparison(container) {
        const editing = view.status === "editing";
        const pending = Object.values(decisions).filter(value => value === "pending").length;
        const summary = element("p", editing
            ? `${view.chunks.length} ${view.chunks.length === 1 ? "alteração" : "alterações"} · ${pending} ${pending === 1 ? "pendente" : "pendentes"}`
            : "O original ou a proposta mudou no disco. Você pode copiar este rascunho ou iniciar uma nova revisão.",
        "skills-review-message");
        summary.setAttribute("role", "status");
        container.append(summary);

        const full = element("details", undefined, "skills-review-full");
        full.append(element("summary", "Ver documentos completos"));
        full.addEventListener("toggle", () => {
            if (!full.open || full.childElementCount > 1) return;
            const sides = element("div", undefined, "skills-review-sides");
            sides.append(panel("Original", view.original), panel("Proposta", view.proposed));
            full.append(sides);
        });
        container.append(full);

        if (view.chunks.length) {
            renderChanges(container, editing);
        } else {
            container.append(element("p", "Os dois documentos têm o mesmo texto.", "skills-review-message"));
        }
        renderResult(container, editing, pending);
    }

    function renderChanges(container, editing) {
        const count = Math.ceil(view.chunks.length / changesPerPage);
        const navigation = element("div", undefined, "skills-review-actions skills-review-pagination");
        if (count > 1) {
            const previous = button("Anterior", () => { page -= 1; render(); });
            const next = button("Próxima", () => { page += 1; render(); });
            previous.disabled = page === 0;
            next.disabled = page + 1 === count;
            navigation.append(previous, element("span", `Página ${page + 1} de ${count}`), next);
        }
        if (editing && manualResult === null) {
            const pending = view.chunks.some(chunk => decisions[chunk.id] === "pending");
            const accept = button("Aceitar pendentes", () => decideRemaining("accepted"));
            const reject = button("Rejeitar pendentes", () => decideRemaining("rejected"));
            accept.disabled = !pending;
            reject.disabled = !pending;
            navigation.append(accept, reject);
        }
        container.append(navigation);
        const list = element("div", undefined, "skills-review-changes");
        const labels = {insert: "Inclusão", delete: "Exclusão", replace: "Substituição"};
        const choices = {accepted: "Aceitar", rejected: "Rejeitar", pending: "Pendente"};
        const first = page * changesPerPage;
        for (const [index, chunk] of view.chunks.slice(first, first + changesPerPage).entries()) {
            const card = element("section", undefined, "skills-review-change");
            const header = element("header", undefined, "skills-review-change-header");
            const name = `Alteração ${first + index + 1} · ${labels[chunk.tag]}`;
            header.append(element("h4", name));
            const group = element("div", undefined, "skills-review-actions");
            group.setAttribute("role", "group");
            group.setAttribute("aria-label", name);
            for (const [choice, label] of Object.entries(choices)) {
                const control = button(label, () => {
                    decisions[chunk.id] = choice;
                    render();
                    root.querySelector(`[data-chunk="${chunk.id}"][data-choice="${choice}"]`)?.focus();
                });
                control.dataset.chunk = chunk.id;
                control.dataset.choice = choice;
                control.setAttribute("aria-pressed", String(decisions[chunk.id] === choice));
                control.disabled = !editing || manualResult !== null;
                group.append(control);
            }
            header.append(group);
            const sides = element("div", undefined, "skills-review-sides");
            sides.append(
                excerpt("Original", originalLines, chunk.original_start, chunk.original_end, "removed"),
                excerpt("Proposta", proposalLines, chunk.proposed_start, chunk.proposed_end, "added"),
            );
            card.append(header, sides);
            list.append(card);
        }
        container.append(list);
    }

    function decideRemaining(choice) {
        for (const chunk of view.chunks) {
            if (decisions[chunk.id] === "pending") decisions[chunk.id] = choice;
        }
        render();
    }

    function renderResult(container, editing, pending) {
        const section = element("section", undefined, "skills-review-result");
        const heading = element("h4", "Resultado da revisão");
        const input = element("textarea", undefined, "skills-review-result-input");
        input.rows = 10;
        input.setAttribute("aria-label", "Resultado da revisão");
        input.setAttribute("spellcheck", "false");
        input.value = result();
        input.readOnly = !editing || manualResult === null;
        input.addEventListener("input", () => {
            manualResult = input.value;
            updateDraftStatus();
        });
        section.append(heading, input);
        const tools = element("div", undefined, "skills-review-actions");
        tools.append(button("Baixar rascunho", downloadDraft));
        if (editing) {
            const adjust = manualResult === null
                ? button("Ajustar resultado manualmente", () => {
                    manualResult = result();
                    render();
                    root.querySelector(".skills-review-result-input")?.focus();
                })
                : button("Retomar escolhas por bloco", () => {
                    if (manualResult !== composed() && !window.confirm("Descartar os ajustes manuais e recompor pelo diff?")) return;
                    manualResult = null;
                    render();
                });
            if (manualResult === null) adjust.disabled = pending > 0;
            tools.append(adjust);
            if (manualResult !== null) {
                section.append(element("p", "Retome as escolhas por bloco para alterar as decisões.", "skills-review-message"));
            }
        }
        section.append(tools);
        const footer = element("div", undefined, "skills-review-actions skills-review-footer");
        if (editing) {
            const draft = element("span", undefined, "skills-review-draft-status");
            draft.setAttribute("role", "status");
            const save = button("Salvar revisão", () => perform(saveDraft));
            save.dataset.saveDraft = "true";
            const finalizeButton = button("Conferir e finalizar", () => perform(confirmApply), "skills-review-primary");
            finalizeButton.disabled = pending > 0;
            footer.append(draft, save, finalizeButton);
            footer.append(button("Descartar proposta", confirmDiscard, "skills-review-danger"));
            if (failure) footer.append(button("Atualizar revisão", refreshReview));
        } else {
            footer.append(button("Iniciar nova revisão", restartReview, "skills-review-primary"));
        }
        section.append(footer);
        container.append(section);
        syncDraftStatus(section);
    }

    function syncDraftStatus(container) {
        const draft = container.querySelector(".skills-review-draft-status");
        const save = container.querySelector("[data-save-draft]");
        if (draft) draft.textContent = isDirty() ? "Rascunho alterado" : "Rascunho salvo";
        if (save) save.disabled = !isDirty();
    }

    function updateDraftStatus() {
        syncDraftStatus(root);
    }

    function downloadDraft() {
        const blob = new Blob([result()], {type: "text/markdown;charset=utf-8"});
        const url = URL.createObjectURL(blob);
        const link = element("a");
        link.href = url;
        link.download = target.path.split("/").at(-1);
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 0);
    }

    function setBusyState() {
        root.setAttribute("aria-busy", String(busy));
        root.querySelectorAll("button, textarea").forEach(control => {
            if (busy && !control.disabled) {
                control.disabled = true;
                control.dataset.reviewBusy = "true";
            } else if (!busy && control.dataset.reviewBusy) {
                control.disabled = false;
                delete control.dataset.reviewBusy;
            }
        });
    }

    async function perform(operation) {
        if (busy || closed) return;
        busy = true;
        failure = "";
        setBusyState();
        try {
            await operation();
        } catch (error) {
            failure = error?.message || "Não foi possível concluir a operação. Seu rascunho foi preservado.";
        } finally {
            busy = false;
            render();
        }
    }

    async function saveDraft() {
        if (!isDirty()) return;
        const next = await request("review-save", parameters({decisions, manualResult}));
        if (closed) return;
        const keepManual = manualResult !== null;
        adopt(next);
        if (keepManual && manualResult === null) manualResult = next.result;
    }

    function refreshReview() {
        if (isDirty() && !window.confirm("Descartar as alterações locais e consultar a revisão salva?")) return;
        perform(async () => {
            const current = await request("review-status", parameters());
            if (!closed) adopt(current);
        });
    }

    function restartReview() {
        if (isDirty() && !window.confirm("Descartar as alterações locais e iniciar uma nova revisão?")) return;
        perform(async () => {
            const next = await request("review-open", parameters({restart: true}));
            if (!closed) {
                page = 0;
                adopt(next);
            }
        });
    }

    function renderFinalComparison(container, preview) {
        const resultLines = lines(view.result);
        const changes = element("div", undefined, "skills-review-changes");
        const pageSize = 8;
        let index = 0;
        const renderPage = () => {
            changes.replaceChildren();
            const navigation = element("div", undefined, "skills-review-actions skills-review-pagination");
            const count = Math.ceil(preview.chunks.length / pageSize);
            if (count > 1) {
                const previous = button("Anterior", () => { index -= 1; renderPage(); });
                const next = button("Próxima", () => { index += 1; renderPage(); });
                previous.disabled = index === 0;
                next.disabled = index + 1 === count;
                navigation.append(previous, element("span", `Página ${index + 1} de ${count}`), next);
                changes.append(navigation);
            }
            for (const chunk of preview.chunks.slice(index * pageSize, (index + 1) * pageSize)) {
                const sides = element("div", undefined, "skills-review-sides skills-review-change");
                sides.append(
                    excerpt("Original", originalLines, chunk.original_start, chunk.original_end, "removed"),
                    excerpt("Resultado", resultLines, chunk.proposed_start, chunk.proposed_end, "added"),
                );
                changes.append(sides);
            }
            if (!preview.chunks.length) changes.append(element("p", "O conteúdo do original será mantido."));
        };
        renderPage();
        const full = element("details", undefined, "skills-review-full");
        full.append(element("summary", "Ver textos completos"));
        full.addEventListener("toggle", () => {
            if (!full.open || full.childElementCount > 1) return;
            const sides = element("div", undefined, "skills-review-sides");
            sides.append(panel("Original", view.original), panel("Resultado que será gravado", view.result));
            full.append(sides);
        });
        container.append(changes, full);
    }

    function confirmDialog(title, copy, actionLabel, operation, preview) {
        dialog?.remove();
        const node = element("dialog", undefined, "skills-review-dialog");
        const heading = element("h3", title);
        const id = "skills-review-dialog-" + (++dialogSequence);
        heading.id = id;
        node.setAttribute("aria-labelledby", id);
        node.append(heading, element("p", copy));
        if (preview) renderFinalComparison(node, preview);
        const actions = element("div", undefined, "skills-review-actions");
        const cancel = button("Cancelar", () => node.close());
        const confirm = button(actionLabel, () => {
            node.close();
            perform(operation);
        }, preview ? "skills-review-primary" : "skills-review-danger");
        actions.append(cancel, confirm);
        node.append(actions);
        node.addEventListener("close", () => {
            node.remove();
            if (dialog === node) dialog = null;
            root.querySelector(".skills-review-header h3")?.focus();
        }, {once: true});
        document.body.append(node);
        dialog = node;
        node.showModal();
        cancel.focus();
    }

    async function confirmApply() {
        await saveDraft();
        if (closed || view.status !== "editing" || view.pending) return;
        const preview = await request("review-preview", parameters());
        if (closed) return;
        if (preview.revision !== view.revision || preview.result_hash !== view.result_hash) {
            throw new Error("O resultado mudou. Confira a revisão salva.");
        }
        const rejected = view.chunks.filter(chunk => chunk.decision === "rejected").length;
        const copy = rejected
            ? `O resultado conferido será gravado, ${rejected} ${rejected === 1 ? "alteração será descartada" : "alterações serão descartadas"} e o arquivo da proposta será removido.`
            : "O resultado conferido será gravado e o arquivo da proposta será removido.";
        confirmDialog("Finalizar proposta", copy, "Finalizar proposta", () => finalize("review-apply"), preview);
    }

    function confirmDiscard() {
        confirmDialog("Descartar proposta", "O arquivo da proposta será removido. O original será mantido.",
            "Descartar proposta", () => finalize("review-discard"));
    }

    async function finalize(action) {
        const next = await request(action, parameters({confirmed: true, resultHash: view.result_hash}));
        if (closed) return;
        adopt(next);
        const receipt = view.receipt;
        if (receipt) {
            try {
                await onChange({path: target.path, finalized: true, proposalRemoved: receipt.proposed_removed});
            } catch {
                notify("A revisão terminou. Atualize a árvore para recarregar os arquivos.", "warning");
            }
        }
    }

    async function open(selection) {
        if (busy || closed) return;
        target = {path: selection.path, proposal: selection.proposal};
        view = null;
        page = 0;
        failure = "";
        render();
        await perform(async () => {
            const data = await request("review-open", parameters());
            if (!closed) adopt(data);
        });
        root.querySelector(".skills-review-header h3")?.focus();
    }

    return {
        open,
        isDirty,
        destroy() {
            closed = true;
            dialog?.remove();
            root.replaceChildren();
        },
    };
}

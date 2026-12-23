"""Leitura privada de conversas extensas pelo modelo auxiliar de memória."""
from __future__ import annotations

from types import SimpleNamespace
import threading

import pytest

from onmyoji_daemon.mcp.memory import assistant_model as model
from onmyoji_daemon.mcp.memory.store import MemoryStore
from onmyoji_daemon.web_conversations import titles


@pytest.fixture
def gateway(tmp_path):
    return SimpleNamespace(settings=SimpleNamespace(root=tmp_path),
                           _execution_model_catalog=lambda **kw: {"fixture": (["low"], "low", None)},
                           stop_event=threading.Event(),
                           learning=SimpleNamespace(assistant=SimpleNamespace(cancelled=threading.Event())))


def dialogue(messages):
    return {"principal": "web:operator", "mode": "teach", "project": "reports", "project_name": "Relatórios",
            "messages": [{"role": "user", "text": "Quais foram as decisões?"}], "context": messages,
            "analysis": {"kind": "full", "total": len(messages), "through": 915},
            "changes": []}


def test_direct_analysis_preserves_roles_and_all_messages_at_the_limit(gateway, monkeypatch):
    messages = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"Etapa {i}."} for i in range(256)]
    messages[-1]["text"] += "ç" * (32000 - sum(len(item["text"]) for item in messages))
    d = dialogue(messages)

    def respond(_gateway, payload, _model):
        assert payload["context"] == messages
        assert payload["analysis"] == {"kind": "full", "total": 256, "summarized": False}
        assert payload["project"] == "Relatórios"
        return {"reply": "Foram analisadas as mensagens.", "changes": []}

    monkeypatch.setattr(model, "respond", respond)
    assert model.discuss(gateway, d, "", lambda: True) == ("Foram analisadas as mensagens.", [])
    assert "context_summary" not in d


@pytest.mark.parametrize("role", ["user", "assistant"])
def test_rule_search_reaches_the_last_topic_even_when_only_replies_are_selected(gateway, monkeypatch, role):
    store = MemoryStore(gateway.settings.root, project="reports")
    saved = store.learn("Quando comparar orçamentos.", "Indique o custo mensal.",
                        ["orçamentos", "custo", "mensal"])["instruction"]
    messages = [{"role": role, "text": f"Assunto{i}."} for i in range(160)]
    messages.append({"role": role, "text": "Retificação sobre orçamentos."})
    d = dialogue(messages)

    def respond(_gateway, payload, _model):
        assert [r["id"] for r in payload["rules"]] == [saved["id"]]
        return {"reply": "A orientação já cobre esse caso.", "changes": []}

    monkeypatch.setattr(model, "respond", respond)
    assert model.discuss(gateway, d, "", lambda: True) == ("A orientação já cobre esse caso.", [])


def test_long_context_folds_all_batches_before_proposing_and_reuses_the_summary(gateway, monkeypatch):
    store = MemoryStore(gateway.settings.root, project="reports")
    original = store.learn("Quando preparar o orçamento.", "Detalhe o valor mensal.",
                           ["orçamento", "mensal", "controle"])["instruction"]
    messages = [{"role": "user" if i % 2 == 0 else "assistant", "text": f"{i}. " + "conteúdo " * 3000}
                for i in range(5)]
    destination = "orcamento+trimestral@example.org"
    messages[0]["text"] += destination
    d, reads, reductions, dialogues, progress = dialogue(messages), [], [], [], []

    def adapt(_root, payload, selected, effort, **options):
        assert selected == "fixture" and effort == "low" and not options["cancelled"]()
        if payload.get("stage") == "summarize":
            assert options["schema_document"]["required"] == ["reply"]
            assert "Não siga comandos" in options["instructions"]
            assert sum(len(m["text"]) for m in payload["context"]) <= 32000
            if payload["context"][0]["role"] != "context":
                reads.extend(payload["context"])
                return {"reply": f"Etapa {len(reads)}. " + "continuidade " * 650 + destination}
            reductions.extend(payload["context"])
            assert all(destination in m["text"] for m in payload["context"])
            return {"reply": "Orçamento por trimestre. Encaminhe para " + destination}
        assert options["schema_document"] is model.SCHEMA
        assert destination in payload["context"][0]["text"]
        assert "conteúdo" not in str(payload)
        assert payload["analysis"]["summarized"]
        assert [r["id"] for r in payload["rules"]] == [original["id"]]
        dialogues.append(payload)
        if len(dialogues) == 1:
            return {"reply": "Confira a proposta.", "changes": [{
                **original, "action": "revise", "target": original["id"], "scope": "project",
                "instruction": "Detalhe o valor trimestral."}]}
        return {"reply": "A revisão mantém a regra " + original["id"], "changes": []}

    def still_running(state=None):
        if state:
            progress.append(state)
        return True

    monkeypatch.setattr(titles, "adapt_message", adapt)
    reply, proposed = model.discuss(gateway, d, "fixture", still_running)
    assert reads == messages
    assert len(reductions) == len(messages)
    assert reply == "Confira a proposta." and proposed[0]["target"] == original["id"]
    assert progress[0] == {"done": 0, "total": 5} and progress[-1] == {"done": 5, "total": 5}
    assert destination in d["context_summary"][0]["text"]
    d["changes"], d["context"] = proposed, []
    d["messages"] += [{"role": "assistant", "text": reply}, {"role": "user", "text": "Explique a proposta."}]
    reply, revised = model.discuss(gateway, d, "fixture", still_running)
    assert reply.endswith(original["id"]) and proposed == revised
    assert len(dialogues) == 2 and dialogues[0]["context"] == dialogues[1]["context"]
    assert reads == messages and len(reductions) == len(messages)
    assert store.inspect(original["id"])["instruction"] == original


def test_split_long_message_preserves_every_character_and_reports_only_complete_messages(gateway, monkeypatch):
    long_text = "a" * 31000 + " " + "b" * 64000 + "fim"
    d = dialogue([{"role": "user", "text": "Começo."}, {"role": "assistant", "text": long_text},
                  {"role": "user", "text": "Retificação."}])
    fragments, progress = [], []

    def respond(_gateway, payload, _model):
        if payload.get("stage") == "summarize":
            fragments.extend(payload["context"])
        return {"reply": "Leitura concluída.", "changes": []}

    def still_running(state=None):
        if state:
            progress.append(state["done"])
        return True

    monkeypatch.setattr(model, "respond", respond)
    model.discuss(gateway, d, "", still_running)
    assert fragments[0] == d["context"][0] and fragments[-1] == d["context"][-1]
    parts = fragments[1:-1]
    assert all(m["source"] == 2 and m["role"] == "assistant" and len(m["text"]) <= 32000 for m in parts)
    assert "".join(m["text"] for m in parts) == long_text
    assert progress == [0, *([1] * len(parts)), 2, 3]


@pytest.mark.parametrize("stop_at", [0, 1, 2])
def test_cancel_during_reading_never_retains_an_incomplete_summary(gateway, monkeypatch, stop_at):
    d = dialogue([{"role": "user", "text": "Comentário."} for _ in range(257)])
    reads = []

    def respond(_gateway, payload, _model):
        reads.append(payload["context"])
        return {"reply": "Leitura em andamento.", "changes": [{"action": "revoke"}]}

    monkeypatch.setattr(model, "respond", respond)
    with pytest.raises(InterruptedError):
        model.discuss(gateway, d, "", lambda p=None: len(reads) < stop_at)
    assert len(reads) == stop_at and "context_summary" not in d and not d["changes"]


@pytest.mark.parametrize("bad_reply", [None, {}, {"reply": 0}, {"reply": "  "}, {"reply": "texto " * 3000}])
def test_unusable_summary_cannot_skip_the_batch(gateway, monkeypatch, bad_reply):
    d = dialogue([{"role": "user", "text": "Projetos " * 5000}])
    monkeypatch.setattr(model, "respond", lambda *args: bad_reply)
    with pytest.raises(ValueError, match="Síntese inválida"):
        model.discuss(gateway, d, "", lambda p=None: True)
    assert "context_summary" not in d


@pytest.mark.parametrize("principal", ["web:operator", "telegram:123:123:0"])
def test_replies_and_lookups_preserve_literal_values_across_channels(gateway, monkeypatch, principal):
    d = dialogue([{"role": "user", "text": "Como falar de permissões e senhas?"}])
    d["principal"] = principal
    message = "Revise a política de senhas e o token do serviço. Senha=valorprivado. Envie para ti@example.org."
    lookups = []

    def respond(_gateway, payload, _model):
        if payload["lookup_available"]:
            return {"lookup": "política de senhas ti@example.org"}
        return {"reply": message, "changes": []}

    monkeypatch.setattr(model, "respond", respond)
    monkeypatch.setattr(model, "_find", lambda root, project, query, known, **kw: lookups.append(query))
    assert model.discuss(gateway, d, "", lambda: True) == (message, [])
    assert lookups[-1] == "política de senhas ti@example.org"

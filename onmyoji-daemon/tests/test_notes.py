"""Verifica os contratos de armazenamento da biblioteca de Notas."""

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import shutil

from PIL import Image
import pytest

from onmyoji_daemon.notes.service import DAY, HISTORY_DAYS, TRASH_DAYS, Notes, NotesError


def run(notes, action, **values):
    return notes.execute(action, values)


def test_search_versions_concurrent_save_and_cold_backup(tmp_path):
    now = [1000 * DAY]
    root = tmp_path / "instance"
    notes = Notes(root, lambda: now[0])
    page = run(notes, "create", title="Reunião")
    identifier = page["id"]
    saved = run(notes, "save", id=identifier, revision=1, body="## Decisões\n\nFechar a pauta.")
    assert saved["version"] == 2
    assert run(notes, "save", id=identifier, revision=saved["revision"], body=saved["body"]) == saved
    for query in ("reuniao", "REUNIÃO", "decisoes", "pauta decisões"):
        results = run(notes, "search", query=query)["results"]
        assert [row["id"] for row in results] == [identifier]
    assert run(notes, "search", query="REUNIÃO")["results"][0]["snippet"] == ""
    assert "Fechar a pauta" in run(notes, "search", query="pauta")["results"][0]["snippet"]
    assert run(notes, "search", query='" * - : () !!!')["results"] == []

    def writer(body):
        try:
            return run(Notes(root, lambda: now[0]), "save", id=identifier, revision=saved["revision"], body=body)
        except NotesError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(writer, ["Alteração da primeira aba", "Alteração da segunda aba"]))
    assert outcomes.count("conflict") == 1
    current = run(notes, "page", id=identifier)
    assert current["version"] == 3
    renamed = run(notes, "organize", id=identifier, revision=current["revision"], title="Planejamento")
    assert renamed["version"] == 3
    assert run(notes, "search", query="Reunião")["results"] == []
    assert run(notes, "search", query="planejamento")["results"][0]["id"] == identifier
    assert run(notes, "search", query="pauta")["results"] == []

    backup = Notes(tmp_path / "restore", lambda: now[0])
    shutil.copytree(notes.directory, backup.directory)
    restored = run(backup, "restore-version", id=identifier, revision=renamed["revision"], number=2)
    assert restored["version"] == 4 and restored["body"] == saved["body"]
    assert run(backup, "search", query="Pauta")["results"][0]["id"] == identifier
    now[0] += HISTORY_DAYS * DAY
    backup.maintain()
    assert [item["number"] for item in run(backup, "history", id=identifier)["versions"]] == [4]


def test_links_choose_a_child_prompt_for_homonyms_and_bind_the_first_open(tmp_path):
    notes = Notes(tmp_path)
    source = run(notes, "create", title="Pesquisa")
    section = run(notes, "create", title="Trabalho")
    first = run(notes, "create", parent=section["id"], title="Referências")
    other = run(notes, "create", title="Referências")
    ambiguous = "onmyoji-note:new/" + "a" * 32 + "/Refer%C3%AAncias"
    missing = "onmyoji-note:new/" + "b" * 32 + "/Or%C3%A7amento"
    with pytest.raises(NotesError, match="Salve"):
        run(notes, "resolve-link", id=source["id"], link=missing)
    source = run(notes, "save", id=source["id"], revision=source["revision"],
                 body=f"[Referências]({ambiguous})\n[Orçamento]({missing})")
    choices = run(notes, "resolve-link", id=source["id"], link=ambiguous)["choices"]
    assert {item["id"] for item in choices} == {first["id"], other["id"]}
    child = run(notes, "create", parent=source["id"], title="Referências")
    assert run(notes, "resolve-link", id=source["id"], link=ambiguous) == {"target": child["id"]}
    run(notes, "organize", id=child["id"], revision=1, parent=section["id"], title="Lista de referências")
    assert run(notes, "resolve-link", id=source["id"], link=ambiguous) == {"target": child["id"]}

    def open_missing(_):
        return run(Notes(tmp_path), "resolve-link", id=source["id"], link=missing)["target"]

    with ThreadPoolExecutor(max_workers=2) as workers:
        targets = list(workers.map(open_missing, range(2)))
    assert len(set(targets)) == 1
    assert [item["id"] for item in run(notes, "tree")["notes"] if item["title"] == "Orçamento"] == targets[:1]
    assert run(notes, "page", id=source["id"]) == source


def test_trash_is_independent_for_each_operation_and_restores_without_overwriting(tmp_path):
    now = [1000 * DAY]
    notes = Notes(tmp_path, lambda: now[0])
    parent = run(notes, "create", title="Equipe")
    active = run(notes, "create", parent=parent["id"], title="Projetos")
    archived = run(notes, "create", parent=parent["id"], title="Planejamento")
    with pytest.raises(NotesError, match="fora da subárvore"):
        run(notes, "organize", id=parent["id"], revision=1, parent=active["id"])
    run(notes, "send-to-trash", id=archived["id"], revision=1)
    run(notes, "send-to-trash", id=parent["id"], revision=1)
    assert run(notes, "tree")["notes"] == []
    assert run(notes, "search", query="Projetos")["results"] == []
    assert {item["id"]: item["count"] for item in run(notes, "trash")["items"]} == {parent["id"]: 2, archived["id"]: 1}
    with pytest.raises(NotesError) as error:
        run(notes, "page", id=active["id"])
    assert error.value.code == "in_trash" and error.value.details == {"trash": parent["id"]}
    with pytest.raises(NotesError, match="destino disponível"):
        run(notes, "restore-page", id=archived["id"])
    replacement = run(notes, "create", title="Equipe")
    with pytest.raises(NotesError, match="Já existe"):
        run(notes, "restore-page", id=parent["id"])
    parent = run(notes, "restore-page", id=parent["id"], title="Equipe anterior")
    assert run(notes, "search", query="Projetos")["results"][0]["path"] == ["Equipe anterior", "Projetos"]
    assert run(notes, "page", id=active["id"])["parent"] == parent["id"]
    run(notes, "send-to-trash", id=parent["id"], revision=parent["revision"])
    with pytest.raises(NotesError, match="Confirme"):
        run(notes, "purge", id=parent["id"], confirm=False)
    run(notes, "purge", id=parent["id"], confirm=True)
    assert run(notes, "trash")["items"][0]["id"] == archived["id"]
    assert run(notes, "restore-page", id=archived["id"], parent=replacement["id"])["id"] == archived["id"]
    run(notes, "send-to-trash", id=replacement["id"], revision=1)
    now[0] += TRASH_DAYS * DAY
    assert run(notes, "trash")["items"] == []
    with pytest.raises(NotesError) as error:
        run(notes, "page", id=archived["id"])
    assert error.value.code == "not_found"
    notes.maintain()
    with notes.transaction() as db:
        assert db.execute("SELECT count(*) FROM notes").fetchone()[0] == 0


def test_images_are_private_in_staging_and_follow_versions_and_backup(tmp_path):
    now = [1000 * DAY]
    notes = Notes(tmp_path / "source", lambda: now[0])
    stream = BytesIO()
    Image.new("RGB", (12, 8), "blue").save(stream, format="PNG")
    encoded = base64.b64encode(stream.getvalue()).decode("ascii")
    owner = "sessao"
    identifier = run(notes, "upload", content=encoded, _owner=owner)["id"]
    with pytest.raises(NotesError) as error:
        run(notes, "asset", id=identifier, _owner="outra-sessao")
    assert error.value.code == "not_found"
    assert run(notes, "asset", id=identifier, _owner=owner)["content"] == encoded
    with pytest.raises(NotesError, match="imagem PNG"):
        run(notes, "upload", content="base64 inválido", _owner=owner)
    page = run(notes, "create", title="Com imagem")
    markdown = f"![Descrição](onmyoji-image:{identifier})"
    with pytest.raises(NotesError, match="imagem da nota"):
        run(notes, "save", id=page["id"], revision=1, body=markdown, _owner="outra-sessao")
    page = run(notes, "save", id=page["id"], revision=1, body=markdown, _owner=owner)
    page = run(notes, "save", id=page["id"], revision=page["revision"], body="Versão sem imagem")
    backup = Notes(tmp_path / "backup", lambda: now[0])
    shutil.copytree(notes.directory, backup.directory)
    assert run(backup, "asset", id=identifier)["content"] == encoded
    assert run(backup, "version", id=page["id"], number=2)["body"] == markdown
    restored = run(backup, "restore-version", id=page["id"], number=2, revision=page["revision"])
    assert restored["body"] == markdown
    run(backup, "send-to-trash", id=page["id"], revision=restored["revision"])
    assert run(backup, "asset", id=identifier)["content"] == encoded
    run(backup, "purge", id=page["id"], confirm=True)
    assert not (backup.directory / "images" / identifier).exists()

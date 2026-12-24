"""Cadastro e descoberta de subpastas de especialistas no painel de projetos."""
from contextlib import closing
import json
import os

import pytest

from onmyoji_daemon.telegram_persistence import GatewayStore
from onmyoji_daemon.web_conversations.projects import normalize_specialists_folder
from onmyoji_daemon.web_conversations.repository import WebConversationError
from tests.test_web_conversations_http import gateway_for, request
from tests.test_web_execution_controls import execution_panel
from tests.test_web_specialists_browser import _catalog
from tests.web_chromium import run_browser_check


def test_v41_migration_preserves_project_with_conversation(tmp_path):
    gateway = gateway_for(tmp_path)
    with closing(gateway.database):
        store = gateway.store
        owner = "c" * 64
        project = store.projects.create(owner, "Anterior", instructions="Preservar", icon=206)
        conversation = store.web_create(owner, "Conversa", project_id=project["id"])
        with store.db:
            store.db.execute("ALTER TABLE web_projects DROP COLUMN specialists_folder")
            store.db.execute("DELETE FROM gateway_schema_migrations WHERE version>41")

        restored = GatewayStore(store.db, store.lock)
        assert restored.projects.get(owner, project["id"]) == {**project, "specialists_folder": None}
        assert restored.web_history(owner, conversation["id"])["conversation"]["project_id"] == project["id"]
        assert restored.db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("value", [
    1, False, [], {}, " ", "x" * 4097, "a\0b", ".", "..", "../fora", "a/../b", r"a\..\b",
    r"C:catalogo", r"C:\catalogo", "/catalogo", r"\catalogo", r"\\server\catalogo", r"\\?\C:\catalogo",
])
def test_specialist_folder_rejects_non_relative_or_ambiguous_values(value):
    with pytest.raises(WebConversationError) as caught:
        normalize_specialists_folder(value)
    assert caught.value.code == "invalid_specialist_root"


def test_specialist_folder_browse_verify_create_and_update(tmp_path, monkeypatch):
    first = tmp_path / "Projeto A"
    second = tmp_path / "Projeto B"
    second.mkdir()
    source = _catalog(first / "equipe")
    link = first / "atalho"
    if os.name == "nt":
        from _winapi import CreateJunction
        CreateJunction(str(second), str(link))
    else:
        link.symlink_to(second, target_is_directory=True)
    invalid = source / "TLF" / "incompleto"
    invalid.mkdir()
    (invalid / "specialist.toml").write_text("versao = 1", encoding="utf-8")
    browse = "/api/projects/workspace/browse"
    check = "/api/projects/workspace/validate"
    with execution_panel(tmp_path / "instancia", monkeypatch, chat=True) as (gateway, url, browser, _, csrf):
        def post(path, payload):
            return request(browser, url, path, payload, csrf=csrf)

        fields = {"workspace": str(first), "specialists_folder": None}
        status, root = post(browse, fields)
        assert status == 200 and root["parent"] is root["workspace"] is None and not root["selectable"]
        assert root["directories"] == [{"workspace": "equipe", "name": "equipe"}]
        status, child = post(browse, fields | {"specialists_folder": "equipe"})
        assert status == 200 and child["parent"] is None and child["selectable"]
        assert child["directories"] == [{"workspace": "equipe/catálogo", "name": "catálogo"}]
        for folder in ("../Projeto B", str(first), "nao-existe", "atalho"):
            rejected = fields | {"specialists_folder": folder}
            assert post(browse, rejected)[0] == 400
            assert post(check, rejected)[0] == 400
            assert post("/api/projects", rejected | {"name": "Inválido"})[0] == 400
        assert post(check, fields)[0] == 400
        fields["specialists_folder"] = "equipe\\catálogo/"
        status, report = post(check, fields)
        assert status == 200 and report["specialist_count"] == report["work_count"] == 1
        assert report["categories"] == ["TLF"]
        assert [item["code"] for item in report["diagnostics"]] == ["invalid_package", "manual_only"]
        assert report["specialists"] == [{"category": "TLF", "name": "Revisão técnica", "specialist_id": "review"}]
        status, saved = post("/api/projects", fields | {"name": "Pesquisa"})
        assert status == 201 and saved["project"]["specialists_folder"] == "equipe/catálogo"
        project = saved["project"]
        endpoint = "/api/projects/" + project["id"]
        changes = {"revision": project["revision"], "workspace": str(second), "specialists_folder": project["specialists_folder"]}
        status, moved = request(browser, url, endpoint, changes, method="PATCH", csrf=csrf)
        assert status == 200 and moved["project"]["specialists_folder"] == project["specialists_folder"]
        assert request(browser, url, endpoint, {"revision": moved["project"]["revision"], "specialists_folder": "ausente"},
                       method="PATCH", csrf=csrf)[0] == 400
        assert request(browser, url, endpoint)[1]["project"] == moved["project"]
        assert not (gateway.settings.root / "configs/daemon/services/gateway/specialists.toml").exists()


def test_project_catalogue_requests_through_authenticated_proxy(tmp_path, monkeypatch):
    with execution_panel(tmp_path / "instancia", monkeypatch, chat=True) as (gateway, url, browser, _, csrf):
        catalog = _catalog(gateway.settings.project)
        settings = "/api/specialists/settings"
        revision = request(browser, url, settings)[1]["revision"]
        assert request(browser, url, settings, {"enabled": True, "roots": [], "revision": revision}, csrf=csrf)[0] == 200
        assert request(browser, url, "/api/specialists")[1]["specialists"] == []
        _, saved = request(browser, url, "/api/projects", {"name": "Web", "specialists_folder": catalog.name}, csrf=csrf)
        query = "?project_id=" + saved["project"]["id"]
        status, response = request(browser, url, "/api/specialists" + query)
        assert status == 200 and len(response["specialists"]) == 1
        person = "/api/specialists/review"
        assert request(browser, url, person + query) == (200, response["specialists"][0])
        for suffix in ("", "&v=" + response["specialists"][0]["profile_revision"]):
            with browser.open(url + person + "/profile" + query + suffix) as profile:
                assert profile.read() == (catalog / "TLF/review/profile.png").read_bytes()
        assert request(browser, url, settings + query)[0] == 400
        assert request(browser, url, person + query + "&v=1")[0] == 400
        assert request(browser, url, person + "/profile" + query + "&v=1&v=2")[0] == 400


def test_inherited_project_specialists_form_on_mobile(tmp_path, monkeypatch):
    root = tmp_path / "instancia"
    with execution_panel(root, monkeypatch, chat=True) as (gateway, url, _, cookies, _):
        _catalog(gateway.settings.project)
        run_browser_check(tmp_path, url, cookies, r"""
    const node = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
    const button = id => node('[data-projects-' + id + ']');
    const click = target => evaluate(target + '.click()');
    const input = node('[name=specialists_folder]');
    const verify = button('validate-specialists');
    const confirm = button('browser-confirm');
    const dialog = button('workspace-dialog');
    const save = node('[data-projects-form] [type=submit]');
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:680, deviceScaleFactor:1, mobile:false});
    await command('Page.navigate', {url: base + '/?section=projetos'});
    await waitFor(button('create') + '?.matches(":enabled")', 'Cadastro de projetos indisponível.');
    await click(button('create'));
    await evaluate(node('[data-projects-form] [name=name]') + '.value="Pesquisa"');
    if (!await evaluate(verify + '.disabled && !' + input + '.value')) throw Error('O campo deve ser opcional.');
    await click(button('browse-specialists'));
    const entry = '[...document.querySelectorAll("[data-projects-browser-list] button")].find(b => b.textContent.includes("catálogo"))';
    await waitFor(entry + '?.getClientRects().length', 'A pasta herdada do projeto não abriu.');
    if (!await evaluate(confirm + '.disabled && ' + button('browser-parent') + '.disabled'))
        throw Error('A raiz do projeto não pode ser escolhida nem permitir navegação para fora dela.');
    await click(entry);
    await waitFor('!' + confirm + '.disabled', 'A subpasta do projeto não ficou disponível.');
    await click(confirm);
    await waitFor('!' + dialog + '.open && ' + input + '.value==="catálogo" && !' + verify + '.disabled',
        'O seletor não preencheu o caminho relativo.');
    await click(verify);
    const feedback = button('specialists-feedback');
    await waitFor(feedback + '.textContent.includes("TLF · Revisão técnica") && ' + feedback + '.textContent.includes("1 especialista")',
        'A verificação deve mostrar os especialistas e as categorias encontradas.');
    if (!await evaluate(button('dialog') + '.scrollWidth <= ' + button('dialog') + '.clientWidth + 1'))
        throw Error('O formulário de projeto excede a largura do celular.');
    await click(save);
    await waitFor(button('edit') + '?.getClientRects().length', 'O projeto não foi criado.');
    await click(button('edit'));
    await waitFor(input + '.value==="catálogo" && !' + verify + '.disabled', 'A edição perdeu a subpasta.');
    await evaluate(input + '.value=""; ' + input + '.dispatchEvent(new Event("input", {bubbles:true}))');
    if (!await evaluate(verify + '.disabled && !' + feedback + '.textContent')) throw Error('A verificação antiga ficou visível.');
    await click(save);
    await waitFor('!' + button('dialog') + '.open', 'Não foi possível voltar ao catálogo global.');
""")
        owner = json.loads((root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
        project, = gateway.store.projects.list(owner)
        assert project["workspace"] is None and project["specialists_folder"] is None

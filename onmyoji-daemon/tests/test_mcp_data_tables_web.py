"""Contrato administrativo compartilhado entre o terminal e a WebUI de Tabelas de dados."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import Mock

import pytest

from onmyoji_daemon.mcp.configuration import (
    McpConfiguration, McpConfigurationError, ProfileCatalogConflict, ProfileCatalogError,
)
from onmyoji_daemon.mcp.data_tables import DataTablesError, DataTablesService, SchemaCatalog, web
from onmyoji_daemon.mcp.data_tables.administration import SchemaAdministration
from onmyoji_daemon.mcp.data_tables.tools import DataTablesToolRegistry


def _source(root: Path, identifier: str = "tarefas") -> Path:
    directory = root / "shikigami-skills/agenda/schemas" / identifier
    migrations = directory / "migrations"
    migrations.mkdir(parents=True)
    (directory / "schema.toml").write_text(
        f'schema_format = 1\nid = "{identifier}"\ntitle = "Agenda"\ndescription = "Atividades da equipe."\n',
        encoding="utf-8",
    )
    (migrations / "0001-lista.toml").write_text(f"""schema_id = "{identifier}"
migration_version = 1
[[operations]]
type = "create_table"
table = "lista"
operations = ["get", "list", "create"]
columns = [{{name="id", type="text", primary_key=true}}, {{name="nome", type="text"}}]
[[operations]]
type = "create_index"
table = "lista"
columns = ["nome"]
unique = true
""", encoding="utf-8")
    return directory


def _update(directory: Path) -> Path:
    second = directory / "migrations/0002-prazo.toml"
    second.write_text("""schema_id = "tarefas"
migration_version = 2
[[operations]]
type = "add_column"
table = "lista"
column = {name="prazo", type="date"}
""", encoding="utf-8")
    return second


def _form(config: McpConfiguration, identifier: str = "tarefas") -> dict:
    state = web.dispatch(config, "status", {})
    entry = next(row for row in state["schemas"] if row["id"] == identifier)
    return {"revision": state["revision"], "schema": identifier, "plan_revision": entry["plan_revision"]}


def test_authoring_can_be_managed_before_any_source_is_installed(tmp_path):
    config = McpConfiguration(tmp_path)
    state = web.dispatch(config, "status", {})
    assert not state["schemas"] and not state["schema_authoring_enabled"] and not list(tmp_path.iterdir())
    form = {"revision": state["revision"], "enabled": "1"}
    web.dispatch(config, "authoring", form)
    assert config.data_tables_schema_authoring_available()
    assert not config.data_tables_tool_available() and not DataTablesToolRegistry(config).definitions()
    with pytest.raises(ProfileCatalogConflict):
        web.dispatch(config, "authoring", dict(form, enabled="0"))
    web.dispatch(config, "authoring", {"revision": SchemaAdministration(config).revision, "enabled": "0"})
    assert not config.data_tables_schema_authoring_available()
    assert not SchemaCatalog(tmp_path).storage.exists()


def test_install_update_and_disable_preserve_publication_choices(tmp_path):
    config = McpConfiguration(tmp_path)
    directory = _source(tmp_path)
    entry, = web.dispatch(config, "status", {})["schemas"]
    assert entry["skill"] == "agenda" and entry["tables"] == ["lista"]
    assert entry["pending"] == [1] and not entry["installed"] and not entry["enabled"]
    assert entry["migrations"][0]["operations"] == ["Criar tabela lista (id, nome)", "Criar índice único em lista (nome)"]
    form = _form(config)
    assert "ainda não" in web.dispatch(config, "validate", form)["message"]
    with pytest.raises(DataTablesError, match="pendentes"):
        web.dispatch(config, "enable", form)
    with pytest.raises(ProfileCatalogError, match="APLICAR"):
        web.dispatch(config, "apply", form)
    assert not config.data_tables_path.exists() and not SchemaCatalog(tmp_path).storage.exists()
    assert "inativo" in web.dispatch(config, "apply", dict(form, confirm="aplicar"))["message"]
    with pytest.raises(ProfileCatalogConflict):
        web.dispatch(config, "apply", dict(form, confirm="APLICAR"))
    installed = _form(config)
    assert "já está atualizado" in web.dispatch(config, "apply", dict(installed, confirm="APLICAR"))["message"]
    web.dispatch(config, "enable", installed)
    current = _form(config)
    with pytest.raises(DataTablesError, match="nesse estado"):
        web.dispatch(config, "enable", current)
    assert "íntegro e atualizado" in web.dispatch(config, "validate", current)["message"]
    _update(directory)
    assert not DataTablesToolRegistry(config).definitions()
    assert DataTablesService(tmp_path, {"tarefas"}).schemas() == {"schemas": []}
    with pytest.raises(ProfileCatalogConflict):
        web.dispatch(config, "apply", dict(current, confirm="APLICAR"))
    pending = _form(config)
    assert "pendentes" in web.dispatch(config, "validate", pending)["message"]
    assert "Adicionar coluna prazo" in web.dispatch(config, "status", {})["schemas"][0]["migrations"][1]["operations"][0]
    web.dispatch(config, "disable", pending)
    assert not config.data_tables_tool_available()
    web.dispatch(config, "apply", dict(_form(config), confirm="APLICAR"))
    web.dispatch(config, "enable", _form(config))
    assert DataTablesToolRegistry(config).definitions() and not config.data_tables_schema_authoring_available()


def test_changed_or_absent_sources_never_hide_healthy_schemas_or_prevent_disabling(tmp_path):
    config = McpConfiguration(tmp_path)
    first = _source(tmp_path)
    _source(tmp_path, "compras")
    catalog = SchemaCatalog(tmp_path)
    for identifier in ("tarefas", "compras"):
        catalog.apply(identifier)
        web.dispatch(config, "enable", _form(config, identifier))
    invalid = _source(tmp_path, "invalido")
    (invalid / "schema.toml").write_text("[", encoding="utf-8")
    migration = first / "migrations/0001-lista.toml"
    migration.write_text(migration.read_text(encoding="utf-8") + "# divergência", encoding="utf-8")
    rows = {row["id"]: row for row in web.dispatch(config, "status", {})["schemas"]}
    assert "alterada" in rows["tarefas"]["error"] and rows["invalido"]["error"] and not rows["compras"]["error"]
    assert str(tmp_path) not in str(rows["invalido"]["error"])
    tools = DataTablesToolRegistry(config)
    assert [row["id"] for row in tools.call("data_tables.list_schemas", {})["schemas"]] == ["compras"]
    assert [row["id"] for row in DataTablesService(tmp_path, {"tarefas", "compras"}).schemas()["schemas"]] == ["compras"]
    with pytest.raises(DataTablesError, match="alterada"):
        web.dispatch(config, "validate", _form(config))
    (first / "schema.toml").unlink()
    orphan = _form(config)
    with pytest.raises(DataTablesError, match="não foi encontrada"):
        web.dispatch(config, "apply", dict(orphan, confirm="APLICAR"))
    web.dispatch(config, "disable", orphan)
    assert config.data_tables()["schemas"] == {"tarefas": {"enabled": False}, "compras": {"enabled": True}}
    assert catalog.database("tarefas").exists()


def test_concurrent_authoring_change_invalidates_installation_and_activation(tmp_path):
    config = McpConfiguration(tmp_path)
    _source(tmp_path)
    admin = SchemaAdministration(config)
    revision = _form(config)["plan_revision"]
    SchemaAdministration(config).set_authoring(True)
    with pytest.raises(ProfileCatalogConflict):
        admin.apply("tarefas", revision)
    with pytest.raises(ProfileCatalogConflict):
        admin.set_enabled("tarefas", revision, True)
    assert config.data_tables_schema_authoring_available() and not admin.catalog.storage.exists()


def test_update_of_enabled_schema_requests_reconciliation(tmp_path):
    config = McpConfiguration(tmp_path)
    source = _source(tmp_path)
    SchemaCatalog(tmp_path).apply("tarefas")
    web.dispatch(config, "enable", _form(config))
    _update(source)
    marker = tmp_path / "state/mcp/codex-registration.json"
    marker.unlink()
    result = web.dispatch(config, "apply", dict(_form(config), confirm="APLICAR"))
    assert "permanece ativo" in result["message"]
    assert json.loads(marker.read_text(encoding="utf-8"))["pending"]


def test_validation_rejects_a_new_plan_during_integrity_check(tmp_path, monkeypatch):
    directory = _source(tmp_path)
    config = McpConfiguration(tmp_path)
    admin = SchemaAdministration(config)
    original = admin.catalog.get

    def change_source(identifier):
        _update(directory)
        return original(identifier)

    monkeypatch.setattr(admin.catalog, "get", change_source)
    with pytest.raises(ProfileCatalogConflict, match="durante a validação"):
        admin.validate("tarefas", _form(config)["plan_revision"])


@pytest.mark.parametrize("action,payload", [
    ("delete", {}), ("status", None), ("status", []), ("status", {"sql": "SELECT 1"}),
    ("apply", {}), ("validate", {"revision": "valid"}), ("apply", {"confirm": None}),
    ("apply", {"revision": "valid", "schema": "tarefas", "plan_revision": "valid", "operations": "[]"}),
    ("authoring", {"revision": "valid", "enabled": "yes"}), ("authoring", {"enabled": "\0"}),
])
def test_closed_contract_rejects_invalid_operations(tmp_path, action, payload):
    config = McpConfiguration(tmp_path)
    if payload and payload.get("revision") == "valid":
        payload = dict(payload, revision=SchemaAdministration(config).revision)
    with pytest.raises(ProfileCatalogError) as failure:
        web.dispatch(config, action, payload)
    assert failure.value.code == "invalid_form"
    assert not list(tmp_path.iterdir())


def test_unknown_schema_never_opens_a_database(tmp_path):
    config = McpConfiguration(tmp_path)
    form = {"revision": SchemaAdministration(config).revision, "schema": "../externo", "plan_revision": "falsa"}
    with pytest.raises(DataTablesError, match="não encontrado"):
        web.dispatch(config, "apply", dict(form, confirm="APLICAR"))
    assert not SchemaCatalog(tmp_path).storage.exists()


@pytest.mark.parametrize("file,find,replacement", [
    ("schema.toml", 'title = "Agenda"', 'title = ""'),
    ("schema.toml", 'id = "tarefas"', 'id = "outra"'),
    ("0001-lista.toml", "migration_version = 1", "migration_version = 2"),
    ("0001-lista.toml", "[[operations]]", "[[alteracoes]]"),
    ("0001-lista.toml", "[[operations]]", "operations = [1]\n[[alteracoes]]"),
    ("0001-lista.toml", 'type = "create_table"', 'type = "drop_table"'),
    ("0001-lista.toml", 'type = "create_index"', 'type = "create_table"'),
    ("0001-lista.toml", '["get", "list", "create"]', '["sql"]'),
    ("0001-lista.toml", 'columns = [{name="id"', 'columns = [1, {name="id"'),
    ("0001-lista.toml", 'type="text"', 'type="inválido"'),
    ("0001-lista.toml", 'name="nome"', 'name="id"'),
    ("0001-lista.toml", 'primary_key=true', 'primary_key=1'),
    ("0001-lista.toml", 'primary_key=true', 'primary_key=false'),
    ("0001-lista.toml", 'columns = ["nome"]', 'columns = ["ausente"]'),
    ("0002-prazo.toml", 'table = "lista"', 'table = "inexistente"'),
    ("0002-prazo.toml", 'name="prazo"', 'name="nome"'),
])
def test_schema_with_invalid_definition_is_visible_but_cannot_be_applied(tmp_path, file, find, replacement):
    source = _source(tmp_path)
    _update(source)
    path = source / file if file == "schema.toml" else source / "migrations" / file
    content = path.read_text(encoding="utf-8")
    assert find in content
    path.write_text(content.replace(find, replacement), encoding="utf-8")
    config = McpConfiguration(tmp_path)
    entry, = web.dispatch(config, "status", {})["schemas"]
    assert entry["error"] and not entry["migrations"]
    with pytest.raises(DataTablesError):
        web.dispatch(config, "apply", dict(_form(config), confirm="APLICAR"))
    assert not SchemaCatalog(tmp_path).storage.exists()


def test_skips_unrelated_directories_and_rejects_non_file_descriptors(tmp_path):
    catalog = SchemaCatalog(tmp_path)
    (catalog.source / "sem-schemas").mkdir(parents=True)
    directory = catalog.source / "agenda/schemas/tarefas"
    directory.mkdir(parents=True)
    assert catalog.inspect_sources() == ({}, {})
    with pytest.raises(DataTablesError, match="não encontrado"):
        catalog.get("tarefas")
    (directory / "schema.toml").mkdir()
    assert "arquivo regular" in catalog.inspect_sources()[1]["tarefas"]
    with pytest.raises(DataTablesError):
        DataTablesToolRegistry(McpConfiguration(tmp_path)).call("outro.list_schemas", {})


def test_invalid_migration_array_and_storage_collision_are_isolated(tmp_path):
    source = _source(tmp_path)
    migration = source / "migrations/0001-lista.toml"
    migration.write_text('schema_id="tarefas"\nmigration_version=1\noperations=[1]\n', encoding="utf-8")
    _source(tmp_path, "compras")
    config = McpConfiguration(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.database("compras").mkdir(parents=True)
    entries = web.dispatch(config, "status", {})["schemas"]
    assert len(entries) == 2 and all(entry["error"] and not entry["pending"] for entry in entries)
    assert not config.data_tables_path.exists()


def test_only_sequentially_numbered_files_in_migrations_are_eligible(tmp_path):
    directory = _source(tmp_path)
    second = _update(directory)
    second.write_text(second.read_text(encoding="utf-8").replace("version = 2", "version = 3"), encoding="utf-8")
    third = second.rename(directory / "migrations/0003-prazo.toml")
    catalog = SchemaCatalog(tmp_path)
    assert "lacunas" in catalog.inspect_sources()[1]["tarefas"]
    third.rename(directory / "migrations/prazo.toml")
    assert "Nome" in catalog.inspect_sources()[1]["tarefas"]
    assert not catalog.storage.exists()


@pytest.mark.parametrize("failure,code", [
    (ProfileCatalogConflict("mudou"), "stale_revision"), (ProfileCatalogError("invalid_form", "dados"), "invalid_form"),
    (DataTablesError("schema"), "invalid_schema"), (McpConfigurationError("configuração"), "invalid_config"),
    (PermissionError("privado"), "storage_unavailable"),
])
def test_cli_returns_public_error_codes(tmp_path, monkeypatch, capsys, failure, code):
    monkeypatch.setattr(sys, "argv", ["web", "--home", str(tmp_path), "status"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    monkeypatch.setattr(web, "dispatch", Mock(side_effect=failure))
    assert web.main() == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == code and "privado" not in error["message"]


def test_web_entrypoint(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["web", "--home", str(tmp_path), "status"])
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    monkeypatch.delitem(sys.modules, web.__name__)
    with pytest.raises(SystemExit) as exit_code:
        runpy.run_module(web.__name__, run_name="__main__")
    assert exit_code.value.code == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True, "data": SchemaAdministration(McpConfiguration(tmp_path)).status()}


@pytest.fixture
def setup_menu(monkeypatch):
    path = Path(__file__).resolve().parents[1] / "setupMcp.py"
    spec = importlib.util.spec_from_file_location("setup_tables", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for field in ("screen", "item", "result", "alert"):
        monkeypatch.setattr(module, field, Mock())
    monkeypatch.setattr(module, "select", Mock(return_value="tarefas"))
    return module


def test_setup_rejects_a_migration_changed_after_confirmation_prompt(tmp_path, setup_menu):
    source = _source(tmp_path)
    config = McpConfiguration(tmp_path)
    setup_menu.prompt = Mock(side_effect=["2", "x"])

    def approve(_):
        _update(source)
        return "APLICAR"

    setup_menu.ask = approve
    setup_menu.data_tables_menu(config)
    assert setup_menu.result.call_args.args[0] is False
    assert "plano" in setup_menu.result.call_args.args[1]
    assert not SchemaCatalog(tmp_path).database("tarefas").exists()


def test_setup_and_portal_share_authoring_catalog_and_confirmation(tmp_path, setup_menu):
    config = McpConfiguration(tmp_path)
    setup_menu.prompt = Mock(side_effect=["1", "5", "x"])
    setup_menu.data_tables_menu(config)
    assert web.dispatch(config, "status", {})["schema_authoring_enabled"]
    _source(tmp_path)
    setup_menu.prompt = Mock(side_effect=["1", "2", "2", "3", "4", "x"])
    setup_menu.ask = Mock(side_effect=[None, "APLICAR"])
    setup_menu.data_tables_menu(config)
    entry, = web.dispatch(config, "status", {})["schemas"]
    assert entry["enabled"] and entry["installed"] == [1] and not entry["pending"]
    assert "íntegro" in setup_menu.result.call_args.args[1]


def test_setup_handles_invalid_source_cancel_and_current_installation(tmp_path, setup_menu):
    config = McpConfiguration(tmp_path)
    _source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.apply("tarefas")
    invalid = _source(tmp_path, "invalido")
    (invalid / "schema.toml").write_text("schema_format=2", encoding="utf-8")
    setup_menu.prompt = Mock(side_effect=["9", "2", "2", "2", "x"])
    setup_menu.select.side_effect = [None, "invalido", "tarefas"]
    setup_menu.ask = Mock()
    setup_menu.data_tables_menu(config)
    setup_menu.alert.assert_called_once()
    setup_menu.ask.assert_not_called()
    failure, success = setup_menu.result.call_args_list
    assert failure.args[0] is False and "schema_format" in failure.args[1]
    assert success.args[0] is True and "atualizado" in success.args[1]


def test_broken_local_configuration_cannot_be_overwritten(tmp_path, setup_menu):
    config = McpConfiguration(tmp_path)
    config.data_tables_path.parent.mkdir(parents=True)
    original = 'schema_version = 1\n[schemas.tarefas]\nenabled = "sim"\n'
    config.data_tables_path.write_text(original, encoding="utf-8")
    setup_menu.data_tables_menu(config)
    setup_menu.screen.assert_not_called()
    assert setup_menu.result.call_args.args[0] is False
    with pytest.raises(McpConfigurationError):
        web.dispatch(config, "authoring", {"revision": "anterior", "enabled": "1"})
    assert config.data_tables_path.read_text(encoding="utf-8") == original

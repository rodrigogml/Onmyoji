"""Contrato de schemas declarativos das skills do Shikigami."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import sqlite3

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration, ProfileCatalogConflict
from onmyoji_daemon.mcp.data_tables import DataTablesError, DataTablesService, SchemaCatalog
from onmyoji_daemon.mcp.data_tables.tools import DataTablesToolRegistry


def source(root: Path, second: bool = False) -> Path:
    schema = root / "shikigami-skills" / "crm" / "schemas" / "crm_leads"; migrations = schema / "migrations"; migrations.mkdir(parents=True, exist_ok=True)
    (schema / "schema.toml").write_text('schema_format = 1\nid = "crm_leads"\ntitle = "CRM"\ndescription = "Leads comerciais."\n', encoding="utf-8")
    migration = 'schema_id = "crm_leads"\nmigration_version = 1\n[[operations]]\ntype = "create_table"\ntable = "leads"\noperations = ["create", "get", "list", "update", "delete"]\n[[operations.columns]]\nname = "id"\ntype = "text"\nprimary_key = true\ngenerated = "uuid"\n[[operations.columns]]\nname = "name"\ntype = "text"\nrequired = true\nmax_length = 80\n[[operations.columns]]\nname = "status"\ntype = "text"\nrequired = true\nenum = ["new", "won"]\n'
    (migrations / "0001-inicial.toml").write_text(migration, encoding="utf-8")
    if second:
        migration = 'schema_id = "crm_leads"\nmigration_version = 2\n[[operations]]\ntype = "add_column"\ntable = "leads"\ncolumn = { name = "email", type = "text" }\n'
        (migrations / "0002-adicionar-email.toml").write_text(migration, encoding="utf-8")
    return schema


def indexed_source(root: Path) -> Path:
    directory = source(root, second=True)
    (directory / "migrations/0003-indice.toml").write_text(
        'schema_id = "crm_leads"\nmigration_version = 3\n[[operations]]\ntype = "create_index"\n'
        'table = "leads"\ncolumns = ["name", "status"]\nunique = true\n', encoding="utf-8",
    )
    return directory


def enabled(root: Path) -> None:
    configuration = McpConfiguration(root); configuration.save_data_tables({"schema_version": 1, "schemas": {"crm_leads": {"enabled": True}}})


def test_setup_catalog_applies_only_numbered_pending_migrations(tmp_path: Path) -> None:
    source(tmp_path); catalog = SchemaCatalog(tmp_path); schema = catalog.get("crm_leads")
    assert catalog.discover() == {"crm_leads": schema}
    assert catalog.plan(schema)["pending"] == [1]
    assert catalog.apply("crm_leads")["applied"] == [1]
    assert catalog.plan(schema)["pending"] == []
    source(tmp_path, second=True)
    assert catalog.plan(catalog.get("crm_leads"))["pending"] == [2]


def test_unsupported_operation_cannot_be_recorded_as_installed(tmp_path, monkeypatch):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    # Mesmo uma operação validada por uma versão futura precisa de um executor compatível.
    schema.migrations[0]["operations"].append({"type": "futura", "table": "leads"})
    monkeypatch.setattr(catalog, "get", lambda identifier: schema)
    with pytest.raises(DataTablesError, match="não suportada"):
        catalog.apply("crm_leads")
    assert catalog.plan(schema)["installed"] == []


def test_changed_applied_migration_is_blocked(tmp_path: Path) -> None:
    source(tmp_path); catalog = SchemaCatalog(tmp_path); catalog.apply("crm_leads")
    path = tmp_path / "shikigami-skills" / "crm" / "schemas" / "crm_leads" / "migrations" / "0001-inicial.toml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# alterada\n", encoding="utf-8")
    with pytest.raises(DataTablesError, match="alterada"):
        catalog.plan(catalog.get("crm_leads"))


def test_agent_can_operate_records_but_not_schema(tmp_path: Path) -> None:
    source(tmp_path); SchemaCatalog(tmp_path).apply("crm_leads"); enabled(tmp_path)
    service = DataTablesService(tmp_path, {"crm_leads"})
    created = service.invoke("create_record", {"schema": "crm_leads", "table": "leads", "data": {"name": "Ana", "status": "new"}})["record"]
    assert service.invoke("list_records", {"schema": "crm_leads", "table": "leads", "filters": [{"field": "status", "op": "eq", "value": "new"}]})["total"] == 1
    assert service.invoke("update_record", {"schema": "crm_leads", "table": "leads", "id": created["id"], "data": {"status": "won"}})["record"]["status"] == "won"
    with pytest.raises(DataTablesError):
        service.invoke("apply_schema", {"schema": "crm_leads"})


def test_registry_only_publishes_installed_enabled_schemas(tmp_path: Path) -> None:
    source(tmp_path); configuration = McpConfiguration(tmp_path)
    configuration.save_data_tables({"schema_version": 1, "schemas": {"crm_leads": {"enabled": True}}})
    assert DataTablesToolRegistry(configuration).definitions() == []
    SchemaCatalog(tmp_path).apply("crm_leads")
    tool_names = {item["name"] for item in DataTablesToolRegistry(configuration).definitions()}
    assert "data_tables.create_record" in tool_names


def test_plan_and_validation_do_not_create_storage_or_history(tmp_path):
    root = tmp_path / "instância #100%"
    source(root)
    catalog = SchemaCatalog(root)
    schema = catalog.get("crm_leads")
    expected = {"schema": "crm_leads", "installed": [], "pending": [1]}
    assert catalog.plan(schema) == catalog.validate_integrity(schema) == expected
    assert not catalog.storage.exists() and not (root / "configs").exists()

    catalog.storage.mkdir(parents=True)
    path = catalog.database(schema.identifier)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA user_version=42")
    before = path.read_bytes()
    assert catalog.plan(schema) == catalog.validate_integrity(schema) == expected
    assert path.read_bytes() == before
    assert list(catalog.storage.iterdir()) == [path]
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []


@pytest.mark.parametrize("empty_history", [False, True])
def test_nonempty_database_without_migration_history_is_never_adopted(tmp_path, empty_history):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    path = catalog.database(schema.identifier)
    catalog.storage.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE outra (id INTEGER)")
        connection.execute("INSERT INTO outra VALUES (1)")
        if empty_history:
            connection.execute("CREATE TABLE __onmyoji_schema_migrations(version INTEGER, filename TEXT, checksum TEXT)")
    before = path.read_bytes()
    with pytest.raises(DataTablesError, match="sem histórico"):
        catalog.plan(schema)
    with pytest.raises(DataTablesError, match="sem histórico"):
        catalog.apply(schema.identifier)
    assert path.read_bytes() == before


def test_typed_defaults_preserve_quotes_unicode_and_json_on_installed_records(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.apply("crm_leads")
    path = catalog.database("crm_leads")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("INSERT INTO leads VALUES('1', 'Ana', 'new')")
    directory = source(tmp_path, second=True)
    fields = {
        "saudacao": ("text", r'''"Olá, \"Ana\" d'Ávila"'''),
        "ativo": ("boolean", "true"),
        "limite": ("integer", "-12"),
        "fator": ("real", "0.75"),
        "metadados": ("json", '''{ nome = "d'Ávila", tags = [1, 2] }'''),
        "inicio": ("date", '"2026-12-21"'),
        "fim": ("datetime", '"2026-12-21T23:00:00"'),
    }
    with (directory / "migrations/0002-adicionar-email.toml").open("a", encoding="utf-8") as stream:
        for name, (kind, literal) in fields.items():
            stream.write(f'\n[[operations]]\ntype = "add_column"\ntable = "leads"\n'
                         f'column = {{ name = "{name}", type = "{kind}", default = {literal} }}\n')
    assert catalog.apply("crm_leads")["applied"] == [2]
    with closing(sqlite3.connect(path)) as connection:
        data = connection.execute("SELECT saudacao, ativo, limite, fator, metadados, inicio, fim FROM leads").fetchone()
    assert data == ('''Olá, "Ana" d'Ávila''', 1, -12, 0.75, '''{"nome":"d'Ávila","tags":[1,2]}''', "2026-12-21", "2026-12-21T23:00:00")


@pytest.mark.parametrize("kind,literal", [
    ("integer", "true"), ("integer", "9223372036854775808"), ("real", "nan"), ("boolean", "1"),
    ("date", "2026-12-21"), ("json", "[nan]"), ("text", '"abc"\nmax_length = 2'),
    ("text", '"abc"\nenum = ["def"]'),
])
def test_invalid_defaults_are_reported_before_creating_a_database(tmp_path, kind, literal):
    directory = source(tmp_path)
    with (directory / "migrations/0001-inicial.toml").open("a", encoding="utf-8") as stream:
        stream.write(f'\n[[operations.columns]]\nname = "campo"\ntype = "{kind}"\ndefault = {literal}\n')
    catalog = SchemaCatalog(tmp_path)
    with pytest.raises(DataTablesError, match="padrão"):
        catalog.apply("crm_leads")
    assert not catalog.storage.exists()


def test_column_constraints_must_be_boolean(tmp_path):
    path = source(tmp_path) / "migrations/0001-inicial.toml"
    path.write_text(path.read_text(encoding="utf-8").replace("primary_key = true", 'primary_key = "true"'), encoding="utf-8")
    with pytest.raises(DataTablesError, match="booleanas"):
        SchemaCatalog(tmp_path).get("crm_leads")


def test_only_explicit_integrity_check_scans_data_and_keeps_details_private(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    catalog.apply(schema.identifier)
    with closing(sqlite3.connect(catalog.database(schema.identifier))) as connection, connection:
        # Só nesta conexão o índice é preenchido com uma expressão diferente da usada pelo leitor.
        connection.create_function("lower", 1, str.upper, deterministic=True)
        connection.execute("CREATE INDEX reservado ON leads(lower(name))")
        connection.execute("INSERT INTO leads VALUES('1', 'privado', 'new')")
    assert catalog.plan(schema)["installed"] == [1]
    with pytest.raises(DataTablesError, match="integridade") as exc:
        catalog.validate_integrity(schema)
    assert "reservado" not in str(exc.value) and "privado" not in str(exc.value)


def test_revision_binds_skill_descriptor_migrations_and_installed_versions(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    plan = catalog.plan(schema)
    revision = catalog.plan_revision(schema, plan)
    assert re.fullmatch(r"[a-f0-9]{64}", revision)
    source(tmp_path / "outra")
    clone = SchemaCatalog(tmp_path / "outra")
    assert clone.plan_revision(clone.get(schema.identifier), plan) == revision
    for change in (
        {"title": "Novo"}, {"description": "Atualizada"}, {"identifier": "outro"},
        {"directory": catalog.source / "vendas/schemas/crm_leads"},
        {"migrations": (dict(schema.migrations[0], filename="0001-outro.toml"),)},
        {"migrations": (dict(schema.migrations[0], checksum="0" * 64),)},
    ):
        assert catalog.plan_revision(replace(schema, **change), plan) != revision
    applied = catalog.apply(schema.identifier, expected_revision=revision)
    assert applied == {"schema": "crm_leads", "pending": [], "installed": [1], "applied": [1]}
    assert catalog.plan_revision(schema, applied) != revision
    with pytest.raises(ProfileCatalogConflict):
        catalog.apply(schema.identifier, expected_revision=revision)
    assert catalog.apply(schema.identifier)["applied"] == []


@pytest.mark.parametrize("filename", ["schema.toml", "migrations/0001-inicial.toml"])
def test_stale_source_does_not_create_a_database(tmp_path, filename):
    path = source(tmp_path) / filename
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    revision = catalog.plan_revision(schema, catalog.plan(schema))
    path.write_bytes(path.read_bytes() + b"\n# editado\n")
    with pytest.raises(ProfileCatalogConflict):
        catalog.apply(schema.identifier, expected_revision=revision)
    assert not catalog.storage.exists()


def test_confirmation_rechecks_sources_after_begin_immediate(tmp_path, monkeypatch):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    revision = catalog.plan_revision(schema, catalog.plan(schema))
    connect = sqlite3.connect

    def connect_with_concurrent_edit(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(lambda sql: source(tmp_path, second=True) if sql == "BEGIN IMMEDIATE" else None)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect_with_concurrent_edit)
    with pytest.raises(ProfileCatalogConflict):
        catalog.apply(schema.identifier, expected_revision=revision)
    with closing(connect(catalog.database(schema.identifier))) as connection:
        assert not connection.execute("SELECT name FROM sqlite_master").fetchall()


def test_concurrent_confirmations_cannot_apply_a_batch_twice(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.apply("crm_leads")
    indexed_source(tmp_path)
    schema = catalog.get("crm_leads")
    revision = catalog.plan_revision(schema, catalog.plan(schema))
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(catalog.apply, schema.identifier, expected_revision=revision) for _ in range(2)]
    assert [attempt.result()["applied"] for attempt in attempts if not attempt.exception()] == [[2, 3]]
    assert sum(isinstance(attempt.exception(), ProfileCatalogConflict) for attempt in attempts) == 1
    assert catalog.validate_integrity(schema)["installed"] == [1, 2, 3]


def test_failed_unique_index_rolls_back_the_entire_batch_and_preserves_records(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.apply("crm_leads")
    path = catalog.database("crm_leads")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executemany("INSERT INTO leads VALUES (?, 'Ana', 'new')", [("a",), ("b",)])
    indexed_source(tmp_path)
    schema = catalog.get("crm_leads")
    before = catalog.plan(schema)
    assert before["pending"] == [2, 3]
    with pytest.raises(DataTablesError) as exc:
        catalog.apply(schema.identifier, expected_revision=catalog.plan_revision(schema, before))
    assert "Ana" not in str(exc.value) and str(tmp_path) not in str(exc.value)
    assert catalog.validate_integrity(schema) == before
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT * FROM leads ORDER BY id").fetchall() == [("a", "Ana", "new"), ("b", "Ana", "new")]


@pytest.mark.parametrize("sql,match", [
    ("DELETE FROM __onmyoji_schema_migrations WHERE version=1", "lacunas"),
    ("INSERT INTO __onmyoji_schema_migrations VALUES (4, 'extra', 'x')", "sem fonte"),
    ("UPDATE __onmyoji_schema_migrations SET checksum='x' WHERE version=2", "alterada"),
    ("UPDATE __onmyoji_schema_migrations SET filename='outro' WHERE version=1", "renomeada"),
    ("DROP TABLE __onmyoji_schema_migrations; CREATE VIEW __onmyoji_schema_migrations AS SELECT 1", "Histórico"),
    ("ALTER TABLE leads RENAME COLUMN name TO nome", "estrutura"),
    ("DROP TABLE leads", "estrutura"),
    ("DROP INDEX idx_leads_name_status", "índice"),
    ("DROP INDEX idx_leads_name_status; CREATE UNIQUE INDEX idx_leads_name_status ON leads(status, name)", "índice"),
    ("DROP INDEX idx_leads_name_status; CREATE INDEX idx_leads_name_status ON leads(name, status)", "índice"),
])
def test_history_or_installed_structure_mismatch_blocks_planning_and_writes(tmp_path, sql, match):
    indexed_source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    catalog.apply(schema.identifier)
    path = catalog.database(schema.identifier)
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(sql)
    before = path.read_bytes()
    with pytest.raises(DataTablesError, match=match):
        catalog.plan(schema)
    with pytest.raises(DataTablesError, match=match):
        catalog.apply(schema.identifier)
    assert path.read_bytes() == before


def test_unreadable_database_is_not_replaced_or_disclosed(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    catalog.storage.mkdir(parents=True)
    path = catalog.database(schema.identifier)
    path.write_bytes(b"conteudo reservado")
    for action, argument in ((catalog.plan, schema), (catalog.validate_integrity, schema), (catalog.apply, schema.identifier)):
        with pytest.raises(DataTablesError) as exc:
            action(argument)
        assert str(tmp_path) not in str(exc.value) and "reservado" not in str(exc.value)
    assert path.read_bytes() == b"conteudo reservado"


def test_discovery_uses_the_same_bytes_for_parsing_and_checksum(tmp_path, monkeypatch):
    directory = source(tmp_path)
    migration = directory / "migrations/0001-inicial.toml"
    descriptor = directory / "schema.toml"
    original = {path: path.read_bytes() for path in (descriptor, migration)}
    read = Path.read_bytes
    reads = []

    def read_then_replace(path):
        content = read(path)
        if path in original:
            reads.append(path)
            path.write_bytes(b"alterado = true")
        return content

    monkeypatch.setattr(Path, "read_bytes", read_then_replace)
    schema = SchemaCatalog(tmp_path).get("crm_leads")
    assert reads == [descriptor, migration]
    assert schema.descriptor_checksum == sha256(original[descriptor]).hexdigest()
    assert schema.migrations[0]["checksum"] == sha256(original[migration]).hexdigest()
    assert schema.migrations[0]["operations"][0]["table"] == "leads"


def test_bad_sources_are_reported_independently_and_never_disclose_paths(tmp_path):
    directory = source(tmp_path)
    for name in ("errado", "id inválido"):
        invalid = directory.parent / name
        invalid.mkdir()
        (invalid / "schema.toml").write_bytes(b"\xff")
    catalog = SchemaCatalog(tmp_path)
    schemas, errors = catalog.inspect_sources()
    assert set(schemas) == {"crm_leads"}
    assert len(errors) == 2 and "errado" in errors
    assert any(re.fullmatch("source-[0-9a-f]{16}", key) for key in errors)
    assert str(tmp_path) not in str(errors) and "id inválido" not in str(errors)
    assert catalog.inspect_sources()[1] == errors
    with pytest.raises(DataTablesError):
        catalog.discover()
    with pytest.raises(DataTablesError):
        catalog.get("errado")
    assert catalog.get("crm_leads") == schemas["crm_leads"]
    assert catalog.apply("crm_leads")["applied"] == [1]


def test_duplicate_schema_never_chooses_a_winner(tmp_path):
    directory = source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    for skill in ("outra", "terceira"):
        shutil.copytree(directory, catalog.source / skill / "schemas/crm_leads")
        schemas, errors = catalog.inspect_sources()
        assert not schemas and set(errors) == {"crm_leads"}
        with pytest.raises(DataTablesError, match="mais de uma vez"):
            catalog.apply("crm_leads")
        assert not catalog.storage.exists()


def _link_directory(target: Path, link: Path) -> None:
    if os.name == "nt":
        from _winapi import CreateJunction
        CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("relative", [
    "shikigami-skills", "shikigami-skills/crm", "shikigami-skills/crm/schemas",
    "shikigami-skills/crm/schemas/crm_leads", "shikigami-skills/crm/schemas/crm_leads/migrations",
])
def test_discovery_never_follows_linked_source_directories(tmp_path, relative):
    external = tmp_path / "externa"
    original = source(external)
    root = tmp_path / "instance"
    link = root / relative
    link.parent.mkdir(parents=True)
    if link.name == "migrations":
        shutil.copyfile(original / "schema.toml", link.parent / "schema.toml")
    _link_directory(external / relative, link)
    catalog = SchemaCatalog(root)
    schemas, errors = catalog.inspect_sources()
    assert not schemas and errors
    with pytest.raises(DataTablesError, match="links"):
        catalog.discover()
    with pytest.raises(DataTablesError):
        catalog.apply("crm_leads")
    assert not catalog.storage.exists()


@pytest.mark.parametrize("filename", ["schema.toml", "migrations/0001-inicial.toml"])
def test_discovery_rejects_linked_files(tmp_path, filename):
    file = source(tmp_path) / filename
    (tmp_path / "alias").hardlink_to(file)
    with pytest.raises(DataTablesError, match="links"):
        SchemaCatalog(tmp_path).get("crm_leads")


def test_storage_is_checked_again_if_redirected_after_discovery(tmp_path):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    schema = catalog.get("crm_leads")
    outside = tmp_path / "externa"
    outside.mkdir()
    catalog.storage.parent.mkdir(parents=True)
    _link_directory(outside, catalog.storage)
    with pytest.raises(DataTablesError):
        catalog.plan(schema)
    with pytest.raises(DataTablesError):
        catalog.apply(schema.identifier)
    assert not list(outside.iterdir())


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_database_and_sidecars_must_be_regular_local_files(tmp_path, suffix):
    source(tmp_path)
    catalog = SchemaCatalog(tmp_path)
    catalog.storage.mkdir(parents=True)
    path = catalog.database("crm_leads")
    target = tmp_path / "externo"
    target.write_bytes(b"preservado")
    path.with_name(path.name + suffix).hardlink_to(target)
    with pytest.raises(DataTablesError):
        catalog.apply("crm_leads")
    assert target.read_bytes() == b"preservado"


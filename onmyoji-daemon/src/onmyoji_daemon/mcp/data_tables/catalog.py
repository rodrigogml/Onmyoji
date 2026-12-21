"""Descoberta, validação e instalação administrativa de schemas declarativos."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
import stat
import tomllib
from typing import Any

from ...instance import shikigami_skills_path
from ...state_layout import managed_state_path
from ..artifacts import ArtifactPathError, reject_links
from ..configuration import ProfileCatalogConflict, profile_catalog_revision


NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
MIGRATION = re.compile(r"^(\d{4,})-([a-z0-9]+(?:-[a-z0-9]+)*)\.toml$")
TYPES = {"text": "TEXT", "integer": "INTEGER", "real": "REAL", "boolean": "INTEGER", "date": "TEXT", "datetime": "TEXT", "json": "TEXT"}
OPERATIONS = {"create", "get", "list", "update", "upsert", "delete", "search"}


class DataTablesError(ValueError):
    """Erro seguro de catálogo, migration ou armazenamento de tabelas."""


@dataclass(frozen=True)
class Schema:
    identifier: str
    title: str
    description: str
    directory: Path
    migrations: tuple[dict[str, Any], ...]
    descriptor_checksum: str = ""


def _name(value: object, label: str) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise DataTablesError(f"{label} deve usar letras minúsculas, números e sublinhado, iniciando por letra.")
    return value


def _text(value: object, label: str, maximum: int = 500) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise DataTablesError(f"{label} é obrigatório e deve ter até {maximum} caracteres.")
    return value.strip()


def _local(path: Path) -> int | None:
    """Examina cada componente antes de entrar nele, inclusive junctions e links quebrados."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise DataTablesError("Schemas e bancos não podem usar links simbólicos ou junctions.")
    if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        raise DataTablesError("Schemas e bancos não podem compartilhar arquivos por links físicos.")
    return info.st_mode


def _directory(path: Path) -> bool:
    mode = _local(path)
    return mode is not None and stat.S_ISDIR(mode)


def _snapshot(path: Path, label: str) -> tuple[dict[str, Any], str]:
    """Interpreta e identifica exatamente os mesmos bytes, mesmo se o arquivo for substituído."""
    if not stat.S_ISREG(_local(path) or 0):
        raise DataTablesError(f"{label} deve ser um arquivo regular.")
    try:
        content = path.read_bytes()
        return tomllib.loads(content.decode("utf-8")), sha256(content).hexdigest()
    except (OSError, ValueError, RecursionError) as error:
        raise DataTablesError(f"Não foi possível ler {label}. Confira o TOML e a codificação UTF-8.") from error


def _index_name(operation: dict[str, Any]) -> str:
    default = f"idx_{operation['table']}_{'_'.join(operation['columns'])}"
    return _name(operation.get("name") or default, "index")


def _default_sql(column: dict[str, Any]) -> str:
    """Formata um literal do tipo declarado. O SQLite não aceita parâmetros em DEFAULT."""
    value, kind = column["default"], column["type"]
    invalid = DataTablesError("Valor padrão incompatível com o tipo ou as restrições da coluna.")
    if isinstance(column.get("enum"), list) and value not in column["enum"]:
        raise invalid
    if kind == "boolean" and type(value) is bool:
        return "1" if value else "0"
    if kind in {"integer", "real"} and type(value) is int and -(2**63) <= value < 2**63:
        return str(value)
    if kind == "real" and type(value) is float and isfinite(value):
        return str(value)
    if kind == "json":
        try:
            value = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError, RecursionError) as error:
            raise invalid from error
    elif kind not in {"text", "date", "datetime"}:
        raise invalid
    if not isinstance(value, str) or "\0" in value:
        raise invalid
    if isinstance(column.get("max_length"), int) and len(value) > column["max_length"]:
        raise invalid
    return "'" + value.replace("'", "''") + "'"


def _column_name(column: dict[str, Any]) -> str:
    name = _name(column.get("name"), "column")
    if not isinstance(column.get("type"), str) or column["type"] not in TYPES:
        raise DataTablesError("Tipo de coluna inválido.")
    if any(type(column.get(flag, False)) is not bool for flag in ("required", "primary_key", "unique")):
        raise DataTablesError("As restrições da coluna devem ser booleanas.")
    if "default" in column:
        _default_sql(column)
    return name


class SchemaCatalog:
    """Lê schemas somente da definição versionada do Shikigami."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.source = shikigami_skills_path(self.root)
        self.storage = managed_state_path(self.root, "mcp", "data-tables", legacy=("configs/mcp/data-tables",))

    def inspect_sources(self) -> tuple[dict[str, Schema], dict[str, str]]:
        """Isola fontes inválidas por id. Erros sem id usam uma chave opaca fora do espaço de nomes."""
        schemas: dict[str, Schema] = {}
        errors: dict[str, str] = {}

        def key(path: Path) -> str:
            relative = path.relative_to(self.source).as_posix()
            return "source-" + sha256(relative.encode("utf-8", errors="surrogatepass")).hexdigest()[:16]

        def message(error: Exception) -> str:
            return str(error) if isinstance(error, DataTablesError) else "Não foi possível ler a fonte de schemas."

        try:
            skills = sorted(self.source.iterdir()) if _directory(self.source) else []
        except (OSError, DataTablesError) as error:
            return {}, {key(self.source): message(error)}
        for skill in skills:
            try:
                folder = skill / "schemas"
                if not _directory(skill) or not _directory(folder):
                    continue
                directories = sorted(folder.iterdir())
            except (OSError, DataTablesError) as error:
                errors[key(skill)] = message(error)
                continue
            for directory in directories:
                identifier = directory.name if NAME.fullmatch(directory.name) else key(directory)
                try:
                    descriptor = directory / "schema.toml"
                    if not _directory(directory) or _local(descriptor) is None:
                        continue
                    if identifier in schemas or identifier in errors:
                        raise DataTablesError(f"O schema {identifier} foi declarado mais de uma vez.")
                    schemas[identifier] = self._read(descriptor)
                except (OSError, DataTablesError) as error:
                    schemas.pop(identifier, None)
                    errors[identifier] = message(error)
        return schemas, errors

    def discover(self) -> dict[str, Schema]:
        schemas, errors = self.inspect_sources()
        if errors:
            raise DataTablesError(next(iter(errors.values())))
        return schemas

    def get(self, identifier: object) -> Schema:
        value = _name(identifier, "schema")
        schemas, errors = self.inspect_sources()
        if value in errors:
            raise DataTablesError(errors[value])
        schema = schemas.get(value)
        if schema is None: raise DataTablesError("Schema não encontrado nas skills do Shikigami.")
        return schema

    def database(self, identifier: str) -> Path:
        _name(identifier, "schema")
        path = self.storage / f"{identifier}.sqlite3"
        try:
            reject_links(self.storage)
            for suffix in ("", "-wal", "-shm", "-journal"):
                mode = _local(path.with_name(path.name + suffix))
                if mode is not None and not stat.S_ISREG(mode):
                    raise DataTablesError("O banco do schema e seus arquivos auxiliares devem ser arquivos regulares.")
        except (ArtifactPathError, OSError) as error:
            raise DataTablesError("O banco do schema deve permanecer em state/mcp/data-tables sem redirecionamentos.") from error
        return path

    def _read(self, descriptor: Path) -> Schema:
        data, descriptor_checksum = _snapshot(descriptor, "schema.toml")
        if type(data.get("schema_format")) is not int or data["schema_format"] != 1:
            raise DataTablesError("schema_format deve ser 1.")
        identifier = _name(data.get("id"), "id")
        if descriptor.parent.name != identifier: raise DataTablesError("O diretório do schema deve ter o mesmo nome do id.")
        migrations_dir = descriptor.parent / "migrations"
        if not _directory(migrations_dir): raise DataTablesError(f"O schema {identifier} não possui migrations.")
        migrations: list[dict[str, Any]] = []
        for file in sorted(migrations_dir.glob("*.toml")):
            match = MIGRATION.fullmatch(file.name)
            if not match: raise DataTablesError("Nome de migration inválido; use NNNN-descricao.toml.")
            migration, checksum = _snapshot(file, file.name)
            version = int(match.group(1))
            if migration.get("schema_id") != identifier or type(migration.get("migration_version")) is not int or migration["migration_version"] != version:
                raise DataTablesError(f"A migration {file.name} não corresponde ao schema ou à versão declarada.")
            operations = migration.get("operations")
            if not isinstance(operations, list) or not operations: raise DataTablesError(f"A migration {file.name} não possui operações.")
            migrations.append({"version": version, "filename": file.name, "checksum": checksum, "operations": operations})
        migrations.sort(key=lambda item: item["version"])
        if not migrations or [item["version"] for item in migrations] != list(range(1, len(migrations) + 1)):
            raise DataTablesError("As migrations devem iniciar em 0001 e não podem ter lacunas.")
        schema = Schema(identifier, _text(data.get("title"), "title", 120), _text(data.get("description"), "description", 400),
                        descriptor.parent, tuple(migrations), descriptor_checksum)
        self.definition(schema)
        return schema

    def definition(self, schema: Schema) -> dict[str, dict[str, Any]]:
        tables: dict[str, dict[str, Any]] = {}
        for migration in schema.migrations:
            for operation in migration["operations"]:
                if not isinstance(operation, dict): raise DataTablesError("Operação de migration inválida.")
                kind = operation.get("type")
                if kind == "create_table":
                    table = _name(operation.get("table"), "table")
                    if table in tables: raise DataTablesError(f"A tabela {table} já existe.")
                    columns = operation.get("columns")
                    allowed = operation.get("operations")
                    if (not isinstance(columns, list) or not columns or not isinstance(allowed, list) or not allowed
                            or not all(isinstance(value, str) and value in OPERATIONS for value in allowed)):
                        raise DataTablesError("create_table exige colunas e operações permitidas.")
                    parsed: dict[str, dict[str, Any]] = {}
                    for column in columns:
                        if not isinstance(column, dict): raise DataTablesError("Coluna inválida.")
                        name = _column_name(column)
                        if name in parsed:
                            raise DataTablesError("Coluna duplicada.")
                        parsed[name] = dict(column)
                    if sum(bool(column.get("primary_key")) for column in parsed.values()) != 1: raise DataTablesError("Cada tabela deve ter exatamente uma chave primária.")
                    tables[table] = {"columns": parsed, "operations": set(allowed), "indexes": []}
                elif kind == "add_column":
                    table = _name(operation.get("table"), "table"); column = operation.get("column")
                    if table not in tables or not isinstance(column, dict): raise DataTablesError("add_column inválido.")
                    name = _column_name(column)
                    if name in tables[table]["columns"] or column.get("primary_key") or column.get("unique"):
                        raise DataTablesError("Coluna inválida ou duplicada.")
                    tables[table]["columns"][name] = dict(column)
                elif kind == "create_index":
                    table = _name(operation.get("table"), "table"); columns = operation.get("columns")
                    if table not in tables or not isinstance(columns, list) or not columns or any(_name(value, "column") not in tables[table]["columns"] for value in columns): raise DataTablesError("Índice inválido.")
                    _index_name(operation)
                    tables[table]["indexes"].append(dict(operation))
                else: raise DataTablesError("Tipo de migration não suportado.")
        return tables

    def plan(self, schema: Schema) -> dict[str, Any]:
        """Consulta histórico e estrutura declarada sem criar o banco nem a tabela de controle."""
        return self._read_plan(schema, integrity=False)

    def validate_integrity(self, schema: Schema) -> dict[str, Any]:
        """Acrescenta a verificação física do SQLite à consulta administrativa explícita."""
        return self._read_plan(schema, integrity=True)

    def _read_plan(self, schema: Schema, *, integrity: bool) -> dict[str, Any]:
        path = self.database(schema.identifier)
        try:
            if not path.exists():
                return self._plan(schema, None)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
                connection.execute("BEGIN")
                if integrity and connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise DataTablesError("A verificação de integridade do SQLite encontrou inconsistências.")
                return self._plan(schema, connection)
        except (OSError, sqlite3.Error) as error:
            raise DataTablesError("Não foi possível verificar o banco do schema. Confira a integridade e as permissões.") from error

    def _plan(self, schema: Schema, connection: sqlite3.Connection | None) -> dict[str, Any]:
        installed: list[int] = []
        if connection is not None:
            history = connection.execute("SELECT type FROM sqlite_master WHERE name='__onmyoji_schema_migrations'").fetchone()
            if history is not None:
                if history != ("table",):
                    raise DataTablesError("Histórico de migrations inválido.")
                rows = connection.execute("SELECT version, filename, checksum FROM __onmyoji_schema_migrations ORDER BY version")
                for expected, (version, filename, checksum) in enumerate(rows, start=1):
                    if type(version) is not int or version != expected:
                        raise DataTablesError("O histórico de migrations deve iniciar em 0001 e não pode ter lacunas ou duplicatas.")
                    if version > len(schema.migrations):
                        raise DataTablesError("O banco contém migration sem fonte correspondente.")
                    item = schema.migrations[version - 1]
                    if (filename, checksum) != (item["filename"], item["checksum"]):
                        raise DataTablesError("Uma migration já aplicada foi alterada, removida ou renomeada.")
                    installed.append(version)
                if installed:
                    self._verify_structure(connection, replace(schema, migrations=schema.migrations[:len(installed)]))
            if not installed and connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' AND name != '__onmyoji_schema_migrations' LIMIT 1"
            ).fetchone():
                raise DataTablesError("O banco contém estruturas sem histórico de migrations. Verifique a origem do banco.")
        pending = [item["version"] for item in schema.migrations[len(installed):]]
        return {"schema": schema.identifier, "pending": pending, "installed": installed}

    def _verify_structure(self, connection: sqlite3.Connection, installed: Schema) -> None:
        """Confere só as versões já instaladas, mesmo se houver alterações pendentes."""
        for table, definition in self.definition(installed).items():
            expected = [
                (name, TYPES[column["type"]], column.get("required") is True, column.get("primary_key") is True)
                for name, column in definition["columns"].items()
            ]
            columns = connection.execute('SELECT name, type, "notnull", pk FROM pragma_table_info(?) ORDER BY cid', (table,))
            if columns.fetchall() != expected:
                raise DataTablesError(f"A estrutura da tabela {table} diverge das migrations instaladas.")
            if definition["indexes"]:
                indexes = dict(connection.execute('SELECT name, "unique" FROM pragma_index_list(?) WHERE partial=0', (table,)))
                for index in definition["indexes"]:
                    name = _index_name(index)
                    names = connection.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno", (name,))
                    if indexes.get(name) != (index.get("unique") is True) or [row[0] for row in names] != index["columns"]:
                        raise DataTablesError(f"O índice {name} diverge das migrations instaladas.")

    @staticmethod
    def plan_revision(schema: Schema, plan: dict[str, Any]) -> str:
        """Vincula a confirmação à skill, à fonte exibida e às versões observadas no banco."""
        return profile_catalog_revision({
            "id": schema.identifier, "skill": schema.directory.parents[1].name, "title": schema.title,
            "description": schema.description, "descriptor": schema.descriptor_checksum,
            "migrations": [(item["version"], item["filename"], item["checksum"]) for item in schema.migrations],
            "installed": plan["installed"], "pending": plan["pending"],
        })

    def _check_revision(self, schema: Schema, plan: dict[str, Any], expected_revision: str | None) -> None:
        if expected_revision is not None and self.plan_revision(schema, plan) != expected_revision:
            raise ProfileCatalogConflict("O schema ou o plano de migrations mudou. Revise as alterações antes de aplicar.")

    def apply(self, identifier: object, *, expected_revision: str | None = None) -> dict[str, Any]:
        """Revalida a confirmação sob a trava do SQLite e aplica o lote em uma única transação."""
        value = _name(identifier, "schema")
        path = self.database(value)
        try:
            mode = "rw"
            if not path.exists():
                # Uma confirmação já vencida não deve sequer criar um arquivo SQLite vazio.
                schema = self.get(value)
                self._check_revision(schema, self._plan(schema, None), expected_revision)
                self.storage.mkdir(parents=True, exist_ok=True)
                path = self.database(value)
                mode = "rwc"
            with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as connection, connection:
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("BEGIN IMMEDIATE")
                schema = self.get(value)
                plan = self._plan(schema, connection)
                self._check_revision(schema, plan, expected_revision)
                if not plan["pending"]:
                    return {**plan, "applied": []}
                connection.execute("CREATE TABLE IF NOT EXISTS __onmyoji_schema_migrations(version INTEGER PRIMARY KEY, filename TEXT NOT NULL, checksum TEXT NOT NULL)")
                for migration in schema.migrations[len(plan["installed"]):]:
                    self._apply_operations(connection, migration["operations"])
                    connection.execute("INSERT INTO __onmyoji_schema_migrations VALUES(?,?,?)", (migration["version"], migration["filename"], migration["checksum"]))
                return {**self._plan(schema, connection), "applied": plan["pending"]}
        except (OSError, sqlite3.Error) as error:
            raise DataTablesError("Não foi possível aplicar as migrations. Confira a estrutura, a integridade e as permissões do banco.") from error

    def _apply_operations(self, connection: sqlite3.Connection, operations: list[dict[str, Any]]) -> None:
        for operation in operations:
            kind = operation["type"]
            table = _name(operation["table"], "table")
            if kind == "create_table":
                definitions = ", ".join(self._column_sql(column) for column in operation["columns"])
                connection.execute(f'CREATE TABLE "{table}" ({definitions})')
            elif kind == "add_column":
                connection.execute(f'ALTER TABLE "{table}" ADD COLUMN {self._column_sql(operation["column"])}')
            elif kind == "create_index":
                columns = [_name(value, "column") for value in operation["columns"]]
                index = _index_name(operation)
                unique = "UNIQUE " if operation.get("unique") is True else ""
                quoted = ", ".join(f'"{value}"' for value in columns)
                connection.execute(f'CREATE {unique}INDEX "{index}" ON "{table}" ({quoted})')
            else:
                raise DataTablesError("Operação de migração não suportada.")

    @staticmethod
    def _column_sql(column: dict[str, Any]) -> str:
        name = _name(column.get("name"), "column"); kind = TYPES[column["type"]]
        parts = [f'"{name}"', kind]
        if column.get("primary_key") is True: parts.append("PRIMARY KEY")
        if column.get("required") is True: parts.append("NOT NULL")
        if column.get("unique") is True: parts.append("UNIQUE")
        if "default" in column: parts.extend(["DEFAULT", _default_sql(column)])
        return " ".join(parts)

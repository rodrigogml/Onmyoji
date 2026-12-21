"""Administração local dos schemas pelo setup e pela WebUI, sem acesso a registros."""
from __future__ import annotations

from ..configuration import McpConfiguration, ProfileCatalogConflict, profile_catalog_revision
from ..reconciliation import McpReconciliation
from .catalog import DataTablesError, Schema, SchemaCatalog


def _operation_label(operation: dict) -> str:
    table = operation["table"]
    if operation["type"] == "create_table":
        columns = ", ".join(column["name"] for column in operation["columns"])
        return f"Criar tabela {table} ({columns})"
    if operation["type"] == "add_column":
        return f"Adicionar coluna {operation['column']['name']} à tabela {table}"
    columns = ", ".join(operation["columns"])
    kind = "índice único" if operation.get("unique") is True else "índice"
    return f"Criar {kind} em {table} ({columns})"


class SchemaAdministration:
    """Coordena a revisão das opções locais e a do plano de cada schema separadamente.

    A instalação altera somente o banco. A publicação e a autorização do workflow
    são escolhas independentes do operador e continuam no TOML da instância.
    """

    def __init__(self, config: McpConfiguration, expected_revision: str | None = None):
        self.config = config
        self.state = config.data_tables()
        self.revision = profile_catalog_revision(self.state)
        if expected_revision is not None and expected_revision != self.revision:
            raise ProfileCatalogConflict("As configurações das tabelas mudaram. Reabra o catálogo antes de continuar.")
        self.catalog = SchemaCatalog(config.root)

    def _entry(self, identifier: str, schema: Schema | None, error: str = "") -> dict:
        """Mantém fontes ausentes ou inválidas visíveis para que possam ser desativadas."""
        enabled = self.state["schemas"].get(identifier, {}).get("enabled", False)
        row = {
            "id": identifier, "enabled": enabled, "title": identifier, "description": "", "skill": "",
            "installed": [], "pending": [], "tables": [], "migrations": [],
        }
        if schema is not None:
            row.update(title=schema.title, description=schema.description, skill=schema.directory.parent.parent.name)
            try:
                plan = self.catalog.plan(schema)
            except DataTablesError as problem:
                error = str(problem)
            else:
                row.update(installed=plan["installed"], pending=plan["pending"], error="",
                           plan_revision=self.catalog.plan_revision(schema, plan),
                           tables=sorted(self.catalog.definition(schema)))
                installed = set(plan["installed"])
                row["migrations"] = [
                    {"version": item["version"], "filename": item["filename"],
                     "installed": item["version"] in installed,
                     "operations": [_operation_label(op) for op in item["operations"]]}
                    for item in schema.migrations
                ]
                return row
        row["error"] = error or "A definição deste schema não foi encontrada nas skills do Shikigami."
        row["plan_revision"] = profile_catalog_revision(row)
        return row

    def status(self) -> dict:
        schemas, errors = self.catalog.inspect_sources()
        identifiers = sorted(schemas.keys() | errors.keys() | self.state["schemas"].keys())
        return {
            "revision": self.revision, "schema_authoring_enabled": self.state["schema_authoring_enabled"],
            "schemas": [self._entry(key, schemas.get(key), errors.get(key, "")) for key in identifiers],
        }

    def _review(self, identifier: str, expected: str, *, disabling: bool = False) -> dict:
        schemas, errors = self.catalog.inspect_sources()
        if identifier not in schemas and identifier not in errors and identifier not in self.state["schemas"]:
            raise DataTablesError("Schema não encontrado. Atualize o catálogo.")
        entry = self._entry(identifier, schemas.get(identifier), errors.get(identifier, ""))
        if entry["plan_revision"] != expected:
            raise ProfileCatalogConflict("O plano do schema mudou. Reabra os detalhes e confira as migrações.")
        if entry["error"] and not disabling:
            raise DataTablesError(entry["error"])
        return entry

    def apply(self, identifier: str, plan_revision: str) -> str:
        """Aplica somente o plano aprovado. Uma atualização preserva a opção de ativação."""
        with McpReconciliation(self.config.root).configuration_update() as mark_pending:
            if profile_catalog_revision(self.config.data_tables()) != self.revision:
                raise ProfileCatalogConflict("As configurações das tabelas mudaram. Reabra o catálogo antes de continuar.")
            entry = self._review(identifier, plan_revision)
            if not entry["pending"]:
                return "O schema já está atualizado."
            if entry["enabled"]:
                mark_pending()
            self.catalog.apply(identifier, expected_revision=plan_revision)
        verb = "atualizado" if entry["installed"] else "instalado"
        state = "ativo" if entry["enabled"] else "inativo"
        return f"Schema {identifier} {verb} e permanece {state}."

    def set_enabled(self, identifier: str, plan_revision: str, enabled: bool) -> str:
        """Uma definição com pendências pode ser retirada de uso a qualquer momento."""
        def check() -> None:
            entry = self._review(identifier, plan_revision, disabling=not enabled)
            if enabled and entry["pending"]:
                raise DataTablesError("Aplique as migrações pendentes antes de ativar o schema.")
            if entry["enabled"] == enabled:
                raise DataTablesError("O schema já está nesse estado. Atualize o catálogo.")

        state = {**self.state, "schemas": {**self.state["schemas"], identifier: {"enabled": enabled}}}
        self.config.save_data_tables(state, expected_revision=self.revision, check_plan=check)
        return f"Schema {identifier} ativado." if enabled else f"Schema {identifier} inativado. Os dados foram preservados."

    def set_authoring(self, enabled: bool) -> str:
        state = {**self.state, "schema_authoring_enabled": enabled}
        self.config.save_data_tables(state, expected_revision=self.revision)
        return "Autoria de schemas habilitada." if enabled else "Autoria de schemas desabilitada."

    def validate(self, identifier: str, plan_revision: str) -> str:
        """Confere a definição e, se instalado, o histórico e a integridade do banco local."""
        self._review(identifier, plan_revision)
        schema = self.catalog.get(identifier)
        plan = self.catalog.validate_integrity(schema)
        if self.catalog.plan_revision(schema, plan) != plan_revision:
            raise ProfileCatalogConflict("O plano mudou durante a validação. Reabra o catálogo e tente novamente.")
        if not plan["installed"]:
            return f"Definição de {identifier} válida. O schema ainda não foi instalado."
        if plan["pending"]:
            pending = ", ".join(str(version) for version in plan["pending"])
            return f"Schema {identifier} íntegro. Versões pendentes de instalação · {pending}."
        return f"Schema {identifier} íntegro e atualizado."

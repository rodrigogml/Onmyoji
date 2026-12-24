"""Descoberta MCP e validação do contrato da rodada, sem acesso ao histórico do chat."""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
from typing import TYPE_CHECKING

from .manifest import Package, SpecialistError, SpecialistInvocation, WorkContract

if TYPE_CHECKING:
    from .catalog import SpecialistCatalog


class ContractError(SpecialistError):
    """Erro de contrato com campo e regra para correção, sem reproduzir os valores recebidos."""

    def __init__(self, code: str, field: str, rule: str, message: str):
        super().__init__(code, message)
        self.field, self.rule = field, rule


def _unique(pairs: list) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Chave JSON repetida.")
    return result


def _decode(raw: str | bytes) -> dict:
    value = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError
    # JSON do Python admite NaN, Infinity, números que estouram o float e substitutos Unicode isolados.
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def _local_references(schema: dict) -> bool:
    """Aceita apenas ponteiros para o próprio documento. O catálogo não consulta a rede nem outros arquivos."""
    nodes = [schema]
    references = set()
    while nodes:
        item = nodes.pop()
        if isinstance(item, list):
            nodes.extend(item)
        elif isinstance(item, dict):
            nodes.extend(item.values())
            if any(isinstance(item.get(k), str) for k in ("$dynamicRef", "$recursiveRef")):
                return False
            if isinstance(item.get("$ref"), str):
                references.add(item["$ref"])
    if references:
        if any(not ref.startswith("#/") for ref in references):
            return False
        try:
            from referencing import Registry
            from referencing.exceptions import Unresolvable
            from referencing.jsonschema import DRAFT202012
        except ImportError:
            # Instalações antigas do jsonschema não oferecem registro local isolado.
            return False
        resolver = Registry().resolver_with_root(DRAFT202012.create_resource(schema))
        try:
            for reference in references:
                if not isinstance(resolver.lookup(reference).contents, (dict, bool)):
                    return False
        except Unresolvable:
            return False
    return True


def _supports_work(result: dict, contract: WorkContract, validator) -> bool:
    """Reconhece o ramo completed correspondente em uma saída compartilhada por vários trabalhos."""
    if not isinstance(result, dict) or result.get("type") != "object" or "status" not in result.get("required", ()):
        return False
    fields = result.get("properties", {})
    if "status" not in fields or "outcome" not in fields:
        return False
    status = validator.evolve(schema=fields["status"])
    outcome = validator.evolve(schema=fields["outcome"])
    outputs = fields.get("outputs")
    if isinstance(outputs, dict) and set(outputs.get("required", ())) - dict(contract.outputs).keys():
        return False
    return status.is_valid("completed") and any(outcome.is_valid(key) for key, _ in contract.outcomes)


def _restriction(inputs: dict, output: dict, contract: WorkContract) -> str:
    from jsonschema import Draft202012Validator

    if not _local_references(inputs) or not _local_references(output):
        return "Use apenas referências internas ao esquema JSON."
    if not inputs.get("properties") and inputs.get("additionalProperties") is not False:
        return "Declare os campos de entrada ou um objeto vazio fechado."
    fields = output.get("properties", {})
    summary, result = fields.get("summary"), fields.get("result")
    if (not {"summary", "result"}.issubset(output.get("required", ())) or not isinstance(summary, dict)
            or summary.get("type") != "string" or not isinstance(result, dict)):
        return "O esquema de saída deve exigir summary textual e result estruturado."
    variants = result.get("anyOf") or result.get("oneOf") or [result]
    validator = Draft202012Validator(output)
    if not any(_supports_work(variant, contract, validator) for variant in variants):
        return "O esquema de saída deve admitir result.status completed e um outcome deste trabalho."
    return ""


def _work_details(package: Package, work: dict) -> dict:
    contract = package.contracts[work["work_id"]]
    inputs = output = None
    try:
        inputs = _decode(contract.input_schema)
        output = _decode(contract.output_schema)
        reason = _restriction(inputs, output, contract)
    except (ValueError, TypeError, RecursionError, OverflowError):
        reason = "Confira o JSON e as referências dos esquemas do trabalho."
    return {**{key: work[key] for key in ("work_id", "description", "category")},
            "input_schema": inputs, "output_schema": output,
            "outcomes": dict(contract.outcomes), "outputs": dict(contract.outputs),
            "delegatable": not reason, "manual_reason": f"Somente uso manual. {reason}" if reason else ""}


def manual_diagnostics(packages: dict[str, Package]) -> list[dict]:
    """A restrição se aplica à delegação do trabalho, sem remover o especialista do compositor."""
    return [{"path": str(package.directory), "code": "manual_only",
             "message": f"{work['work_id']} — {reason}"}
            for package in packages.values() for work in package.card["works"]
            if (reason := _work_details(package, work)["manual_reason"])]


def _card(source_id: str, package: Package) -> dict:
    fields = ("specialist_id", "name", "category", "description", "version", "revision")
    return {"source_id": source_id, **{key: package.card[key] for key in fields}}


def list_specialists(catalog: SpecialistCatalog, project: dict | None = None) -> dict:
    """O projeto vem do contexto autorizado da conversa, nunca dos parâmetros MCP."""
    enabled, packages = catalog.available(project)
    return {"enabled": enabled, "specialists": [_card(source, package) for source, package in packages]}


def _resolve(catalog: SpecialistCatalog, specialist_id: str, source_id: str, project: dict | None) -> Package:
    if source_id != "global" and (not project or source_id != project["id"]):
        raise ContractError("specialist_unavailable", "source_id", "catalog", "Origem indisponível nesta conversa.")
    for source, package in catalog.available(project)[1]:
        if source == source_id and package.card["specialist_id"] == specialist_id:
            return package
    raise ContractError("specialist_unavailable", "specialist_id", "catalog", "Especialista indisponível nesta origem.")


def get_specialist(catalog: SpecialistCatalog, specialist_id: str, source_id: str, project: dict | None = None) -> dict:
    package = _resolve(catalog, specialist_id, source_id, project)
    return {**_card(source_id, package), "works": [_work_details(package, work) for work in package.card["works"]]}


def _validate(value: dict, schema: dict, code: str) -> None:
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    try:
        error = next(validator.iter_errors(value), None)
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise ContractError(code, "$", "schema", "Não foi possível aplicar o esquema do trabalho.") from exc
    if error:
        field = error.json_path
        if error.validator == "required":
            field += "." + next(key for key in error.validator_value if key not in error.instance)
        raise ContractError(code, field, error.validator, f"JSON inválido em {field} pela regra {error.validator}.")


@dataclass(frozen=True)
class PreparedCall:
    """Preserva o contrato lido antes da execução até a validação da resposta desta rodada."""

    specialist: SpecialistInvocation
    work: dict

    @property
    def instructions(self) -> str:
        return self.specialist.instructions

    @property
    def input_schema(self) -> dict:
        return self.work["input_schema"]

    @property
    def output_schema(self) -> dict:
        return self.work["output_schema"]

    def validate_output(self, raw: str) -> dict:
        try:
            value = _decode(raw)
        except (ValueError, TypeError, RecursionError, OverflowError) as error:
            raise ContractError("invalid_output", "$", "json", "A resposta deve ser um objeto JSON válido.") from error
        _validate(value, self.output_schema, "invalid_output")
        result = value["result"]
        if not value["summary"].strip():
            raise ContractError("invalid_output", "$.summary", "required", "O resumo não pode ser vazio.")
        status = result.get("status") if isinstance(result, dict) else None
        if status == "completed":
            outcome, outputs = result.get("outcome"), result.get("outputs", {})
            if not isinstance(outcome, str) or outcome not in self.work["outcomes"]:
                raise ContractError("invalid_output", "$.result.outcome", "outcomes", "Resultado alheio ao trabalho.")
            if not isinstance(outputs, dict) or outputs.keys() - self.work["outputs"].keys():
                raise ContractError("invalid_output", "$.result.outputs", "outputs", "Saídas não declaradas no trabalho.")
        elif status == "needs_creator":
            message = result.get("message_to_creator")
            if not isinstance(message, str) or not message.strip():
                raise ContractError("invalid_output", "$.result.message_to_creator", "required", "Falta a pergunta.")
        elif status not in ("failed", "continue"):
            raise ContractError("invalid_output", "$.result.status", "enum", "Estado de execução desconhecido.")
        return value


def prepare_call(catalog: SpecialistCatalog, specialist_id: str, source_id: str, work_id: str,
                 inputs: dict, project: dict | None = None) -> PreparedCall:
    """Resolve novamente os arquivos vigentes e valida a entrada antes de reservar uma execução."""
    package = _resolve(catalog, specialist_id, source_id, project)
    work = next((w for w in package.card["works"] if w["work_id"] == work_id), None)
    if work is None:
        raise ContractError("specialist_work_unavailable", "work_id", "catalog", "Trabalho indisponível.")
    details = _work_details(package, work)
    if not details["delegatable"]:
        raise ContractError("manual_only", "work_id", "contract", details["manual_reason"])
    try:
        if _decode(json.dumps(inputs, ensure_ascii=False, allow_nan=False)) != inputs:
            raise ValueError
    except (ValueError, TypeError, RecursionError, OverflowError) as error:
        raise ContractError("invalid_input", "$", "json", "A entrada deve ser um objeto JSON válido.") from error
    _validate(inputs, details["input_schema"], "invalid_input")
    specialist = package.invocation(work_id, structured=True)
    if source_id != "global":
        specialist = replace(specialist, specialist_project_id=source_id)
    return PreparedCall(specialist, details)

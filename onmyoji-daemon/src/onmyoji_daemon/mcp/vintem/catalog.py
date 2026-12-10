"""Relaciona ferramentas Vintém aos seletores e contratos da API financeira."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from .errors import VintemError


@dataclass(frozen=True, eq=False)
class Operation:
    """Define o método, os seletores fixos e os argumentos publicados de uma ação."""

    route: str
    method: str
    description: str
    variant: tuple[str, int] | str | None = None
    query: dict = field(default_factory=dict)
    body: dict = field(default_factory=dict)
    only: tuple[str, ...] = ()
    omit: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    readonly: bool = False
    preview: str = ""
    grade_post: bool = False

    @property
    def writes(self) -> bool:
        return self.method != "GET" and not self.readonly


@lru_cache(maxsize=1)
def contract() -> dict:
    return json.loads(Path(__file__).with_name("api_inputs.json").read_text(encoding="utf-8"))


def _resolve(schema: dict) -> dict:
    if "$ref" in schema:
        return contract()["$defs"][schema["$ref"].split("/")[-1]]
    return schema


def _fields(schema: dict) -> tuple[dict, set[str]]:
    """Extrai a forma do objeto para o MCP. A validação usa o contrato completo."""
    schema = _resolve(schema)
    properties = dict(schema.get("properties", {}))
    required = set(schema.get("required", ()))
    for key in ("allOf", "anyOf", "oneOf"):
        if alternatives := schema.get(key):
            branches = [_fields(branch) for branch in alternatives]
            for fields, _ in branches:
                for name, definition in fields.items():
                    if name not in properties:
                        properties[name] = definition
                    elif key != "allOf" and properties[name] != definition:
                        previous = properties[name]
                        properties[name] = {"anyOf": [previous, definition]}
            requirements = [fields for _, fields in branches]
            required.update(set.union(*requirements) if key == "allOf" else set.intersection(*requirements))
    return properties, required


def _referenced_definitions(value: object) -> dict:
    definitions = {}

    def collect(node: object) -> None:
        if isinstance(node, dict):
            if reference := node.get("$ref"):
                name = reference.split("/")[-1]
                if name not in definitions:
                    definitions[name] = contract()["$defs"][name]
                    collect(definitions[name])
            for item in node.values():
                collect(item)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    collect(value)
    return definitions


def _object(properties: dict, required: set[str]) -> dict:
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = sorted(required)
    if definitions := _referenced_definitions(properties):
        schema["$defs"] = definitions
    return schema


def _query_contract(operation: Operation) -> dict:
    method = "GET" if operation.grade_post else operation.method
    return contract()["routes"][operation.route][method]


def _body_contract(operation: Operation) -> dict:
    definition = contract()["routes"][operation.route][operation.method]
    if isinstance(operation.variant, str):
        return definition["body_by_type"][operation.variant]
    body = definition["body"]
    if operation.variant is not None:
        key, index = operation.variant
        body = _resolve(body)[key][index]
    return body


@lru_cache(maxsize=None)
def input_schema(operation: Operation) -> dict:
    """Fornece propriedades tipadas sem expor seletores fixados pela ferramenta."""
    if operation.route == "extratos" and operation.method == "POST":
        return _object({
            "conta_id": {"$ref": "#/$defs/Id"},
            "arquivos": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 2048},
                         "minItems": 1, "maxItems": 20, "description": "Caminhos absolutos dos arquivos CSV a importar."},
            "vencimentos": {"type": "array", "items": {"anyOf": [{"$ref": "#/$defs/Data"}, {"const": ""}]}, "maxItems": 20,
                            "description": "Datas opcionais por arquivo de fatura em lote, na ordem dos CSVs."},
        }, {"conta_id", "arquivos"})
    if operation.method == "GET" or operation.grade_post:
        definition = _query_contract(operation)
        fields = definition.get("query", {})
        required = set(definition.get("required_query", ()))
        fixed = operation.query
    else:
        fields, required = _fields(_body_contract(operation))
        fixed = operation.body
    names = set(operation.only or fields) - set(operation.omit) - set(fixed)
    return _object({name: schema for name, schema in fields.items() if name in names}, (required & names) | set(operation.required))


@lru_cache(maxsize=None)
def _validator(operation: Operation, wire_body: bool) -> Draft202012Validator:
    if wire_body:
        schema = {"$defs": contract()["$defs"], "allOf": [_body_contract(operation)], "type": "object"}
    else:
        schema = input_schema(operation)
        if operation.method not in {"GET"} and not operation.grade_post and operation.route != "extratos":
            # Os campos combinados são documentados no catálogo. Condições e
            # tipos dependentes da variante são verificados no corpo final.
            schema = {**schema, "properties": dict.fromkeys(schema["properties"], {})}
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate(operation: Operation, data: dict, *, wire_body: bool = False) -> None:
    if (error := next(_validator(operation, wire_body).iter_errors(data), None)) is not None:
        field = next(iter(error.absolute_path), None)
        details = {"field": field} if isinstance(field, str) else None
        raise VintemError("invalid_arguments", "Revise os campos obrigatórios, os tipos e as combinações aceitas pela ação.", details=details)


GRADE_SELECTORS = ("candidatos_contrapartida", "contrapartida", "grupo", "detalhes", "tipo")
CATALOG: dict[str, Operation] = {
    "cadastros.listar_contas": Operation("cadastros", "GET", "Lista contas e seus catálogos.", query={"tipo": "contas"}, omit=("inicio", "fim", "modo")),
    "cadastros.listar_instituicoes": Operation("cadastros", "GET", "Lista instituições financeiras.", query={"tipo": "instituicoes"}, omit=("inicio", "fim", "modo")),
    "cadastros.listar_centros": Operation("cadastros", "GET", "Lista centros de custo.", query={"tipo": "centros"}, omit=("inicio", "fim", "modo")),
    "cadastros.listar_categorias": Operation("cadastros", "GET", "Lista categorias financeiras.", query={"tipo": "categorias"}, omit=("inicio", "fim", "modo")),
    "cadastros.consultar_saldos": Operation("cadastros", "GET", "Consulta saldos em período inclusivo.", query={"tipo": "saldos"}),
    "lancamentos.consultar_grade": Operation("lancamentos", "GET", "Consulta a grade, totais, seleções ou vínculos agregados.", omit=GRADE_SELECTORS),
    "lancamentos.consultar_grade_por_post": Operation("lancamentos", "POST", "Consulta a grade e seus seletores quando os filtros excedem uma URL.",
                                                      omit=GRADE_SELECTORS, readonly=True, grade_post=True),
    "lancamentos.consultar_detalhes": Operation("lancamentos", "GET", "Consulta os detalhes de um lançamento ou movimento.",
                                                only=("detalhes", "tipo"), required=("detalhes", "tipo")),
    "lancamentos.consultar_grupo": Operation("lancamentos", "GET", "Consulta os lançamentos de um grupo.", only=("grupo",), required=("grupo",)),
    "lancamentos.consultar_contrapartida": Operation("lancamentos", "GET", "Consulta as pontas da transferência.",
                                                      only=("contrapartida",), required=("contrapartida",)),
    "lancamentos.buscar_candidatos_contrapartida": Operation("lancamentos", "GET", "Busca candidatos a contrapartida em páginas de 25.",
                                                              only=("candidatos_contrapartida", "busca", "pagina"), required=("candidatos_contrapartida",)),
    "lancamentos.criar": Operation("lancamentos", "POST", "Cria lançamento financeiro ou movimentação entre centros.",
                                    variant=("oneOf", 1), omit=("acao",)),
    "lancamentos.editar": Operation("lancamentos", "PATCH", "Edita um campo usando o valor anterior lido. Aceita rateios, contrapartidas e conversões onde previsto.",
                                     variant=("anyOf", 5)),
    "lancamentos.alternar_indicadores": Operation("lancamentos", "PATCH", "Alterna em lote o indicador informado.", variant=("anyOf", 4)),
    "lancamentos.excluir": Operation("lancamentos", "DELETE", "Exclui um lançamento e pode reabrir seu movimento vinculado. Use movimento_id nulo quando avulso.",
                                      variant=("oneOf", 0), preview="A exclusão pode reabrir o movimento de extrato vinculado."),
    "lancamentos.excluir_lote": Operation("lancamentos", "DELETE", "Exclui dois ou mais lançamentos distintos e informa os movimentos reabertos.",
                                           variant=("oneOf", 1), body={"confirmacao": "EXCLUIR"}, preview="A exclusão pode reabrir movimentos de extrato vinculados."),
    "compromissos.listar": Operation("compromissos", "GET", "Lista compromissos a pagar ou receber com filtros de período e estado.",
                                      omit=("candidatos", "acao", "id", "numero", "origem")),
    "compromissos.consultar_ficha": Operation("compromissos", "GET", "Abre a ficha por compromisso ou lançamento legado.",
                                               only=("id", "numero", "origem"), required=("id",)),
    "compromissos.buscar_candidatos": Operation("compromissos", "GET", "Busca lançamentos candidatos ao vínculo de uma ocorrência.",
                                                 query={"acao": "candidatos"}, only=("id", "numero"), required=("id",)),
    "compromissos.criar": Operation("compromissos", "POST", "Cria compromisso avulso, parcelado ou recorrente.",
                                     variant=("anyOf", 0), body={"acao": "criar"}),
    "compromissos.validar_forma_liquidacao": Operation("compromissos", "POST", "Valida e normaliza chave Pix, código Pix ou boleto.",
                                                       variant=("anyOf", 1), body={"acao": "validar_forma_liquidacao"}, readonly=True),
    "compromissos.baixar_legado": Operation("compromissos", "POST", "Registra a baixa de compromisso originado em lançamento legado.",
                                             variant=("anyOf", 3), body={"acao": "baixar", "origem": "lancamento"}),
    "compromissos.agendar_legado": Operation("compromissos", "PATCH", "Altera a previsão de pagamento de um lançamento legado.",
                                              variant=("anyOf", 1), body={"acao": "agendar", "origem": "lancamento"}),
    "conciliacao.listar_pendentes": Operation("conciliacao", "GET", "Lista movimentos pendentes ou seus identificadores selecionáveis.",
                                               omit=("movimento_id", "lancamento_id")),
    "conciliacao.buscar_candidatos": Operation("conciliacao", "GET", "Busca candidatos e dados de fatura. Informe o vínculo vigente para troca.",
                                                only=("movimento_id", "lancamento_id"), required=("movimento_id",)),
    "conciliacao.excluir_movimento": Operation("conciliacao", "DELETE", "Exclui um movimento de extrato pendente.",
                                                body={"confirmacao": "EXCLUIR"}, preview="O movimento pendente será excluído do Vintém."),
    "extratos.listar_contas": Operation("extratos", "GET", "Lista as contas habilitadas e os formatos de extrato ou fatura aceitos."),
    "extratos.importar": Operation("extratos", "POST", "Importa um ou mais CSVs de extrato ou fatura para a conta de destino."),
    "fechamentos.consultar": Operation("fechamentos", "GET", "Consulta o corte global, de uma conta ou de um centro de custo."),
    "fechamentos.definir": Operation("fechamentos", "POST", "Define o corte global, de uma conta ou de um centro de custo.",
                                      omit=("acao",), required=("data_fechamento",), preview="O fechamento restringe alterações no período do alvo informado."),
    "fechamentos.liberar": Operation("fechamentos", "POST", "Libera o corte de uma conta ou de um centro de custo.",
                                      body={"acao": "liberar"}, omit=("data_fechamento",), preview="O corte individual informado será liberado."),
    "relatorios.consultar": Operation("relatorios", "GET", "Consulta relatório por filtros, agrupamento ou aba.", omit=("salvos", "catalogos")),
    "relatorios.listar_salvos": Operation("relatorios", "GET", "Lista as consultas de relatório salvas.", query={"salvos": "1"}, only=("salvos",)),
    "relatorios.listar_catalogos": Operation("relatorios", "GET", "Lista as contas e centros disponíveis para filtros de relatório.",
                                              query={"catalogos": "1"}, only=("catalogos",)),
    "relatorios.salvar": Operation("relatorios", "POST", "Salva os filtros normalizados de uma consulta com nome único."),
}

for kind, label in (("contas", "conta"), ("centros", "centro de custo"), ("categorias", "categoria")):
    suffix = label.replace(" de custo", "")
    for action, method in (("criar", "POST"), ("editar", "PATCH")):
        CATALOG[f"cadastros.{action}_{suffix}"] = Operation("cadastros", method, f"{action.capitalize()} {label}.", variant=kind, query={"tipo": kind})
    if kind != "categorias":
        CATALOG[f"cadastros.excluir_{suffix}"] = Operation("cadastros", "DELETE", f"Exclui {label} sem vínculos.",
                                                         query={"tipo": kind}, preview="O cadastro identificado será excluído.")

for action, index, description in (
    ("agrupar", 0, "Agrupa lançamentos distintos."), ("desagrupar", 1, "Desfaz um grupo de lançamentos."),
    ("retirar_do_grupo", 2, "Retira um lançamento do grupo informado."),
    ("definir_agendamento", 3, "Define o indicador de agendamento em lote."),
    ("definir_conciliacao", 3, "Define o indicador de conciliação em lote."),
    ("definir_debito", 3, "Define o indicador de débito em lote."),
):
    CATALOG[f"lancamentos.{action}"] = Operation("lancamentos", "PATCH", description, variant=("anyOf", index), body={"acao": action})

for action, description in (("baixar", "Registra a baixa de uma ocorrência."), ("vincular", "Vincula a ocorrência a um lançamento elegível."),
                            ("desvincular", "Desfaz o vínculo vigente da ocorrência.")):
    CATALOG[f"compromissos.{action}"] = Operation("compromissos", "POST", description, variant=("anyOf", 2), body={"acao": action})

for action, description in (
    ("editar", "Edita ocorrência, ocorrências futuras ou série."), ("agendar", "Altera a data agendada da ocorrência."),
    ("cancelar", "Cancela uma ocorrência, as futuras ou a série."), ("pausar", "Pausa uma série recorrente."),
    ("retomar", "Retoma uma série recorrente."), ("estender", "Avança o horizonte de uma série recorrente."),
):
    CATALOG[f"compromissos.{action}"] = Operation("compromissos", "PATCH", description, variant=("anyOf", 0), body={"acao": action},
                                                 preview="O cancelamento alcança o escopo selecionado." if action == "cancelar" else "")

for index, (action, description) in enumerate((
    ("vincular", "Vincula movimento a lançamento, com ajuste de parcela quando aplicável."),
    ("criar", "Cria lançamento a partir do movimento."), ("transferir", "Concilia transferência ou crédito de fatura."),
    ("estornar", "Vincula estorno ao lançamento original."), ("desvincular", "Desfaz o vínculo informado."),
    ("trocar_vinculo", "Troca o vínculo para outro lançamento."), ("criar_lote", "Cria lançamentos a partir da seleção."),
    ("vincular_automaticamente", "Vincula correspondências automáticas e devolve ambiguidades e disputas."),
)):
    CATALOG[f"conciliacao.{action}"] = Operation("conciliacao", "POST", description, variant=("oneOf", index), body={"acao": action},
                                                preview="A conciliação pode alterar vários movimentos e seus vínculos." if index >= 6 else "")

for action, index, description in (
    ("criar", 0, "Cria transferência. As duas pontas na mesma conta registram estorno."),
    ("classificar", 1, "Classifica dois lançamentos como transferência."),
    ("desmembrar", 1, "Desfaz a classificação da transferência entre dois lançamentos."),
    ("conciliar", 2, "Concilia dois movimentos pendentes de valores opostos."),
    ("criar_contrapartida", 3, "Cria a outra ponta a partir de um lançamento ou movimento."),
):
    CATALOG[f"transferencias.{action}"] = Operation("transferencias", "POST", description, variant=("oneOf", index), body={"acao": action})

for action, description in (("auditar", "Audita lançamentos, opcionalmente em lote e em cascata."),
                            ("desauditar", "Remove a auditoria de um lançamento ou lote.")):
    CATALOG[f"auditoria.{action}"] = Operation("auditoria", "POST", description, body={"acao": action})

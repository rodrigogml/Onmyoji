"""Contrato local dos pacotes BigHeads e separação entre instruções e prompt editável."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import tomllib


SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
_VARIABLE = re.compile(r"{{workflow\.([a-zA-Z_][a-zA-Z_0-9]*)}}")


class SpecialistError(ValueError):
    """Falha pública sem caminhos privados ou conteúdo dos arquivos do pacote."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class WorkContract:
    """Contrato BigHeads vigente, disponível ao executor sem exposição na ficha pública."""

    input_schema: bytes
    output_schema: bytes
    outcomes: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class SpecialistInvocation:
    """Identidade efetiva da chamada. Somente os metadados vão para o histórico."""

    specialist_id: str
    work_id: str | None
    name: str
    version: int
    revision: str
    instructions: str
    contract: WorkContract | None
    specialist_project_id: str | None = None

    def metadata(self) -> dict:
        # A ausência da origem mantém os contratos de sessões e metas globais anteriores.
        fields = {"specialist_id": self.specialist_id, "work_id": self.work_id, "name": self.name,
                  "version": self.version, "revision": self.revision}
        if self.specialist_project_id is not None:
            fields["specialist_project_id"] = self.specialist_project_id
        return fields


@dataclass(frozen=True)
class Package:
    card: dict
    directory: Path
    instructions: str
    profile: bytes
    contracts: dict[str, WorkContract]

    def invocation(self, work_id: str | None, *, structured: bool = False) -> SpecialistInvocation:
        """Sem trabalho, aplica a especialidade ao pedido livre sem adotar um contrato do catálogo."""
        if (structured or work_id is not None) and (not isinstance(work_id, str) or work_id not in self.contracts):
            raise SpecialistError("specialist_work_unavailable", "Este trabalho não está disponível para o especialista.")
        selection = (
            "Nenhum trabalho do catálogo foi selecionado para esta chamada. "
            "Responda ao pedido da pessoa com sua especialidade. Os trabalhos descritos no pacote são "
            "referências. Não inicie automaticamente um deles, mesmo que seja o único, nem presuma entradas "
            "ou autorizações de um trabalho anterior."
            if work_id is None else f"Trabalho selecionado para esta chamada (ID exato): {work_id}"
        )
        instructions = (
            f"{self.instructions}\n\n{selection}\n"
            f"Diretório absoluto do especialista: {self.directory}\n"
            "Resolva as referências do pacote a partir desse diretório e as das referências a partir dos "
            "respectivos arquivos. Releia as fontes vigentes aplicáveis, inclusive as de pacotes irmãos. "
            "Use o catálogo apenas para leitura, sem mudar a pasta de trabalho do projeto ou as permissões. "
            "Se faltar um recurso indispensável, informe o impedimento antes de executar a etapa afetada. "
        )
        contract = self.contracts[work_id] if work_id is not None else None
        if structured:
            instructions += (
                "Execute somente o trabalho indicado com o objeto JSON recebido como mensagem. "
                "Responda com um único objeto JSON no formato do esquema de saída, sem Markdown. "
                "Use summary para o resumo e result para o estado e os dados da execução. "
                "Quando precisar de uma decisão ou aprovação, use needs_creator e message_to_creator "
                "se previstos no esquema. Não infira uma aprovação de uma entrada incompleta. "
                "Para completed, use apenas o outcome e as chaves de outputs declarados para este trabalho.\n"
                f"Outcomes: {json.dumps(dict(contract.outcomes), ensure_ascii=False)}\n"
                f"Outputs: {json.dumps(dict(contract.outputs), ensure_ascii=False)}\n"
                f"Esquema de entrada: {contract.input_schema.decode('utf-8')}\n"
                f"Esquema de saída: {contract.output_schema.decode('utf-8')}"
            )
        elif work_id is None:
            instructions += "Converse em linguagem natural e respeite o formato de entrega do canal."
        else:
            instructions += (
                "O trabalho é em linguagem natural. Comunique o estado e o resultado conforme o trabalho, "
                "respeitando o formato de entrega do canal, sem impor o esquema de saída estruturada do BigHeads."
            )
        return SpecialistInvocation(self.card["specialist_id"], work_id, self.card["name"], self.card["version"],
                                    self.card["revision"], instructions, contract)


def _invalid(message: str) -> SpecialistError:
    return SpecialistError("invalid_package", message)


def _text(record: dict, key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise _invalid(f"Campo ausente ou inválido no manifesto: {key}.")
    return value


def _entries(entries: object, key: str) -> list[dict]:
    if not isinstance(entries, list) or not entries:
        raise _invalid(f"Declare ao menos um item em {key}.")
    seen = set()
    for item in entries:
        if not isinstance(item, dict):
            raise _invalid(f"Item inválido em {key}.")
        identifier = _text(item, "id")
        if not SLUG.fullmatch(identifier) or identifier in seen:
            raise _invalid(f"Identificador inválido ou repetido em {key}.")
        seen.add(identifier)
        _text(item, "description")
    return entries


@lru_cache(maxsize=64)
def _check_schema(data: bytes) -> tuple[str, ...]:
    from jsonschema import Draft202012Validator

    # Validar o documento contra o metaesquema local não resolve URLs de $ref do pacote.
    schema = json.loads(data.decode("utf-8"))
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError
    Draft202012Validator.check_schema(schema)
    return tuple(schema.get("required", ()))


def _schema(files: dict[str, bytes], filename: str) -> tuple[str, ...]:
    from jsonschema.exceptions import SchemaError

    try:
        return _check_schema(files[filename])
    except (KeyError, ValueError, SchemaError, RecursionError, OverflowError, TypeError) as error:
        raise _invalid(f"Esquema JSON ausente ou inválido: {filename}.") from error


@lru_cache(maxsize=32)
def _profile_revision(data: bytes) -> str:
    from PIL import Image

    try:
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if image.size != (300, 300) or image.is_animated:
                raise ValueError
            image.verify()
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, OverflowError) as error:
        raise _invalid("Forneça um profile.png válido de 300 × 300 pixels.") from error
    return sha256(data).hexdigest()


def _work(work: dict, files: dict[str, bytes]) -> dict:
    _entries(work.get("outcomes"), "works.outcomes")
    if "outputs" in work:
        _entries(work["outputs"], "works.outputs")
    category = _text(work, "category")
    required = _schema(files, f"input-schema.{work['id']}.json")
    prompt = _VARIABLE.sub(lambda match: "." if match[1] == "project_root" else "NULL", _text(work, "startup_prompt"))
    return {"work_id": work["id"], "description": work["description"], "category": category, "prompt": prompt,
            "missing": [name for name in required if name != "project_root"]}


def read_package(directory: Path, category: str, files: dict[str, bytes], revision: str) -> Package:
    try:
        manifest = tomllib.loads(files["specialist.toml"].decode("utf-8"))
        instructions = files["specialist.md"].decode("utf-8")
        portrait = files["profile.png"]
    except KeyError as error:
        raise _invalid(f"Arquivo obrigatório ausente: {error.args[0]}.") from error
    except (ValueError, RecursionError) as error:
        raise _invalid("Confira a sintaxe do manifesto e a codificação UTF-8 do pacote.") from error
    specialist = manifest.get("specialist")
    if not isinstance(specialist, dict) or specialist.get("id") != directory.name or not SLUG.fullmatch(directory.name):
        raise _invalid("O ID do especialista precisa ser válido e idêntico ao nome da pasta.")
    name = _text(specialist, "name")
    version = specialist.get("version")
    if type(version) is not int or version < 1:
        raise _invalid("A versão do contrato precisa ser um inteiro positivo.")
    if instructions.partition("\n")[0].rstrip("\r") != f"Assuma o papel do especialista {name} ({directory.name})." or "\0" in instructions:
        raise _invalid("Confira a identificação de abertura de specialist.md.")
    _schema(files, "output-schema.json")
    definitions = _entries(manifest.get("works"), "works")
    works = [_work(work, files) for work in definitions]
    contracts = {
        work["id"]: WorkContract(files[f"input-schema.{work['id']}.json"], files["output-schema.json"],
                                 tuple((row["id"], row["description"]) for row in work["outcomes"]),
                                 tuple((row["id"], row["description"]) for row in work.get("outputs", ())))
        for work in definitions
    }
    card = {"specialist_id": directory.name, "name": name, "description": _text(specialist, "short_description"),
            "category": category, "version": version, "revision": revision, "works": works,
            "profile_revision": _profile_revision(portrait)}
    return Package(card, directory, instructions, portrait, contracts)

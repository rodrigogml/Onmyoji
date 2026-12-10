"""Contrato da mensagem final produzida pelo Codex para uma conversa ativa."""
from __future__ import annotations

import json
import math
import re

from jsonschema import Draft202012Validator

from .media_policy import MAX_ATTACHMENTS_PER_MESSAGE


VERSION = 1
MAX_BYTES = 64 * 1024
MAX_BLOCKS = MAX_ATTACHMENTS_PER_MESSAGE + 1  # Permite texto junto ao lote máximo de arquivos.
MAX_REPLY_BYTES = 12 * 1024
MEDIA = ("file", "image", "image_edit", "audio", "voice")
INTERACTIVE = ("question", "grid", "image_edit")
UNAVAILABLE = "Este conteúdo da resposta está indisponível."
INVALID_RESPONSE = "O agente concluiu o turno, mas a resposta veio em um formato inválido."


def _object(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def _string(limit, minimum=0):
    return {"type": "string", "maxLength": limit, "minLength": minimum}


def _array(items, maximum, minimum=0):
    return {"type": "array", "items": items, "maxItems": maximum, "minItems": minimum}


def _enum(*values):
    return {"type": "string", "enum": list(values)}


def _block(kind, **fields):
    return _object(type=_enum(kind), **fields)


_LABEL = _string(240)
_TITLE = _string(240, 1)
_GRID = dict(caption=_LABEL, columns=_array(_TITLE, 20, 1), rows=_array(_array(_string(1000), 20), 100))
_BLOCKS = {
    "text": _block("text", text=_string(16000, 1)),
    "markdown": _block("markdown", text=_string(16000, 1)),
    "html": _block("html", source=_string(12000, 1), caption=_LABEL, description=_TITLE),
    "svg": _block("svg", source=_string(12000, 1), caption=_LABEL, description=_TITLE),
    "mermaid": _block("mermaid", source=_string(12000, 1), caption=_LABEL, description=_TITLE),
    "table": _block("table", **_GRID),
    "grid": _block("grid", **_GRID, editable={"type": "boolean"}),
    "chart": _block("chart", caption=_LABEL, unit=_string(20), values=_array(
        _object(label=_TITLE, value={"type": "number", "minimum": 0, "maximum": 1e12}), 30, 1)),
    "question": _block("question", question=_string(3000, 1), multiple={"type": "boolean"},
                       free_text={"type": "boolean"}, options=_array(
                           _object(id={"type": "string", "pattern": "^[A-Za-z0-9_-]{1,32}$"}, label=_TITLE), 12)),
    "sticker": _block("sticker", sticker_id=_string(64, 1)),
    "miniapp": _block("miniapp", title=_TITLE, slug={"type": "string", "maxLength": 63,
                                                    "pattern": "^[a-z0-9]+(?:-[a-z0-9]+)*$"}),
    **{kind: _block(kind, source=_enum("outbox", "workspace", "attachment"), reference=_string(4096, 1),
                    caption=_LABEL) for kind in MEDIA},
}
_VALIDATORS = {kind: Draft202012Validator(schema) for kind, schema in _BLOCKS.items()}


def output_schema(*, web: bool, media: bool = True) -> dict:
    """Oferece o conjunto de blocos compatível com as capacidades do turno."""
    kinds = _BLOCKS if web else ("text", "markdown", "table", "question", *MEDIA, "sticker")
    excluded = set() if media else {*MEDIA, "sticker"}
    if not web:
        excluded.add("image_edit")
    schema = _object(version={"type": "integer", "enum": [VERSION]},
                     blocks=_array({"anyOf": [_BLOCKS[kind] for kind in kinds if kind not in excluded]}, MAX_BLOCKS, 1))
    schema["description"] = ("Resposta final na ordem desejada. Inclua todo o conteúdo final aqui. Para mídia, "
                             "outbox é o nome do arquivo reservado no turno, workspace é o caminho de um arquivo autorizado "
                             "e attachment é o ID de um anexo da conversa. Consulte o catálogo para usar sticker_id. "
                             "miniapp aponta para um app publicado por slug. Use question para continuar em outro turno.")
    return schema


def _usable(block):
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        return False
    kind = block["type"]
    if kind not in _VALIDATORS or not _VALIDATORS[kind].is_valid(block):
        return False
    if any(isinstance(value, str) and "\0" in value for value in block.values()):
        return False
    if kind in {"text", "markdown"}:
        return bool(block["text"].strip())
    if kind in {"table", "grid"}:
        return all(len(row) == len(block["columns"]) for row in block["rows"])
    if kind == "chart":
        return all(math.isfinite(item["value"]) for item in block["values"])
    if kind == "question":
        return (bool(block["question"].strip()) and (bool(block["options"]) or block["free_text"])
                and len({option["id"] for option in block["options"]}) == len(block["options"]))
    return True


def parse_response(raw: str) -> tuple[str, list[dict] | None]:
    """Lê o envelope limitado e preserva texto legado ou uma recusa em texto livre."""
    try:
        if len(raw.encode("utf-8")) > MAX_BYTES:
            return INVALID_RESPONSE, None
        if not re.match(r"^\s*(?:`{3}(?:json)?\s*)?[{\[]", raw):
            return raw, None
        value = json.loads(raw)
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        return INVALID_RESPONSE, None
    if (not isinstance(value, dict) or set(value) != {"version", "blocks"}
            or type(value["version"]) is not int or value["version"] != VERSION
            or not isinstance(value["blocks"], list) or not 1 <= len(value["blocks"]) <= MAX_BLOCKS):
        return INVALID_RESPONSE, None
    blocks = [dict(block) if _usable(block) else {"type": "notice", "text": UNAVAILABLE}
              for block in value["blocks"]]
    return response_text(blocks) or "Resposta com anexos.", blocks


def block_text(block) -> str:
    """Projeta um bloco em texto para busca, voz e interfaces sem seu componente."""
    kind = block["type"]
    if kind in {"text", "markdown", "notice"}:
        return block["text"]
    if kind == "question":
        options = "\n".join(f"{index}. {option['label']}" for index, option in enumerate(block["options"], 1))
        free = "\nVocê também pode responder com suas próprias palavras." if options and block["free_text"] else ""
        return "\n".join(filter(None, (block["question"], options))) + free
    if kind in {"table", "grid"}:
        return "\n".join(filter(None, [block["caption"], " · ".join(block["columns"]),
                                         *(" · ".join(row) for row in block["rows"])]))
    if kind == "chart":
        return "\n".join(filter(None, [block["caption"],
            *(f"{item['label']} — {item['value']} {block['unit']}".rstrip() for item in block["values"])]))
    return block.get("description") or block.get("caption") or block.get("title") or block.get("name") or ""


def response_text(blocks) -> str:
    return "\n\n".join(filter(None, (block_text(block) for block in blocks)))


def interaction_text(block, value, attachment_count: int) -> str:
    """Valida a ação humana em relação ao bloco persistido e gera a entrada do turno."""
    if not isinstance(value, dict):
        raise ValueError("Resposta do bloco inválida.")
    kind = block["type"]
    if kind == "question" and set(value) == {"selected", "text"} and not attachment_count:
        selected, free = value["selected"], value["text"]
        choices = {option["id"]: option["label"] for option in block["options"]}
        if (not isinstance(selected, list) or any(not isinstance(key, str) or key not in choices for key in selected)
                or len(selected) != len(set(selected)) or not block["multiple"] and len(selected) > 1
                or not isinstance(free, str) or len(free) > 4000 or bool(free.strip()) and not block["free_text"]
                or not selected and not free.strip()):
            raise ValueError("Escolha uma opção válida ou responda por escrito.")
        answer = "\n".join([*(f"- {choices[key]}" for key in selected), free.strip()]).strip()
        return f"Minha resposta a «{block['question']}»\n\n{answer}"
    if kind == "grid" and block["editable"] and set(value) == {"changes"} and not attachment_count:
        changes = value["changes"]
        rows = block["rows"]
        columns = block["columns"]
        if not isinstance(changes, list) or not 1 <= len(changes) <= 200:
            raise ValueError("Informe até 200 células alteradas.")
        positions = {}
        for change in changes:
            if not isinstance(change, dict) or set(change) != {"row", "column", "value"}:
                raise ValueError("Alteração de célula inválida.")
            row, column, text = change["row"], change["column"], change["value"]
            if (type(row) is not int or not 0 <= row < len(rows) or type(column) is not int
                    or not 0 <= column < len(columns) or not isinstance(text, str) or len(text) > 1000
                    or (row, column) in positions or text == rows[row][column]):
                raise ValueError("Alteração de célula inválida.")
            positions[row, column] = text
        answer = [{"linha": row + 1, "coluna": column + 1, "campo": columns[column],
                   "anterior": rows[row][column], "valor": text} for (row, column), text in sorted(positions.items())]
        return f"Atualizei a tabela «{block['caption'] or 'Tabela da resposta'}».\n\n" + json.dumps(answer, ensure_ascii=False)
    if kind == "image_edit" and set(value) == {"text"} and attachment_count == 1:
        note = value["text"]
        if isinstance(note, str) and len(note) <= 4000:
            return f"Envio a imagem editada de «{block['caption'] or 'Imagem da resposta'}».\n\n{note.strip()}".strip()
    raise ValueError("Este bloco não aceita essa resposta.")

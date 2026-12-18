"""Bounded, text-only previews of MCP calls for the Web work log."""
from __future__ import annotations

from itertools import islice
import json
import re
from typing import Any


_SECRET = r"(?:[\w-]*(?:password|passwd|token|secret|api[-_]?key|app[-_]?key|private[-_]?key|credential)[\w-]*|authorization|cookie|set-cookie)"
_SECRET_KEY = re.compile(_SECRET, re.IGNORECASE)
_SECRET_TEXT = re.compile(
    rf"""(\b{_SECRET}["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:Bearer|Basic)\s+\S+|[^\s,;}}\]]+)""",
    re.IGNORECASE,
)
_AUTH = re.compile(r"\b(?:Bearer|Basic)\s+[a-z0-9+/_.=~-]+", re.IGNORECASE)
_KEY_BLOCK = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|\Z)")
_SIGNED_URL = re.compile(r"(https?://[^\s?\"'<>]+)\?[^\s\"'<>]+")
_IDENTIFIER = re.compile(r"[\w][\w./:-]{0,127}")
_OMITTED = "[omitido]"
_TRUNCATED = "\n[… trecho truncado]"


def _preview_value(value: Any, depth: int = 0) -> Any:
    if depth >= 6:
        return _OMITTED
    if isinstance(value, dict):
        output = {}
        for key, member in islice(value.items(), 24):
            if key in {"_meta", "blob", "base64"} or (key == "data" and value.get("type") in ("image", "audio")):
                output[key] = _OMITTED
            elif _SECRET_KEY.fullmatch(key):
                output[key] = "[oculto]"
            else:
                output[_preview_value(key, depth + 1)] = _preview_value(member, depth + 1)
        if len(value) > 24:
            output["[…]"] = "Campos adicionais omitidos"
        return output
    if isinstance(value, list):
        output = [_preview_value(member, depth + 1) for member in value[:12]]
        if len(value) > 12:
            output.append("[… itens adicionais omitidos]")
        return output
    if isinstance(value, str):
        if len(value) > 8192:
            return "[texto extenso omitido]"
        value = _KEY_BLOCK.sub("[oculto]", value)
        value = _SIGNED_URL.sub(r"\1?[oculto]", value)
        value = _SECRET_TEXT.sub(r"\1[oculto]", value)
        return _AUTH.sub("[oculto]", value)
    return value


def _preview(value: Any) -> str:
    rendered = json.dumps(_preview_value(value), ensure_ascii=False, indent=2)
    return rendered if len(rendered) <= 2048 else rendered[:2048] + _TRUNCATED


def mcp_activity_details(item: dict[str, Any], *, started: bool) -> dict[str, Any] | None:
    tool = item.get("tool")
    if not isinstance(tool, str) or not _IDENTIFIER.fullmatch(tool):
        return None
    details: dict[str, Any] = {"tool": tool}
    server = item.get("server")
    if isinstance(server, str) and _IDENTIFIER.fullmatch(server):
        details["server"] = server
    browser_fill = server == "onmyoji_browser" and tool == "fill"
    if "arguments" in item:
        arguments = item["arguments"]
        if browser_fill:
            # O tipo de campo só é conhecido pelo navegador. Todo valor inserido pode ser uma credencial.
            arguments = {key: arguments[key] for key in ("target", "sensitive") if key in arguments} if isinstance(arguments, dict) else {}
            arguments["text"] = "[oculto]"
        details["arguments"] = _preview(arguments)
    if not started:
        for key in ("result", "error"):
            if not browser_fill and item.get(key) is not None:
                details[key] = _preview(item[key])
        duration = item.get("durationMs")
        if type(duration) is int and 0 <= duration < 2**53:
            details["duration_ms"] = duration
    return details

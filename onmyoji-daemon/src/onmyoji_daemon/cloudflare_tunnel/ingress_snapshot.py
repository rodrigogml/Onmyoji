"""Comparação normalizada do ingress retornado pela Cloudflare."""
from __future__ import annotations

from copy import deepcopy
from typing import Any


_ORIGIN_DEFAULTS = {
    "noTLSVerify": (False,),
    "http2Origin": (False,),
    "matchSNItoHost": (False,),
    "disableChunkedEncoding": (False,),
    "noHappyEyeballs": (False,),
    "originServerName": ("",),
    "httpHostHeader": ("",),
    "proxyType": ("",),
    "connectTimeout": (30, "30s"),
    "tlsTimeout": (10, "10s"),
    "keepAliveTimeout": (90, "90s", "1m30s"),
    "keepAliveConnections": (100,),
    "tcpKeepAlive": (30, "30s"),
}


def _normalized_config(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Normaliza apenas padrões de origem que não alteram a semântica."""
    value = deepcopy(snapshot)
    config = value.get("config")
    if not isinstance(config, dict):
        return value

    def clean_origin(item: dict[str, Any]) -> None:
        origin = item.get("originRequest")
        if not isinstance(origin, dict):
            return
        for key, defaults in _ORIGIN_DEFAULTS.items():
            current = origin.get(key)
            if key in origin and any(type(current) is type(default) and current == default for default in defaults):
                origin.pop(key)
        if not origin:
            item.pop("originRequest", None)

    clean_origin(config)
    for rule in config.get("ingress", []):
        if isinstance(rule, dict):
            clean_origin(rule)
    return value


def _effective_tls_safe(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    """A falta do false explícito nunca pode herdar um true global."""
    original = expected.get("config", {})
    observed = actual.get("config", {})
    if not isinstance(original, dict) or not isinstance(observed, dict):
        return False
    expected_ingress = original.get("ingress", [])
    actual_ingress = observed.get("ingress", [])
    if not isinstance(expected_ingress, list) or not isinstance(actual_ingress, list):
        return False
    if len(expected_ingress) != len(actual_ingress):
        return False
    global_origin = observed.get("originRequest")
    globally_disabled = isinstance(global_origin, dict) and global_origin.get("noTLSVerify") is True
    for expected_rule, actual_rule in zip(expected_ingress, actual_ingress):
        if not isinstance(expected_rule, dict) or not isinstance(actual_rule, dict):
            return False
        expected_origin = expected_rule.get("originRequest")
        actual_origin = actual_rule.get("originRequest")
        if isinstance(expected_origin, dict) and expected_origin.get("noTLSVerify") is False:
            # A API pode omitir o false default, exceto se isso deixar um true
            # global efetivo sobre a rota.
            if globally_disabled and not (isinstance(actual_origin, dict) and actual_origin.get("noTLSVerify") is False):
                return False
    return True


def _remote_matches(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    return _effective_tls_safe(expected, actual) and _normalized_config(expected) == _normalized_config(actual)

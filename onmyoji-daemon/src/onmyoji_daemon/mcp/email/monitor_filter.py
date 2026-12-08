"""Regras determinísticas sobre cabeçalhos para o monitor de e-mail."""
from __future__ import annotations

from email import policy
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.parser import BytesHeaderParser
import re
import unicodedata

from .contracts import EmailError, require, smtp_mailbox_key, text


FILTER_FIELDS = {
    "sender": "Endereço do remetente",
    "sender_domain": "Domínio do remetente",
    "recipient": "Destinatário em Para ou Cc",
    "subject_contains": "Trecho do assunto",
}
FILTER_POLICIES = {"Liberar por padrão": "allow", "Bloquear por padrão": "block"}


def validate_filter(value: dict) -> None:
    """Valida política e regras. Uma regra precisa de ao menos uma condição."""
    require(isinstance(value, dict) and value.keys() == {"default", "rules"}
            and value["default"] in ("allow", "block") and isinstance(value["rules"], list)
            and len(value["rules"]) <= 100, "invalid_filter", "Política de filtro inválida ou mais de 100 regras.")
    names = set()
    for rule in value["rules"]:
        require(isinstance(rule, dict) and {"name", "enabled"} <= rule.keys()
                and rule.keys() <= {"name", "enabled", *FILTER_FIELDS}
                and bool(rule.keys() & FILTER_FIELDS.keys()) and type(rule["enabled"]) is bool,
                "invalid_filter", "Informe nome, estado e pelo menos uma condição por regra.")
        name = text(rule["name"], "Nome da regra", 80).casefold()
        require(name not in names, "invalid_filter", "Os nomes das regras devem ser únicos.")
        names.add(name)
        for key in rule.keys() & FILTER_FIELDS.keys():
            condition = text(rule[key], FILTER_FIELDS[key], 254)
            if key in ("sender", "recipient"):
                try:
                    address = Address(addr_spec=condition)
                except (HeaderParseError, ValueError, IndexError) as error:
                    raise EmailError("invalid_filter", f"{FILTER_FIELDS[key]} inválido.") from error
                require(bool(address.domain) and address.addr_spec == condition, "invalid_filter", f"{FILTER_FIELDS[key]} inválido.")
            if key == "sender_domain":
                require(re.fullmatch(r"[^\W_]+(?:-[^\W_]+)*(?:\.[^\W_]+(?:-[^\W_]+)*)*", condition) is not None,
                        "invalid_filter", "Informe um domínio exato, sem @ ou curingas.")


def _addresses(headers, fields):
    return {smtp_mailbox_key(address.addr_spec) for field in fields for header in headers.get_all(field, [])
            for address in header.addresses if address.username and address.domain}


def _subject(value):
    return unicodedata.normalize("NFC", value).casefold()


def filter_decision(raw: bytes, configuration: dict) -> tuple[bool, str | None]:
    """Devolve liberação e nome da primeira regra ativa que corresponde aos cabeçalhos."""
    allowed = configuration["default"] == "allow"
    rules = [rule for rule in configuration["rules"] if rule["enabled"]]
    if not rules:
        return allowed, None
    headers = BytesHeaderParser(policy=policy.default).parsebytes(raw)
    senders = _addresses(headers, ("From",))
    recipients = _addresses(headers, ("To", "Cc"))
    subject = _subject(str(headers.get("Subject", "")))
    for rule in rules:
        candidates = senders if "sender" not in rule else senders & {smtp_mailbox_key(rule["sender"])}
        if "sender_domain" in rule:
            candidates = {address for address in candidates if address[1] == rule["sender_domain"].lower()}
        if ("sender" in rule or "sender_domain" in rule) and not candidates:
            continue
        if "recipient" in rule and smtp_mailbox_key(rule["recipient"]) not in recipients:
            continue
        if "subject_contains" in rule and _subject(rule["subject_contains"]) not in subject:
            continue
        return not allowed, rule["name"]
    return allowed, None

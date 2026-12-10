"""Validação do certificado A1 usado na autenticação da NFS-e Nacional."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier


_CNPJ_OID = ObjectIdentifier("2.16.76.1.3.3")
_A1_POLICY_PREFIX = "2.16.76.1.2.1."
_CNPJ_PATTERN = re.compile(r"(?:[0-9]{14}|[0-9]{2}\.[0-9]{3}\.[0-9]{3}/[0-9]{4}-[0-9]{2})")


class NfseError(ValueError):
    """Falha da integração com mensagem apropriada para o painel."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class A1Certificate:
    """Material validado para uso privado no cliente TLS do ADN."""

    cnpj: str
    certificate: x509.Certificate = field(repr=False)
    key: PrivateKeyTypes = field(repr=False)
    chain: tuple[x509.Certificate, ...] = field(repr=False)

    def metadata(self) -> dict[str, str]:
        """Apresenta a identidade empresarial e a data de expiração em UTC."""
        names = self.certificate.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        subject = names[0].value if names else self.cnpj
        return {
            "cnpj": self.cnpj,
            "subject": str(subject),
            "expires_at": self.certificate.not_valid_after_utc.isoformat(),
        }


def normalize_cnpj(value: str) -> str:
    """Retorna os 14 dígitos de um CNPJ válido para o contrato do ADN."""
    if not isinstance(value, str) or not _CNPJ_PATTERN.fullmatch(value):
        raise NfseError("invalid_cnpj", "Informe um CNPJ válido com 14 dígitos.")
    cnpj = re.sub(r"[^0-9]", "", value)
    digits = [int(digit) for digit in cnpj]
    if len(set(digits)) != 1 and digits[12:] == [_check_digit(digits[:12]), _check_digit(digits[:13])]:
        return cnpj
    raise NfseError("invalid_cnpj", "Os dígitos verificadores do CNPJ são inválidos.")


def _check_digit(digits: list[int]) -> int:
    remainder = sum(digit * (2 + offset % 8) for offset, digit in enumerate(reversed(digits))) % 11
    return 11 - remainder if remainder > 1 else 0


def _certificate_cnpj(extensions: x509.Extensions) -> str:
    try:
        names = extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        raise NfseError("certificate_identity", "O certificado não informa o CNPJ do titular.") from None
    values = [name.value for name in names if isinstance(name, x509.OtherName) and name.type_id == _CNPJ_OID]
    # O identificador ICP-Brasil encapsula os 14 dígitos em OCTET STRING ou PrintableString DER.
    if len(values) == 1 and re.fullmatch(rb"[\x04\x13]\x0e[0-9]{14}", values[0]):
        return values[0][2:].decode("ascii")
    raise NfseError("certificate_identity", "O certificado não informa um CNPJ de titular válido.")


def _validate_usage(extensions: x509.Extensions) -> None:
    try:
        policies = extensions.get_extension_for_class(x509.CertificatePolicies).value
    except x509.ExtensionNotFound:
        policies = ()
    if not any(item.policy_identifier.dotted_string.startswith(_A1_POLICY_PREFIX) for item in policies):
        raise NfseError("certificate_not_a1", "A política do certificado deve identificar um A1 da ICP-Brasil.")

    try:
        usages = extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        key_usage = extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        raise NfseError("certificate_usage", "O certificado deve permitir autenticação de cliente TLS.") from None
    if ExtendedKeyUsageOID.CLIENT_AUTH not in usages or not key_usage.digital_signature:
        raise NfseError("certificate_usage", "O certificado deve permitir autenticação de cliente TLS.")


def load_a1(pfx: bytes, password: str | None, cnpj: str) -> A1Certificate:
    """Abre o PKCS#12 em memória e valida identidade, política, validade e uso.

    A validação de confiança da cadeia e de revogação do certificado de cliente é
    feita pelo ADN durante a autenticação.
    """
    cnpj = normalize_cnpj(cnpj)
    if not pfx or (password is not None and "\0" in password):
        raise NfseError("invalid_pkcs12", "Informe um arquivo PKCS#12 e sua senha, se houver.")
    try:
        key, certificate, chain = pkcs12.load_key_and_certificates(pfx, password.encode("utf-8") if password else None)
    except (ValueError, UnsupportedAlgorithm):
        raise NfseError("invalid_pkcs12", "Não foi possível abrir o PKCS#12. Confira o arquivo e a senha.") from None
    if key is None or certificate is None:
        raise NfseError("invalid_pkcs12", "O PKCS#12 deve conter o certificado A1 e sua chave privada.")
    try:
        extensions = certificate.extensions
    except (ValueError, x509.DuplicateExtension):
        raise NfseError("certificate_identity", "O certificado contém extensões inválidas.") from None
    if _certificate_cnpj(extensions) != cnpj:
        raise NfseError("certificate_cnpj_mismatch", "O CNPJ do certificado deve corresponder ao CNPJ do perfil.")
    _validate_usage(extensions)
    now = datetime.now(timezone.utc)
    if now < certificate.not_valid_before_utc:
        raise NfseError("certificate_not_yet_valid", "O certificado ainda não está válido.")
    if now > certificate.not_valid_after_utc:
        raise NfseError("certificate_expired", "O certificado está vencido.")
    return A1Certificate(cnpj, certificate, key, tuple(chain))

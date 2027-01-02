"""Identidade privada de assinatura. As gravações usam a trava externa de publicação."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import uuid

from cryptography import x509
from cryptography.exceptions import InvalidSignature, InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from onmyoji_daemon.config_publication import write_instance_bytes
from onmyoji_daemon.state_layout import state_path


_PREFIX = "org.onmyoji.shikigami.s"
_ALIAS = b"shikigami"
_MAX = 65536
_BACKUP = b"Onmyoji Android identity v1\x00"
_FIELDS = {"applicationId", "certificateSha256", "pkcs12", "password", "version", "versionCode"}
_INVALID = "A identidade de assinatura do Android é inválida."
_CONFLICT = "O pacote ou o certificado de assinatura diverge da identidade Android desta instância."


def _local(path: Path) -> Path:
    try:
        if path.resolve() != path or path.is_symlink():
            raise ValueError("O armazenamento da identidade Android contém um redirecionamento.")
        return path
    except (OSError, RuntimeError):
        raise ValueError("Armazenamento da identidade Android indisponível.") from None


def _path(root: Path) -> Path:
    return _local(root.resolve() / "configs/android-instance/identity.json")


def _read(path: Path) -> dict:
    try:
        if not _local(path).is_file():
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(_MAX + 1)
        if len(raw) > _MAX:
            raise ValueError
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, OSError, RecursionError):
        raise ValueError("Não foi possível ler a identidade ou a publicação Android.") from None


def _serialize(data: dict) -> bytes:
    return json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _write(root: Path, data: dict) -> None:
    path = _path(root)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Staging atômico com fsync e ACL herdada do diretório privado da instância.
        write_instance_bytes(root, path, _serialize(data))
    except OSError:
        raise ValueError("Não foi possível gravar a identidade Android.") from None


def _version(version: str, code: int) -> tuple[int, ...]:
    if (not isinstance(version, str) or len(version) > 64
            or not re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", version)
            or type(code) is not int or not 0 <= code <= 2100000000
            or (code == 0) != (version == "0.0.0")):
        raise ValueError("Versão ou código de publicação Android inválido.")
    return tuple(int(part) for part in version.split("."))


def _validate(data: dict, *, verify_key: bool) -> None:
    if (not isinstance(data, dict) or set(data) != _FIELDS
            or not all(isinstance(value, str) for name, value in data.items() if name != "versionCode")
            or not re.fullmatch(re.escape(_PREFIX) + "[0-9a-f]{32}", data["applicationId"])
            or not re.fullmatch("[0-9a-f]{64}", data["certificateSha256"])
            or not re.fullmatch("[a-zA-Z0-9_-]{32,128}", data["password"])):
        raise ValueError(_INVALID)
    _version(data["version"], data["versionCode"])
    try:
        archive = base64.b64decode(data["pkcs12"], validate=True)
        if not archive or len(archive) > 24576:
            raise ValueError
        if not verify_key:
            return
        bundle = pkcs12.load_pkcs12(archive, data["password"].encode("ascii"))
        if (not isinstance(bundle.key, rsa.RSAPrivateKey) or bundle.key.key_size != 3072
                or bundle.cert is None or bundle.cert.friendly_name != _ALIAS or bundle.additional_certs):
            raise ValueError
        cert = bundle.cert.certificate
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, data["applicationId"])])
        if (cert.subject != subject or cert.issuer != subject
                or cert.public_key() != bundle.key.public_key()
                or cert.fingerprint(hashes.SHA256()).hex() != data["certificateSha256"]):
            raise ValueError
        cert.verify_directly_issued_by(cert)
    except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
        raise ValueError(_INVALID) from None


def _create() -> dict:
    application_id = _PREFIX + uuid.uuid4().hex
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, application_id)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=10)).not_valid_after(now + timedelta(days=14610))
            .sign(key, hashes.SHA256()))
    password = secrets.token_urlsafe(32)
    bundle = pkcs12.serialize_key_and_certificates(
        _ALIAS, key, cert, None, serialization.BestAvailableEncryption(password.encode("ascii")))
    return {"applicationId": application_id, "certificateSha256": cert.fingerprint(hashes.SHA256()).hex(),
            "pkcs12": base64.b64encode(bundle).decode("ascii"), "password": password,
            "version": "0.0.0", "versionCode": 0}


def _publications(root: Path):
    published = _local(state_path(root, "android", "published.json"))
    releases = _local(state_path(root, "android", "releases"))
    try:
        if os.path.lexists(published):
            yield published
        if os.path.lexists(releases):
            for release in releases.iterdir():
                yield _local(release) / "manifest.json"
    except OSError:
        raise ValueError("Não foi possível verificar as publicações Android locais.") from None


def _match(data: dict, other: dict) -> None:
    if any(other.get(name) != data[name] for name in ("applicationId", "certificateSha256")):
        raise ValueError(_CONFLICT)


def _preserve_versions(root: Path, data: dict, current: dict | None) -> None:
    def include(record: dict) -> None:
        _match(data, record)
        code = record.get("versionCode")
        version = record.get("version")
        if _version(version, code) > _version(data["version"], data["versionCode"]):
            data["version"] = version
        data["versionCode"] = max(data["versionCode"], code)

    if current is not None:
        include(current)
    for path in _publications(root):
        record = _read(path)
        if path.name == "manifest.json" and path.parent.name != str(record.get("versionCode")):
            raise ValueError("O código da publicação Android local está inconsistente.")
        include(record)


def identity(root: Path, create: bool = False) -> dict | None:
    """Consulta rápida para o painel. Antes de assinar, confira também a chave com create=True."""
    path = _path(root)
    if os.path.lexists(path):
        data = _read(path)
        _validate(data, verify_key=create)
        if create:
            _preserve_versions(root, data, None)
        return data
    if next(_publications(root), None) is not None:
        raise ValueError("A identidade de assinatura está ausente. Restaure o backup antes de publicar.")
    if not create:
        return None
    data = _create()
    _write(root, data)
    return data


def reserve(root: Path, data: dict, version: str, code: int) -> None:
    """Registra o maior código reservado, inclusive para tentativas interrompidas."""
    current = identity(root)
    if current is None or not isinstance(data, dict):
        raise ValueError(_INVALID)
    _validate(current, verify_key=True)
    _match(current, data)
    if any(current[name] != data.get(name) for name in ("password", "pkcs12")):
        raise ValueError(_CONFLICT)
    _preserve_versions(root, current, None)
    previous = _version(current["version"], current["versionCode"])
    proposed = _version(version, code)
    if not code or code < current["versionCode"] or proposed < previous or (
            (code == current["versionCode"]) != (proposed == previous)):
        raise ValueError("A versão Android não pode retroceder nem reutilizar o código de outra versão.")
    current.update(version=version, versionCode=code)
    _write(root, current)
    data.update(version=version, versionCode=code)


def _cipher(password: str, salt: bytes) -> AESGCM:
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("Use de 12 a 256 caracteres na senha do backup.")
    try:
        secret = password.encode("utf-8")
    except UnicodeError:
        raise ValueError("Senha de backup inválida.") from None
    key = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(secret)
    return AESGCM(key)


def backup(root: Path, password: str) -> str:
    data = identity(root)
    if data is None:
        raise ValueError("A identidade Android ainda não foi criada.")
    _validate(data, verify_key=True)
    _preserve_versions(root, data, None)
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    ciphertext = _cipher(password, salt).encrypt(nonce, _serialize(data), _BACKUP)
    return base64.b64encode(_BACKUP + salt + nonce + ciphertext).decode("ascii")


def restore(root: Path, password: str, backup: str) -> None:
    try:
        if not isinstance(backup, str) or len(backup) > _MAX:
            raise ValueError
        envelope = base64.b64decode(backup, validate=True)
        if not envelope.startswith(_BACKUP):
            raise ValueError
        body = envelope[len(_BACKUP):]
        if len(body) <= 16 + 12 + 16:
            raise ValueError
        plain = _cipher(password, body[:16]).decrypt(body[16:28], body[28:], _BACKUP)
        data = json.loads(plain)
        _validate(data, verify_key=True)
    except (ValueError, InvalidTag, RecursionError):
        raise ValueError("Backup Android inválido ou senha incorreta.") from None
    path = _path(root)
    current = identity(root) if os.path.lexists(path) else None
    _preserve_versions(root, data, current)
    _write(root, data)

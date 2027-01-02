from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import stat
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android-app"))
try:
    import instance_identity as signing
finally:
    sys.path.pop(0)


_TEST_PASSWORD = "Senha de teste local"
_PRIVATE = "configs/android-instance/identity.json"


def _release(root, data, version="2.1.0", code=18):
    metadata = {key: data[key] for key in ("applicationId", "certificateSha256")}
    metadata.update(version=version, versionCode=code)
    directory = root / "state/android/releases" / str(code)
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps(metadata), encoding="utf-8")
    (root / "state/android/published.json").write_text(json.dumps(metadata), encoding="utf-8")


def test_identity_is_private_stable_and_uses_the_application_id_as_cn(tmp_path):
    assert signing.identity(tmp_path) is None
    assert not (tmp_path / "configs").exists()
    data = signing.identity(tmp_path, create=True)
    assert re.fullmatch(r"org\.onmyoji\.shikigami\.s[a-f0-9]{32}", data["applicationId"])
    assert data["version"] == "0.0.0" and data["versionCode"] == 0
    assert signing.identity(tmp_path, create=True) == signing.identity(tmp_path) == data
    private = tmp_path / _PRIVATE
    assert list(private.parent.iterdir()) == [private]
    if os.name == "posix":
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
        assert stat.S_IMODE(private.parent.stat().st_mode) == 0o700
    container = pkcs12.load_pkcs12(base64.b64decode(data["pkcs12"]), data["password"].encode("ascii"))
    assert container.key.key_size == 3072
    assert container.cert.friendly_name == b"shikigami"
    cert = container.cert.certificate
    assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == data["applicationId"]
    assert cert.fingerprint(hashes.SHA256()).hex() == data["certificateSha256"]
    assert (cert.not_valid_after_utc - cert.not_valid_before_utc).days == 14610


def test_monotonic_reservations_include_failed_attempts_and_reject_stale_writes(tmp_path):
    data = signing.identity(tmp_path, True)
    stale = data.copy()
    signing.reserve(tmp_path, data, "1.0.0", 17)
    signing.reserve(tmp_path, data, "1.0.0", 17)
    signing.reserve(tmp_path, data, "1.0.10", 18)
    assert data["versionCode"] == 18 and data["version"] == "1.0.10"
    for version, code in [("1.0.9", 19), ("1.0.11", 18), ("1.0.10", 19), ("1.0.0", 17),
                          ("1.01.0", 19), ("2.0.0", 2100000001), ("2.0.0", True)]:
        with pytest.raises(ValueError):
            signing.reserve(tmp_path, stale, version, code)
    assert signing.identity(tmp_path) == data


def test_backup_is_randomized_and_restoring_preserves_a_newer_watermark(tmp_path):
    original = tmp_path / "origin"
    restored = tmp_path / "recovery"
    data = signing.identity(original, True)
    signing.reserve(original, data, "1.0.2", 3)
    archive = signing.backup(original, _TEST_PASSWORD)
    assert 0 < len(archive) <= 65536
    assert signing.backup(original, _TEST_PASSWORD) != archive
    decoded = base64.b64decode(archive)
    assert all(data[field].encode() not in decoded for field in ("applicationId", "password", "pkcs12"))
    signing.restore(restored, _TEST_PASSWORD, archive)
    assert signing.identity(restored, True) == data
    signing.reserve(restored, data, "1.0.3", 4)
    signing.restore(restored, _TEST_PASSWORD, archive)
    assert signing.identity(restored) == data
    _release(restored, data)
    (restored / _PRIVATE).unlink()
    with pytest.raises(ValueError, match="Restaure"):
        signing.identity(restored, True)
    signing.restore(restored, _TEST_PASSWORD, archive)
    assert signing.identity(restored) == data | {"version": "2.1.0", "versionCode": 18}


def test_wrong_or_corrupt_backup_cannot_change_existing_key_or_create_files(tmp_path):
    original, other = tmp_path / "original", tmp_path / "other"
    signing.identity(original, True)
    for password in ("x" * 11, "x" * 257):
        with pytest.raises(ValueError, match="12 a 256"):
            signing.backup(original, password)
    archive = signing.backup(original, _TEST_PASSWORD)
    modified = bytearray(base64.b64decode(archive))
    modified[-1] ^= 1
    for password, content in [("chave de outro teste", archive), (_TEST_PASSWORD, "x" * 65537),
                              (_TEST_PASSWORD, base64.b64encode(modified).decode("ascii"))]:
        with pytest.raises(ValueError, match="Backup Android inválido") as error:
            signing.restore(other, password, content)
        assert password not in str(error.value)
        assert not other.exists()
    initial = signing.identity(other, True)
    with pytest.raises(ValueError, match="diverge"):
        signing.restore(other, _TEST_PASSWORD, archive)
    assert signing.identity(other) == initial
    (other / _PRIVATE).unlink()
    _release(other, initial)
    with pytest.raises(ValueError, match="diverge"):
        signing.restore(other, _TEST_PASSWORD, archive)
    assert not (other / _PRIVATE).exists()


@pytest.mark.parametrize("file", ["published.json", "releases/11/app.apk"])
def test_missing_identity_never_regenerates_a_key_after_publication(tmp_path, file):
    evidence = tmp_path / "state/android" / file
    evidence.parent.mkdir(parents=True)
    evidence.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="Restaure"):
        signing.identity(tmp_path, create=True)
    assert not (tmp_path / "configs").exists()


def test_corrupt_pkcs12_and_certificate_conflict_are_rejected_before_signing(tmp_path):
    data = signing.identity(tmp_path, True)
    for changes in ({"pkcs12": "YQ=="}, {"certificateSha256": "0" * 64},
                    {"applicationId": "org.onmyoji.shikigami.s" + "0" * 32}):
        (tmp_path / _PRIVATE).write_text(json.dumps(data | changes), encoding="utf-8")
        with pytest.raises(ValueError, match="inválida"):
            signing.identity(tmp_path, True)
        with pytest.raises(ValueError, match="inválida"):
            signing.backup(tmp_path, _TEST_PASSWORD)


def test_failed_publication_preserves_original_identity(tmp_path, monkeypatch):
    from onmyoji_daemon import config_publication

    def failed(*args, **kwargs):
        raise OSError("Mensagem interna de diagnóstico")

    data = signing.identity(tmp_path, True)
    monkeypatch.setattr(config_publication, "publish_file", failed)
    with pytest.raises(ValueError, match="gravar") as failure:
        signing.reserve(tmp_path, data, "1.0.1", 2)
    assert "Mensagem interna" not in str(failure.value)
    assert signing.identity(tmp_path) == data and data["versionCode"] == 0
    assert list((tmp_path / _PRIVATE).parent.iterdir()) == [tmp_path / _PRIVATE]

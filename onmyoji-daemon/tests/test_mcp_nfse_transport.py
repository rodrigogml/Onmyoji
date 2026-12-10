"""Valida o PKCS#12 e o diagnóstico do ADN com certificados sintéticos."""

from __future__ import annotations

import ssl
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier

from onmyoji_daemon.mcp.nfse import client
from onmyoji_daemon.mcp.nfse.certificate import NfseError, load_a1, normalize_cnpj


CNPJ = "12345678000195"


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def _builder(common_name, key, issuer, *, expires_in_days=30):
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=expires_in_days))
    )


@pytest.fixture
def authority():
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        _builder("CA de teste local", key, _name("CA de teste local"))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    return certificate, key


def _bundle(authority, *, password="senha de teste", cnpj=CNPJ, only_server=False, expires_in_days=30, policy="2.16.76.1.2.1.9999"):
    authority_cert, authority_key = authority
    key = ec.generate_private_key(ec.SECP256R1())
    identity = x509.OtherName(ObjectIdentifier("2.16.76.1.3.3"), b"\x04\x0e" + cnpj.encode("ascii"))
    usage = ExtendedKeyUsageOID.SERVER_AUTH if only_server else ExtendedKeyUsageOID.CLIENT_AUTH
    certificate = (
        _builder("Empresa de teste", key, authority_cert.subject, expires_in_days=expires_in_days)
        .add_extension(x509.SubjectAlternativeName([identity]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
        .add_extension(x509.CertificatePolicies([x509.PolicyInformation(ObjectIdentifier(policy), None)]), critical=False)
        .sign(authority_key, hashes.SHA256())
    )
    encryption = serialization.BestAvailableEncryption(password.encode()) if password else serialization.NoEncryption()
    return pkcs12.serialize_key_and_certificates(b"teste", key, certificate, [authority_cert], encryption)


def test_loads_a1_with_no_password_and_returns_public_metadata(authority):
    a1 = load_a1(_bundle(authority, password=None), None, "12.345.678/0001-95")

    metadata = a1.metadata()
    assert metadata["cnpj"] == CNPJ
    assert metadata["subject"] == "Empresa de teste"
    assert datetime.fromisoformat(metadata["expires_at"]) == a1.certificate.not_valid_after_utc
    assert "key=" not in repr(a1)


@pytest.mark.parametrize("cnpj", [None, "12345678000100", "11111111111111", "12.3.45678.000195"])
def test_rejects_invalid_cnpj(cnpj):
    with pytest.raises(NfseError) as error:
        normalize_cnpj(cnpj)

    assert error.value.code == "invalid_cnpj"


@pytest.mark.parametrize(
    ("options", "password", "code"),
    [
        ({}, "senha incorreta", "invalid_pkcs12"),
        ({"cnpj": "11222333000181"}, "senha de teste", "certificate_cnpj_mismatch"),
        ({"policy": "2.16.76.1.2.3.9"}, "senha de teste", "certificate_not_a1"),
        ({"policy": "2.16.76.1.2.101.9"}, "senha de teste", "certificate_not_a1"),
        ({"only_server": True}, "senha de teste", "certificate_usage"),
        ({"expires_in_days": -1}, "senha de teste", "certificate_expired"),
    ],
)
def test_rejects_unusable_a1(authority, options, password, code):
    with pytest.raises(NfseError) as error:
        load_a1(_bundle(authority, **options), password, CNPJ)

    assert error.value.code == code
    assert password not in str(error.value)


@pytest.fixture
def local_adn(authority, tmp_path, monkeypatch):
    """Exige o A1 sintético e expõe uma rota HTTPS equivalente ao teste do ADN."""
    authority_cert, authority_key = authority
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        _builder("localhost", key, authority_cert.subject)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(authority_key, hashes.SHA256())
    )
    trust_file = tmp_path / "ca.pem"
    trust_file.write_bytes(authority_cert.public_bytes(serialization.Encoding.PEM))
    server_file = tmp_path / "server.pem"
    server_file.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(server_file)
    tls.load_verify_locations(trust_file)
    tls.verify_mode = ssl.CERT_REQUIRED
    monkeypatch.setenv("SSL_CERT_FILE", str(trust_file))
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, self.connection.getpeercert()["subject"]))
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"StatusProcessamento":"NENHUM_DOCUMENTO_LOCALIZADO","Erros":[{"Codigo":"E2230"}]}')

        def log_message(self, format, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        monkeypatch.setattr(client, "_ADN_HOST", f"localhost:{server.server_port}")
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield requests
        finally:
            server.shutdown()
            worker.join()


def test_checks_adn_with_mutual_tls(authority, local_adn, tmp_path, monkeypatch):
    a1 = load_a1(_bundle(authority), "senha de teste", CNPJ)
    key_log = tmp_path / "tls-key-log.txt"
    monkeypatch.setenv("SSLKEYLOGFILE", str(key_log))

    result = client.test_connection(a1, tmp_path)

    assert result == {"status": "no_documents"}
    assert local_adn == [
        (f"/contribuintes/DFe/1?lote=false&cnpjConsulta={CNPJ}", ((('commonName', 'Empresa de teste'),),))
    ]
    assert list((tmp_path / "tmp").iterdir()) == []
    assert not key_log.exists()


def test_rejects_wrong_tls_hostname(authority, local_adn, tmp_path, monkeypatch):
    a1 = load_a1(_bundle(authority), "senha de teste", CNPJ)
    monkeypatch.setattr(client, "_ADN_HOST", client._ADN_HOST.replace("localhost", "127.0.0.1"))

    with pytest.raises(NfseError) as error:
        client.test_connection(a1, tmp_path)

    assert error.value.code == "adn_tls"
    assert local_adn == []
    assert list((tmp_path / "tmp").iterdir()) == []


def test_removes_encrypted_transport_file_when_ssl_loading_fails(authority, tmp_path, monkeypatch):
    a1 = load_a1(_bundle(authority), "senha de teste", CNPJ)

    def cannot_load(self, bundle, *, password):
        contents = bundle.read_bytes()
        assert b"-----BEGIN ENCRYPTED PRIVATE KEY-----" in contents
        assert b"-----BEGIN PRIVATE KEY-----" not in contents
        assert password != b"senha de teste"
        raise ssl.SSLError("detalhe privado do backend")

    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", cannot_load)
    with pytest.raises(NfseError) as error:
        client.test_connection(a1, tmp_path)

    assert error.value.code == "certificate_tls_load"
    assert "detalhe privado" not in str(error.value)
    assert list((tmp_path / "tmp").iterdir()) == []


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (404, b'<html>Not found</html>', "adn_response"),
        (302, b'{"Erros":[{"Codigo":"E2230"}]}', "adn_response"),
        (400, b'{"Erros":[{"Codigo":"E2245"}]}', "adn_unauthorized"),
        (403, b'Forbidden', "adn_unauthorized"),
        (400, b'{"Erros":[{"Codigo":"E2211", "Descricao":"detalhe privado"}]}', "adn_certificate"),
        (429, b'Too many requests', "adn_unavailable"),
        (503, b'Service Unavailable', "adn_unavailable"),
    ],
)
def test_reports_sanitized_failure(status, body, code):
    with pytest.raises(NfseError) as error:
        client._diagnose(status, body)

    assert error.value.code == code
    assert "detalhe privado" not in str(error.value)


def test_discards_the_fiscal_content_of_a_successful_response():
    raw = b'{"StatusProcessamento":"DOCUMENTOS_LOCALIZADOS","LoteDFe":[{"ArquivoXml":"dados fiscais"}]}'

    assert client._diagnose(200, raw) == {"status": "reachable"}

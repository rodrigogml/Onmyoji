import base64
import json

from pykeepass import PyKeePass, create_database
import pytest

from onmyoji_daemon.mcp.credentials.keepass import CredentialError, KeePassCredentialResolver
from onmyoji_daemon.mcp.nfse import vault as nfse


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "Shikigami-Piloto"
    config = root / "configs" / "mcp"
    config.mkdir(parents=True)
    database = config / "piloto.kdbx"
    create_database(database, password="senha-mestra-de-teste")
    (config / "credentials.toml").write_text(
        f'''schema_version = 1
[vaults.piloto.database]
linux = {json.dumps(database.as_posix())}
windows = {json.dumps(database.as_posix())}
[profiles.fiscal]
vault = "piloto"
allowed_entry_roots = ["Piloto/MCP"]
[profiles.apelido]
vault = "piloto"
allowed_entry_roots = ["Piloto/MCP"]
[profiles.externo]
vault = "piloto"
allowed_entry_roots = ["Financeiro"]
''', encoding="utf-8",
    )
    monkeypatch.setattr(KeePassCredentialResolver, "_master_password", lambda *args: "senha-mestra-de-teste")

    class Certificate:
        def metadata(self):
            return {"cnpj": "11222333000181", "subject": "Empresa Piloto", "expires_at": "2027-12-01T00:00:00Z"}

    monkeypatch.setattr(nfse, "load_a1", lambda *args: Certificate())
    return nfse.NfseVault(root), database


def test_profiles_are_bound_to_the_selected_vault_profile_and_allowed_roots(vault):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    expected = service.save("matriz", "11222333000181", "fiscal", pfx, "senha-do-a1")

    assert service.list_profiles("fiscal") == [expected]
    assert service.list_profiles("apelido") == []
    assert service.list_profiles("externo") == []
    with pytest.raises(CredentialError, match="não encontrado"):
        service.test("matriz", "apelido")
    with pytest.raises(CredentialError) as denied:
        service.test("matriz", "externo")
    assert denied.value.code == "entry_denied"
    assert b"senha-do-a1" not in database.read_bytes()


def test_save_does_not_replace_a_database_changed_by_another_writer(vault, monkeypatch):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    publish = nfse.publish_database_snapshot

    def publish_after_external_edit(path, updated, original_hash, *, staging):
        latest = PyKeePass(database, password="senha-mestra-de-teste")
        latest.add_entry(latest.root_group, "Entrada concorrente", "", "")
        latest.save()
        publish(path, updated, original_hash, staging=staging)

    monkeypatch.setattr(nfse, "publish_database_snapshot", publish_after_external_edit)
    with pytest.raises(CredentialError) as conflict:
        service.save("matriz", "11222333000181", "fiscal", pfx, "")

    assert conflict.value.code == "vault_changed"
    assert service.list_profiles("fiscal") == []
    assert [entry.title for entry in PyKeePass(database, password="senha-mestra-de-teste").entries] == ["Entrada concorrente"]
    assert not list((service.root / "tmp").glob("*.kdbx"))

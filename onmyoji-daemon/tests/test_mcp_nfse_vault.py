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


def test_custom_path_uses_its_allowed_root_and_is_used_for_diagnosis(vault, monkeypatch):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    path = "Financeiro/NFS-e/Homologação"
    expected = service.save("default", "11222333000181", "externo", pfx, "senha-do-a1", entry_path=path)

    assert expected["entry_path"] == path
    assert service.list_profiles("externo") == [expected]
    assert service.list_profiles("fiscal") == []
    entry = PyKeePass(database, password="senha-mestra-de-teste").entries[0]
    assert entry.path == path.split("/")
    assert entry.attachments[0].data == b"pkcs12-de-teste"
    assert entry.password == "senha-do-a1"

    def inspect_certificate(a1, root):
        assert a1.metadata()["cnpj"] == "11222333000181"
        assert root == service.root
        return {"status": "no_documents"}

    monkeypatch.setattr(nfse, "test_connection", inspect_certificate)
    assert service.test("default", "externo") == {"status": "no_documents"}


def test_custom_path_rejects_disallowed_or_occupied_entries_and_duplicate_profile(vault):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    db = PyKeePass(database, password="senha-mestra-de-teste")
    folder = db.add_group(db.root_group, "Financeiro")
    db.add_entry(folder, "Outro serviço", "usuario", "nao-substituir")
    db.save()
    service.save("default", "11222333000181", "externo", pfx, "", entry_path="Financeiro/Certificado")
    saved = database.read_bytes()

    scenarios = [
        ("outro", "Financeiro/../fora", "invalid_entry"),
        ("outro", "Piloto/MCP/Outro", "entry_denied"),
        ("outro", "Financeiro/Outro serviço", "entry_occupied"),
        ("default", "Financeiro/Outro caminho", "profile_exists"),
    ]
    for profile, path, code in scenarios:
        with pytest.raises(CredentialError) as refused:
            service.save(profile, "11222333000181", "externo", pfx, "nova-senha", entry_path=path)
        assert refused.value.code == code
        assert database.read_bytes() == saved


def test_legacy_default_profiles_and_custom_profiles_respect_instance_identity(vault, monkeypatch):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    legacy = service.save("matriz", "11222333000181", "fiscal", pfx, "")
    custom = service.save("filial", "11222333000181", "fiscal", pfx, "", entry_path="Piloto/MCP/Certificado")
    db = PyKeePass(database, password="senha-mestra-de-teste")
    legacy_entry = db.find_entries(title="NFSe:matriz:CertificadoA1", first=True)
    legacy_metadata = json.loads(legacy_entry.get_custom_property("OnmyojiNfseProfile"))
    del legacy_metadata["instance"]
    legacy_entry.set_custom_property("OnmyojiNfseProfile", json.dumps(legacy_metadata))
    db.save()

    assert service.list_profiles("fiscal") == [custom, legacy]
    monkeypatch.setattr(nfse, "identity", lambda root: "OutraInstância")
    other_instance = nfse.NfseVault(service.root)
    assert other_instance.list_profiles("fiscal") == []


def test_recycled_or_ambiguous_paths_do_not_resolve_profiles(vault, monkeypatch):
    service, database = vault
    pfx = base64.b64encode(b"pkcs12-de-teste").decode("ascii")
    service.save("default", "11222333000181", "externo", pfx, "", entry_path="Financeiro/Certificado")
    db = PyKeePass(database, password="senha-mestra-de-teste")
    entry = db.find_entries(title="Certificado", first=True)
    misleading_group = db.add_group(db.root_group, "Financeiro/Grupo")
    db.move_entry(entry, misleading_group)
    db.save()
    assert service.list_profiles("externo") == []

    db.trash_entry(entry)
    db.save()
    monkeypatch.setattr(service.resolver, "_require_allowed_entry", lambda *args, **kwargs: None)
    assert service.list_profiles("fiscal") == []
    assert service.list_profiles("externo") == []
    with pytest.raises(CredentialError) as refused:
        service.save("outro", "11222333000181", "externo", pfx, "", entry_path="/".join((*db.recyclebin_group.path, "Novo")))
    assert refused.value.code == "invalid_entry"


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

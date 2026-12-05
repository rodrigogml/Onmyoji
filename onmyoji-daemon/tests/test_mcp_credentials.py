"""Cobertura do resolvedor interno de credenciais MCP."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import os

import pytest

from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver, mcp_credentials_path


def write_config(root: Path, extra: str = "") -> None:
    path = mcp_credentials_path(root)
    path.parent.mkdir(parents=True)
    path.write_text(
        """schema_version = 1

[defaults]
timeout_seconds = 12

[vaults.main]
cli_command = ["keepassxc-cli"]

[vaults.main.database]
windows = "C:/secrets/main.kdbx"
linux = "/secrets/main.kdbx"

[profiles.example]
vault = "main"
allowed_entry_roots = ["APIs/Todoist"]

[profiles.example.auth.windows]
mode = "windows_credential_manager"
target = "Teste/MCP/KeePass/example"

[profiles.example.auth.linux]
mode = "command"
command = ["secret-tool", "lookup", "service", "shikigami-mcp", "shikigami", "Teste", "profile", "example"]
""" + extra,
        encoding="utf-8",
    )


def test_configuration_is_scoped_to_configs_mcp(tmp_path):
    assert mcp_credentials_path(tmp_path) == tmp_path.resolve() / "configs" / "mcp" / "credentials.toml"


@pytest.mark.parametrize(("limit", "provider_timeout", "cli_timeout"), [(None, 15, 12), (2, 2, 2), (20, 15, 12)])
def test_profile_access_bounds_provider_and_keepass_timeouts(tmp_path, monkeypatch, limit, provider_timeout, cli_timeout):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    calls = []
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "linux")

    def run(command, **options):
        calls.append((command[:2], options["timeout"]))
        return SimpleNamespace(returncode=0, stdout="sample-password\n" if command[0] == "secret-tool" else "")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    resolver.test_profile_access("example", timeout_seconds=limit)

    assert calls == [(["secret-tool", "lookup"], provider_timeout), (["keepassxc-cli", "ls"], cli_timeout)]


@pytest.mark.skipif(os.name == "nt", reason="Bits de permissão POSIX não são representados por chmod no Windows.")
def test_linux_resolves_master_password_from_protected_file(tmp_path, monkeypatch):
    secret = tmp_path / "configs" / "mcp" / "secrets" / "profile.secret"
    secret.parent.mkdir(parents=True)
    secret.write_text("master-password", encoding="utf-8")
    secret.chmod(0o600)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "linux")

    assert resolver._master_password({"auth": {"linux": {"mode": "protected_file", "path": str(secret)}}}) == "master-password"


@pytest.mark.skipif(os.name == "nt", reason="Bits de permissão POSIX não são representados por chmod no Windows.")
def test_linux_accepts_protected_password_file_shared_with_the_instance_group(tmp_path, monkeypatch):
    secret = tmp_path / "configs" / "mcp" / "secrets" / "profile.secret"
    secret.parent.mkdir(parents=True)
    secret.write_text("master-password", encoding="utf-8")
    secret.chmod(0o660)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "linux")

    assert resolver._master_password({"auth": {"linux": {"mode": "protected_file", "path": str(secret)}}}) == "master-password"


@pytest.mark.skipif(os.name == "nt", reason="Bits de permissão POSIX não são representados por chmod no Windows.")
def test_linux_rejects_protected_password_file_readable_by_other_users(tmp_path, monkeypatch):
    secret = tmp_path / "configs" / "mcp" / "secrets" / "profile.secret"
    secret.parent.mkdir(parents=True)
    secret.write_text("master-password", encoding="utf-8")
    secret.chmod(0o604)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "linux")

    with pytest.raises(CredentialError, match="outros usuários"):
        resolver._master_password({"auth": {"linux": {"mode": "protected_file", "path": str(secret)}}})


def test_windows_resolves_secret_without_putting_master_password_in_command(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    calls = []
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="todoist-token\n")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.resolve("example", "APIs/Todoist/example") == "todoist-token"
    command, values = calls[0]
    assert "master-password" not in command
    assert values["input"] == "master-password\n"
    assert command[-1] == "APIs/Todoist/example"


def test_linux_uses_configured_secret_provider_then_keepass(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    calls = []
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "linux")

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == "secret-tool":
            return SimpleNamespace(returncode=0, stdout="master-password\n")
        return SimpleNamespace(returncode=0, stdout="todoist-token\n")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.resolve("example", "APIs/Todoist/example", "notes") == "todoist-token"
    assert calls[0][0] == ["secret-tool", "lookup", "service", "shikigami-mcp", "shikigami", "Teste", "profile", "example"]
    assert calls[1][1]["input"] == "master-password\n"


@pytest.mark.parametrize("entry,field,code", [("APIs/Outro/token", "password", "entry_denied"), ("APIs/Todoist/example", "invalid", "invalid_field")])
def test_resolver_rejects_unpermitted_requests_before_starting_process(tmp_path, monkeypatch, entry, field, code):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", lambda *_args, **_kwargs: pytest.fail("processo não deveria iniciar"))

    with pytest.raises(CredentialError) as error:
        resolver.resolve("example", entry, field)

    assert error.value.code == code


def test_errors_are_sanitized_when_keepass_fails(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "private-master-password")
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="", stderr="private CLI detail"))

    with pytest.raises(CredentialError) as error:
        resolver.resolve("example", "APIs/Todoist/example")

    assert error.value.code == "keepass_error"
    assert "private" not in str(error.value)


@pytest.mark.parametrize(("path", "show_code", "inventory_code", "expected", "commands"), [
    ("APIs/Missing", 1, 0, "entry_not_found", ["show", "ls"]),
    ("/example", 1, 0, "entry_not_found", ["show", "ls"]),
    ("example", 1, 0, "entry_read_failed", ["show", "ls"]),
    (r"APIs\example", 1, 0, "entry_not_found", ["show", "ls"]),
    ("APIs/example", 1, 1, "keepass_error", ["show", "ls"]),
    ("APIs/example", 0, 0, "secret_not_found", ["show"]),
])
def test_diagnostic_credential_read_distinguishes_missing_entry_empty_field_and_vault_failure(
        tmp_path, monkeypatch, path, show_code, inventory_code, expected, commands):
    write_config(tmp_path)
    configuration = mcp_credentials_path(tmp_path)
    configuration.write_text(configuration.read_text(encoding="utf-8").replace('allowed_entry_roots = ["APIs/Todoist"]', 'allowed_entry_roots = []'), encoding="utf-8")
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda _target: "private-master-password")
    calls = []

    def run(arguments, **_kwargs):
        command = arguments[1]
        calls.append(command)
        detail = "private CLI detail"
        if command == "show":
            assert arguments[-1] == path
            return SimpleNamespace(returncode=show_code, stdout="\r\n", stderr=detail)
        assert command == "ls"
        return SimpleNamespace(returncode=inventory_code, stdout="APIs/\nAPIs/example\n", stderr=detail)

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    with pytest.raises(CredentialError) as failure:
        resolver.resolve("example", path, diagnose_missing_entry=True)

    assert failure.value.code == expected
    assert "private" not in str(failure.value)
    assert calls == commands


def test_list_totp_omits_the_database_root_from_entry_paths(monkeypatch):
    xml = """<KeePassFile><Root><Group><Name>Root</Name><Group><Name>APIs</Name><Entry><String><Key>Title</Key><Value>Telegram</Value></String><String><Key>otp</Key><Value Protected=\"True\">secret</Value></String></Entry></Group></Group></Root></KeePassFile>"""
    monkeypatch.setattr(KeePassCredentialResolver, "_run_write_command", lambda *_args: xml)

    entries = KeePassCredentialResolver._list_totp({}, {}, "master-password")

    assert entries == ["APIs/Telegram"]


def test_entry_exists_lists_paths_without_reading_secret(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="APIs/\nAPIs/Todoist/\nAPIs/Todoist/example\n")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.entry_exists("example", "APIs/Todoist/example") is True
    assert resolver.entry_exists("example", "APIs/Todoist/missing") is False
    assert all("show" not in command for command, _ in calls)
    assert all("master-password" not in command for command, _ in calls)



def test_readonly_keepass_commands_never_change_database_permissions(tmp_path, monkeypatch):
    from onmyoji_daemon.mcp.credentials import keepass

    database = tmp_path / "configs" / "mcp" / "vaults" / "default.kdbx"
    vault = {"cli_command": ["keepassxc-cli"], "database": {"linux": str(database)}}
    monkeypatch.setattr(keepass, "_platform_name", lambda: "linux")
    monkeypatch.setattr(keepass.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=""))
    monkeypatch.setattr(keepass, "apply_shared_file_mode", lambda *_args: pytest.fail("comando de leitura tentou executar chmod"))

    for arguments in (
        ["ls", "-q", "-R", "-f", "__DATABASE__"],
        ["export", "-q", "--format", "xml", "__DATABASE__"],
        ["attachment-export", "-q", "__DATABASE__", "entry", "name", str(tmp_path / "key")],
    ):
        KeePassCredentialResolver._run_write_command(vault, {}, arguments, "master-password")
    KeePassCredentialResolver.validate_vault_access(vault, {}, "master-password")


def test_mutating_keepass_command_normalizes_permissions_and_sanitizes_failures(tmp_path, monkeypatch):
    from onmyoji_daemon.mcp.credentials import keepass

    database = tmp_path / "configs" / "mcp" / "vaults" / "default.kdbx"
    vault = {"cli_command": ["keepassxc-cli"], "database": {"linux": str(database)}}
    monkeypatch.setattr(keepass, "_platform_name", lambda: "linux")
    monkeypatch.setattr(keepass.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=""))
    normalized = []
    monkeypatch.setattr(keepass, "apply_shared_file_mode", normalized.append)

    KeePassCredentialResolver._run_write_command(vault, {}, ["edit", "-q", "__DATABASE__", "entry"], "master-password", modified_database=True)
    assert normalized == [database]

    def permission_denied(_path):
        raise PermissionError("detalhes internos do caminho do cofre")

    monkeypatch.setattr(keepass, "apply_shared_file_mode", permission_denied)
    with pytest.raises(CredentialError) as failure:
        KeePassCredentialResolver._run_write_command(vault, {}, ["edit", "-q", "__DATABASE__", "entry"], "master-password", modified_database=True)
    assert failure.value.code == "vault_permissions"
    assert "detalhes internos" not in str(failure.value)


def test_password_exists_checks_a_protected_field_without_returning_it(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")
    monkeypatch.setattr(
        "onmyoji_daemon.mcp.credentials.keepass.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="private-token\n"),
    )

    assert resolver.password_exists("example", "APIs/Todoist/example") is True


def test_save_password_creates_missing_groups_and_entry_without_secret_in_command(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="" if command[1] == "ls" else "")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.save_password("example", "APIs/Todoist/new-account", "todoist-token") is True
    assert [command[1] for command, _ in calls] == ["ls", "ls", "mkdir", "mkdir", "add"]
    assert calls[-1][0][-2:] == ["APIs/Todoist/new-account", "--password-prompt"]
    assert calls[-1][1]["input"] == "master-password\ntodoist-token\n"
    assert all("todoist-token" not in command for command, _ in calls)


def test_save_password_substitutes_existing_entry(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        output = "APIs/Todoist/example\n" if command[1] == "ls" else ""
        return SimpleNamespace(returncode=0, stdout=output)

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.save_password("example", "APIs/Todoist/example", "replacement-token") is False
    assert [command[1] for command, _ in calls] == ["ls", "edit"]
    assert calls[-1][1]["input"] == "master-password\nreplacement-token\n"


def test_resolver_reads_and_writes_username_field(tmp_path, monkeypatch):
    write_config(tmp_path)
    resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda target: "master-password")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout="APIs/Todoist/example\n" if command[1] == "ls" else "app-key\n" if command[1] == "show" else "")

    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)

    assert resolver.resolve("example", "APIs/Todoist/example", "username") == "app-key"
    assert resolver.field_exists("example", "APIs/Todoist/example", "username") is True
    assert resolver.save_field("example", "APIs/Todoist/example", "username", "new-app-key") is False
    assert any("--username" in command for command, _ in calls)


def test_attachment_export_uses_master_password_on_stdin_and_restricts_file(tmp_path, monkeypatch):
    write_config(tmp_path); resolver = KeePassCredentialResolver(tmp_path)
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass._platform_name", lambda: "windows")
    monkeypatch.setattr(resolver, "_windows_credential", lambda _target: "master-password")
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs)); Path(command[-1]).write_text("private-key"); return SimpleNamespace(returncode=0, stdout="")
    monkeypatch.setattr("onmyoji_daemon.mcp.credentials.keepass.subprocess.run", run)
    target = tmp_path / "temporary" / "key"
    resolver.export_attachment("example", "APIs/Todoist/example", "id_ed25519", target)
    command, options = calls[0]
    assert command[1:3] == ["attachment-export", "-q"]
    assert "master-password" not in command and options["input"] == "master-password\n"
    assert target.is_file()

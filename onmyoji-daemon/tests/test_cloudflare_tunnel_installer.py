"""Integridade, diretório escolhido e rollback do executável gerenciado."""
from __future__ import annotations

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon.cloudflare_tunnel import TunnelConfiguration, TunnelError
from onmyoji_daemon.cloudflare_tunnel.installer import CloudflaredInstaller, asset_name, ensure_cloudflared_outside_configs, inspect_cloudflared_directory, probe_cloudflared, runtime_cloudflared_path
from onmyoji_daemon.state_layout import cloudflared_bin_path


@pytest.fixture
def installed(tmp_path, monkeypatch):
    resolver = Mock(); resolver.password_exists.return_value = True
    config = TunnelConfiguration(tmp_path, credentials=resolver)
    config.configure({"account_id": "account", "zone_id": "zone", "hostname": "gateway.example.com", "credential_profile": "vault", "credential_entry_path": "APIs/Tunnel"})
    binary = b"official executable for test"
    digest = "sha256:" + sha256(binary).hexdigest()
    release = {"tag_name": "2026.10.7", "assets": [{"name": "cloudflared-windows-amd64.exe", "size": len(binary), "digest": digest,
               "browser_download_url": "https://github.com/cloudflare/cloudflared/releases/download/2026.10.7/cloudflared-windows-amd64.exe"}]}
    installer = CloudflaredInstaller(config)
    monkeypatch.setattr(installer, "_release", lambda version=None: release)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.asset_name", lambda: "cloudflared-windows-amd64.exe")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen", lambda *args, **kwargs: io.BytesIO(binary))
    def run(command, **kwargs):
        if "cloudflared-install-" in str(command[0]):
            assert Path(command[0]).is_relative_to(installer.configuration.root / "tmp")
        return SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr="")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)
    return installer, config, release, binary


@pytest.mark.parametrize("system,machine,expected", [
    ("Windows", "AMD64", "cloudflared-windows-amd64.exe"),
    ("Linux", "x86_64", "cloudflared-linux-amd64"),
    ("Linux", "aarch64", "cloudflared-linux-arm64"),
])
def test_asset_map_uses_published_platform_combinations(system, machine, expected):
    assert asset_name(system, machine) == expected


@pytest.mark.parametrize("system,machine", [("Windows", "ARM64"), ("Linux", "386"), ("Darwin", "arm64"), ("Windows", "invalid")])
def test_asset_map_rejects_unsupported_combinations(system, machine):
    with pytest.raises(TunnelError) as captured:
        asset_name(system, machine)
    assert captured.value.code == "unsupported_platform"


def test_installer_uses_official_digest_tmp_staging_and_versioned_destination(installed, tmp_path):
    installer, config, release, binary = installed
    progress = []
    result = installer.install(True, progress=progress.append)
    destination = cloudflared_bin_path(config.root) / "versions" / "2026.10.7" / "cloudflared.exe"
    assert Path(result["executable"]) == destination
    assert destination.read_bytes() == binary
    settings = config.settings()
    assert settings["managed_digest"] == release["assets"][0]["digest"]
    assert settings["managed_version"] == "2026.10.7"
    assert settings["previous_executable"] == "cloudflared"
    assert settings["cloudflared_executable"] == str(destination)
    assert "validando executável" in progress
    assert not list((tmp_path / "tmp").iterdir())


def test_install_from_empty_instance_requires_no_tunnel_or_vault_and_preserves_binary_on_configuration(installed):
    installer, config, _release, binary = installed
    config.path.unlink()
    config.credentials.reset_mock()

    result = installer.install(True)

    assert Path(result["executable"]).read_bytes() == binary
    assert not config.is_configured(config.settings())
    config.credentials.password_exists.assert_not_called()
    config.credentials.resolve.assert_not_called()
    config.configure({"account_id": "account", "zone_id": "zone", "hostname": "gateway.example.com", "credential_profile": "vault", "credential_entry_path": "APIs/Tunnel"})
    assert config.is_configured(config.settings())
    assert config.settings()["cloudflared_executable"] == result["executable"]


def test_update_and_rollback_before_configuring_a_tunnel_keep_versioned_files(installed, monkeypatch):
    installer, config, release, binary = installed
    config.path.unlink()
    config.credentials.reset_mock()
    def run(command, **_kwargs):
        path = Path(command[0])
        version = path.parent.name if path.parent.parent.name == "versions" else release["tag_name"]
        return SimpleNamespace(returncode=0, stdout=f"cloudflared version {version}", stderr="")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)
    first = installer.install(True)
    release["tag_name"] = "2026.10.8"
    release["assets"][0]["browser_download_url"] = "https://github.com/cloudflare/cloudflared/releases/download/2026.10.8/cloudflared-windows-amd64.exe"

    second = installer.install(True)
    rollback = installer.rollback(True)

    assert rollback["executable"] == first["executable"]
    assert config.settings()["previous_executable"] == second["executable"]
    assert Path(first["executable"]).read_bytes() == Path(second["executable"]).read_bytes() == binary
    assert not config.is_configured(config.settings())
    config.credentials.password_exists.assert_not_called()
    config.credentials.resolve.assert_not_called()


def test_unwritable_directory_is_rejected_before_download(installed, monkeypatch):
    installer, config, _release, _binary = installed
    before = config.settings()
    download = Mock()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.os.access", lambda *_args: False)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen", download)
    with pytest.raises(TunnelError) as failure:
        installer.install(True)
    assert failure.value.code == "install_permission_denied"
    download.assert_not_called()
    assert config.settings() == before


@pytest.mark.parametrize("relative", ["configs/daemon/services/cloudflare-tunnel/bin", "tools"])
def test_install_rejects_other_locations_before_requesting_release(installed, tmp_path, monkeypatch, relative):
    installer, config, _, _ = installed
    release = Mock()
    monkeypatch.setattr(installer, "_release", release)
    directory = tmp_path / relative

    with pytest.raises(TunnelError) as error:
        installer.install(True, str(directory))

    assert error.value.code == "invalid_install_directory"
    assert not directory.exists()
    assert config.settings()["cloudflared_executable"] == "cloudflared"
    release.assert_not_called()


def test_installer_requires_confirmation_without_network(installed, monkeypatch):
    installer, _, _, _ = installed
    release = Mock(side_effect=AssertionError("rede não autorizada"))
    monkeypatch.setattr(installer, "_release", release)
    with pytest.raises(TunnelError) as captured:
        installer.install(False)
    assert captured.value.code == "confirmation_required"
    release.assert_not_called()


def test_configs_binary_cannot_be_used_inspected_or_restored(tmp_path, monkeypatch):
    config = TunnelConfiguration(tmp_path)
    binary = config.path.parent / "custom" / "cloudflared.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"legacy")
    binary.chmod(0o755)
    config.path.write_text(f"schema_version = 1\nprevious_executable = {json.dumps(str(binary))}\n", encoding="utf-8")
    installer = CloudflaredInstaller(config)
    process = Mock(side_effect=AssertionError("O binário em configs não pode ser executado."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", process)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.shutil.which", lambda _command: str(binary))

    for operation in (lambda: installer.use_existing(True, binary),
                      lambda: inspect_cloudflared_directory(binary.parent, root=tmp_path),
                      lambda: config.configure_executable({"cloudflared_executable": str(binary)})):
        with pytest.raises(TunnelError) as denied:
            operation()
        assert denied.value.code == "executable_in_configs"
    with pytest.raises(TunnelError) as denied:
        installer.rollback(True)
    assert denied.value.code == "rollback_unavailable"
    assert runtime_cloudflared_path("cloudflared", root=tmp_path) == ""
    assert binary.read_bytes() == b"legacy"
    process.assert_not_called()


def test_cloudflared_alias_cannot_resolve_into_configs(tmp_path):
    binary = tmp_path / "configs" / "cloudflared.exe"
    binary.parent.mkdir()
    binary.write_bytes(b"legacy")
    alias = tmp_path / binary.name
    try:
        alias.symlink_to(binary)
    except OSError:
        pytest.skip("O ambiente não permite criar symlink.")

    with pytest.raises(TunnelError) as denied:
        ensure_cloudflared_outside_configs(tmp_path, alias)
    assert denied.value.code == "executable_in_configs"


def test_installer_requires_explicit_adoption_and_preserves_external_file(installed, tmp_path):
    installer, config, _, _ = installed
    external = tmp_path / "external.exe"; external.write_bytes(b"previous external binary")
    config.configure({"cloudflared_executable": str(external)}, validate_credentials=False)
    with pytest.raises(TunnelError) as captured:
        installer.install(True)
    assert captured.value.code == "adoption_required"
    result = installer.install(True, adopt=True)
    assert result["previous_executable"] == str(external)
    assert external.read_bytes() == b"previous external binary"


@pytest.mark.parametrize("field,value", [
    ("digest", "sha256:invalid"), ("digest", None),
    ("browser_download_url", "https://untrusted.example/cloudflared.exe"),
    ("size", 0), ("size", None), ("size", 300 * 1024 * 1024),
])
def test_installer_rejects_unverifiable_metadata_without_changing_active_binary(installed, field, value):
    installer, config, release, _ = installed
    previous = config.path.read_bytes()
    release["assets"][0][field] = value
    with pytest.raises(TunnelError):
        installer.install(True)
    assert config.path.read_bytes() == previous
    assert not (config.path.parent / "bin" / "versions").exists()


def test_checksum_failure_never_publishes_download(installed, tmp_path, monkeypatch):
    installer, config, _, _ = installed
    previous = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen", lambda *args, **kwargs: io.BytesIO(b"corrupted"))
    with pytest.raises(TunnelError) as captured:
        installer.install(True)
    assert captured.value.code == "checksum_mismatch"
    assert config.path.read_bytes() == previous
    assert not list((tmp_path / "tmp").iterdir())


def test_execution_validation_failure_keeps_previous_reference(installed, monkeypatch):
    installer, config, _, _ = installed
    previous = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="private"))
    with pytest.raises(TunnelError) as captured:
        installer.install(True)
    assert captured.value.code == "invalid_executable"
    assert "private" not in str(captured.value)
    assert config.path.read_bytes() == previous


def test_installer_does_not_overwrite_existing_version(installed):
    installer, config, _, _ = installed
    destination = cloudflared_bin_path(config.root) / "versions" / "2026.10.7" / "cloudflared.exe"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"unmanaged binary")
    with pytest.raises(TunnelError) as captured:
        installer.install(True)
    assert captured.value.code == "version_conflict"
    assert destination.read_bytes() == b"unmanaged binary"
    assert config.settings()["cloudflared_executable"] == "cloudflared"


def test_repeated_install_preserves_previous_version_without_downloading(installed, monkeypatch):
    installer, config, _, _ = installed
    installer.install(True)
    before = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen",
                        lambda *args, **kwargs: pytest.fail("A versão atual já está disponível localmente."))

    assert installer.install(True)["status"] == "already_current"
    assert config.path.read_bytes() == before
    assert config.settings()["previous_executable"] == "cloudflared"


@pytest.fixture
def external(installed):
    installer, config, release, official = installed
    path = config.root / "external" / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    path.parent.mkdir()
    path.write_bytes(b"previous external executable")
    path.chmod(0o750)
    config.configure_executable({"cloudflared_executable": str(path), "previous_executable": "cloudflared"})
    return installer, config, release, official, path


def test_update_external_keeps_path_permissions_and_configuration(external, monkeypatch):
    installer, config, release, official, path = external
    previous = path.read_bytes()
    mode = stat.S_IMODE(path.stat().st_mode)
    configuration = config.path.read_bytes()
    calls = []

    def run(command, **_options):
        executable = Path(command[0])
        assert command[1:] == ["--version"]
        if executable == path:
            calls.append("previous")
            return SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.6")
        assert executable.is_relative_to(config.root / "tmp")
        assert executable.read_bytes() == official
        calls.append("verified")
        return SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7")

    def before_replace():
        assert calls == ["previous", "verified"]
        assert path.read_bytes() == previous
        assert not config.verified_external_path.exists()
        calls.append("replace")

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)
    result = installer.update_external(True, path, before_replace=before_replace)

    assert result == {"status": "updated", "executable": str(path), "version": "2026.10.7", "digest": release["assets"][0]["digest"]}
    assert calls == ["previous", "verified", "replace"]
    assert path.read_bytes() == official
    assert stat.S_IMODE(path.stat().st_mode) == mode
    assert config.path.read_bytes() == configuration
    assert {key: config.settings()[key] for key in config.VERIFIED_EXTERNAL_KEYS} == {
        "verified_external_executable": str(path.resolve()),
        "verified_external_version": "2026.10.7",
        "verified_external_digest": release["assets"][0]["digest"],
    }
    assert "managed_version" not in config.settings()
    assert not cloudflared_bin_path(config.root).exists()
    assert list((config.root / "tmp").iterdir()) == []


def test_update_external_is_noop_for_identical_bytes(external, monkeypatch):
    installer, config, release, official, path = external
    path.write_bytes(official)
    original = path.stat()
    configuration = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen",
                        Mock(side_effect=AssertionError("O binário oficial já está disponível localmente.")))
    before_replace = Mock(side_effect=AssertionError("Não há substituição nesse caso."))

    assert installer.update_external(True, path, before_replace=before_replace)["status"] == "already_current"
    assert installer._file_revision(path.stat()) == installer._file_revision(original)
    assert config.path.read_bytes() == configuration
    metadata = config.settings()
    assert metadata["verified_external_executable"] == str(path.resolve())
    assert metadata["verified_external_version"] == "2026.10.7"
    assert metadata["verified_external_digest"] == release["assets"][0]["digest"]
    before_replace.assert_not_called()


@pytest.mark.parametrize("already_current", [False, True])
def test_update_external_reports_success_when_verified_record_cannot_be_saved(external, monkeypatch, already_current):
    installer, config, _, official, path = external
    if already_current:
        path.write_bytes(official)
    configuration = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.configuration.write_local_json",
                        Mock(side_effect=PermissionError(13, "local secret detail")))

    result = installer.update_external(True, path)

    assert result["status"] == ("already_current" if already_current else "updated")
    assert "registrar a versão verificada" in result["message"]
    assert "local secret detail" not in result["message"]
    assert path.read_bytes() == official
    assert config.path.read_bytes() == configuration
    assert not config.verified_external_path.exists()
    assert not any(key in config.settings() for key in config.VERIFIED_EXTERNAL_KEYS)


def test_update_external_does_not_record_bytes_changed_after_replacement(external, monkeypatch):
    installer, config, _, _, path = external
    replace = installer._replace_external_file

    def replace_then_change(staged, destination, backup):
        replace(staged, destination, backup)
        destination.write_bytes(b"changed by an external updater")

    monkeypatch.setattr(installer, "_replace_external_file", replace_then_change)

    result = installer.update_external(True, path)

    assert result["status"] == "updated"
    assert "mudou após a troca" in result["message"]
    assert "version" not in result and "digest" not in result
    assert path.read_bytes() == b"changed by an external updater"
    assert not config.verified_external_path.exists()


def test_verified_external_record_survives_managed_selection_without_entering_toml(external):
    installer, config, release, _, path = external
    installer.update_external(True, path)
    config.configure_executable({"cloudflared_executable": "cloudflared", "managed_version": "2026.10.8"})

    settings = config.settings()
    assert settings["cloudflared_executable"] == "cloudflared"
    assert settings["managed_version"] == "2026.10.8"
    assert settings["verified_external_executable"] == str(path.resolve())
    assert settings["verified_external_version"] == "2026.10.7"
    assert settings["verified_external_digest"] == release["assets"][0]["digest"]
    assert "verified_external" not in config.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("invalid_record", ["{", "[]", '{"schema_version": true}', '{"schema_version": 1, "verified_external_version": "2026.10.7"}'])
def test_configuration_ignores_malformed_verified_external_record(external, invalid_record):
    _, config, _, _, path = external
    config.verified_external_path.parent.mkdir(parents=True)
    config.verified_external_path.write_text(invalid_record, encoding="utf-8")

    settings = config.settings()
    assert settings["cloudflared_executable"] == str(path)
    assert not any(key in settings for key in config.VERIFIED_EXTERNAL_KEYS)


def test_configuration_can_read_verified_external_record_without_a_tunnel_config(external):
    installer, config, _, _, path = external
    config.path.unlink()

    installer.update_external(True, path)

    assert not config.path.exists()
    assert config.settings()["verified_external_executable"] == str(path.resolve())
    assert "managed_version" not in config.settings()


def test_update_external_rejects_a_downgrade_before_downloading(external, monkeypatch):
    installer, _, _, _, path = external
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run",
                        Mock(return_value=SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.80")))
    download = Mock(side_effect=AssertionError("Versão local é mais recente."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen", download)
    before_replace = Mock()

    with pytest.raises(TunnelError) as error:
        installer.update_external(True, path, before_replace=before_replace)

    assert error.value.code == "downgrade_refused"
    download.assert_not_called()
    before_replace.assert_not_called()


@pytest.mark.parametrize("failure", ["checksum_mismatch", "invalid_executable"])
def test_update_external_keeps_binary_when_release_does_not_validate(external, monkeypatch, failure):
    installer, config, _, _, path = external
    previous = path.read_bytes()
    if failure == "checksum_mismatch":
        monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen",
                            lambda *_args, **_kwargs: io.BytesIO(b"unverified bytes"))
    else:
        monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run",
                            Mock(return_value=SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.1")))
    before_replace = Mock()

    with pytest.raises(TunnelError) as error:
        installer.update_external(True, path, before_replace=before_replace)

    assert error.value.code == failure
    assert path.read_bytes() == previous
    assert list((config.root / "tmp").iterdir()) == []
    before_replace.assert_not_called()


def test_update_external_refuses_a_file_changed_while_connector_is_paused(external):
    installer, config, _, _, path = external
    before_replace = Mock(side_effect=lambda: path.write_bytes(b"changed by another installer"))

    with pytest.raises(TunnelError) as error:
        installer.update_external(True, path, before_replace=before_replace)

    assert error.value.code == "stale_executable"
    assert path.read_bytes() == b"changed by another installer"
    assert list((config.root / "tmp").iterdir()) == []
    before_replace.assert_called_once_with()


@pytest.mark.parametrize("original_moved", [False, True])
def test_update_external_restores_original_on_failed_replacement(external, monkeypatch, original_moved):
    installer, config, _, _, path = external
    previous = path.read_bytes()
    configuration = config.path.read_bytes()
    config.record_verified_external(path.resolve(), "2026.10.6", "sha256:" + sha256(previous).hexdigest())
    verified_record = config.verified_external_path.read_bytes()

    def replace(_staged, destination, backup):
        if original_moved:
            destination.replace(backup)
        raise PermissionError(13, "private detail")

    monkeypatch.setattr(installer, "_replace_external_file", replace)
    with pytest.raises(TunnelError) as error:
        installer.update_external(True, path)

    assert error.value.code == "external_update_permission_denied"
    assert "private detail" not in str(error.value)
    assert path.read_bytes() == previous
    assert config.path.read_bytes() == configuration
    assert config.verified_external_path.read_bytes() == verified_record
    assert list((config.root / "tmp").iterdir()) == []


def test_update_external_retries_a_transient_windows_sharing_error_once(external, monkeypatch):
    installer, config, _, official, path = external
    publish = installer._replace_external_file
    sharing_error = PermissionError("sharing violation")
    sharing_error.winerror = 32
    original = path.read_bytes()
    attempts = []

    def replace(staged, destination, backup):
        attempts.append(destination.read_bytes())
        if len(attempts) == 1:
            raise sharing_error
        publish(staged, destination, backup)

    monkeypatch.setattr(installer, "_replace_external_file", replace)
    before_replace = Mock()

    assert installer.update_external(True, path, before_replace=before_replace)["status"] == "updated"
    before_replace.assert_called_once_with()
    assert attempts == [original, original]
    assert path.read_bytes() == official
    assert list((config.root / "tmp").iterdir()) == []


@pytest.mark.parametrize("external_volume", [True, False])
def test_update_external_only_stages_in_another_volume_outside_instance(external, monkeypatch, external_volume):
    original_installer, config, _, official, external_path = external
    installer = CloudflaredInstaller(TunnelConfiguration(config.root / "instance"))
    monkeypatch.setattr(installer, "_release", original_installer._release)
    destination = external_path
    if not external_volume:
        destination = installer.configuration.root / external_path.name
        destination.parent.mkdir()
        destination.write_bytes(external_path.read_bytes())
        destination.chmod(0o750)
    previous = destination.read_bytes()
    staging_root = installer.configuration.root / "tmp"
    stat_path = Path.stat

    def stat_with_other_volume(path, *, follow_symlinks=True):
        info = stat_path(path, follow_symlinks=follow_symlinks)
        if follow_symlinks and path.parent == staging_root and path.name.startswith("cloudflared-update-"):
            return SimpleNamespace(st_dev=info.st_dev + 1)
        return info

    monkeypatch.setattr(Path, "stat", stat_with_other_volume)
    if external_volume:
        def before_replace():
            copies = list(destination.parent.glob(".cloudflared-update-*/" + destination.name))
            assert len(copies) == 1 and copies[0].read_bytes() == official
            assert destination.read_bytes() == previous

        assert installer.update_external(True, destination, before_replace=before_replace)["status"] == "updated"
        assert destination.read_bytes() == official
    else:
        with pytest.raises(TunnelError) as error:
            installer.update_external(True, destination)
        assert error.value.code == "external_update_cross_volume"
        assert destination.read_bytes() == previous
    assert list(staging_root.iterdir()) == []
    assert list(destination.parent.glob(".cloudflared-update-*")) == []


@pytest.mark.parametrize("selected_managed", [True, False])
def test_uninstall_preserves_external_binary_and_tunnel_configuration(installed, selected_managed):
    installer, config, _, _ = installed
    external = config.root / "external" / "cloudflared.exe"
    external.parent.mkdir()
    external.write_bytes(b"external executable")
    external.chmod(0o700)
    config.configure_executable({"cloudflared_executable": str(external)})
    managed = Path(installer.install(True, adopt=True)["executable"])
    older = managed.parent.parent / "2026.10.6" / managed.name
    older.parent.mkdir()
    older.write_bytes(b"older managed release")
    unrelated = older.parent / "custom.txt"
    unrelated.write_text("retained", encoding="utf-8")
    if not selected_managed:
        installer.use_existing(True, external)

    with pytest.raises(TunnelError) as raised:
        installer.uninstall(False)
    assert raised.value.code == "confirmation_required"
    assert managed.is_file() and older.is_file()

    assert installer.uninstall(True) == {"status": "uninstalled"}
    assert installer.uninstall(True) == {"status": "uninstalled"}
    settings = config.settings()
    assert settings["cloudflared_executable"] == str(external)
    assert settings["hostname"] == "gateway.example.com"
    assert not any(settings.get(key) for key in ("install_directory", "managed_version", "managed_digest", "previous_executable",
                                                  "previous_version", "previous_digest"))
    assert not managed.exists() and not older.exists()
    assert external.read_bytes() == b"external executable"
    assert unrelated.read_text(encoding="utf-8") == "retained"


def test_uninstall_restores_releases_when_saving_selection_fails(installed, monkeypatch):
    installer, config, _, binary = installed
    managed = Path(installer.install(True)["executable"])
    before = config.path.read_bytes()
    monkeypatch.setattr(config, "configure_executable", Mock(side_effect=OSError("write denied")))

    with pytest.raises(TunnelError) as error:
        installer.uninstall(True)

    assert error.value.code == "uninstall_permission_denied"
    assert managed.read_bytes() == binary
    assert config.path.read_bytes() == before
    assert not list((config.root / "tmp").iterdir())


def test_uninstall_does_not_fall_back_to_managed_binary_from_path(installed, monkeypatch):
    installer, config, _, _ = installed
    managed = Path(installer.install(True)["executable"])
    older = managed.parent.parent / "2026.10.6" / managed.name
    older.parent.mkdir()
    older.write_bytes(b"another managed release")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.shutil.which", lambda executable: str(older))

    installer.uninstall(True)

    assert config.settings()["cloudflared_executable"] == "cloudflared"
    assert not managed.exists() and not older.exists()


def test_failed_config_commit_removes_only_new_version(installed, monkeypatch):
    installer, config, _, _ = installed
    original = config.path.read_bytes()
    monkeypatch.setattr(config, "configure_executable", Mock(side_effect=OSError("commit failed")))
    with pytest.raises(TunnelError):
        installer.install(True)
    assert not (cloudflared_bin_path(config.root) / "versions" / "2026.10.7" / "cloudflared.exe").exists()
    assert config.path.read_bytes() == original


def test_executable_os_failure_reports_type_and_errno_without_private_details(installed, monkeypatch):
    installer, config, _, _ = installed
    original = config.path.read_bytes()
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", Mock(side_effect=PermissionError(13, "password=private", "C:/private/path.exe")))
    with pytest.raises(TunnelError) as failure:
        installer.install(True)
    assert failure.value.code == "invalid_executable"
    assert "PermissionError" in str(failure.value) and "errno 13" in str(failure.value)
    assert "password=private" not in str(failure.value) and "C:/private" not in str(failure.value)
    assert config.path.read_bytes() == original


def test_failed_partial_final_copy_is_cleaned_without_changing_reference(installed, monkeypatch):
    installer, config, _, _ = installed
    original = config.path.read_bytes()
    import shutil
    original_copy = shutil.copyfileobj
    def copy(source, destination):
        if "versions" in str(getattr(destination, "name", "")):
            destination.write(b"partial")
            raise OSError("write failed")
        return original_copy(source, destination)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.shutil.copyfileobj", copy)
    with pytest.raises(TunnelError):
        installer.install(True)
    assert not (cloudflared_bin_path(config.root) / "versions" / "2026.10.7" / "cloudflared.exe").exists()
    assert config.path.read_bytes() == original


def test_selected_release_must_match_verified_release_metadata(installed):
    installer, config, _, _ = installed
    previous = config.path.read_bytes()
    with pytest.raises(TunnelError) as captured:
        installer.install(True, version="2026.10.6")
    assert captured.value.code == "invalid_release"
    assert config.path.read_bytes() == previous


def test_installer_reports_permission_and_space_failures_separately(installed, monkeypatch):
    installer, _, _, _ = installed
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.shutil.disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(TunnelError) as captured:
        installer.install(True)
    assert captured.value.code == "insufficient_space"


def test_rollback_validates_and_swaps_references_without_deleting_versions(installed, tmp_path):
    installer, config, _, binary = installed
    previous = tmp_path / "previous.exe"; previous.write_bytes(binary)
    config.configure({"previous_executable": str(previous), "previous_version": "2026.10.7", "previous_digest": "sha256:" + sha256(binary).hexdigest()}, validate_credentials=False)
    result = installer.rollback(True)
    assert result["executable"] == str(previous)
    assert config.settings()["cloudflared_executable"] == str(previous)
    assert previous.is_file()


def test_rollback_refuses_missing_or_modified_previous_version(installed, tmp_path, monkeypatch):
    installer, config, _, binary = installed
    with pytest.raises(TunnelError) as captured:
        installer.rollback(True)
    assert captured.value.code == "rollback_unavailable"
    previous = tmp_path / "previous.exe"; previous.write_bytes(b"modified")
    config.configure({"previous_executable": str(previous), "previous_version": "2026.10.7", "previous_digest": "sha256:" + sha256(binary).hexdigest()}, validate_credentials=False)
    execute = Mock(side_effect=AssertionError("Binário alterado não pode ser executado."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", execute)
    with pytest.raises(TunnelError) as captured:
        installer.rollback(True)
    assert captured.value.code == "checksum_mismatch"
    execute.assert_not_called()
    with pytest.raises(TunnelError):
        installer.rollback(False)


@pytest.mark.parametrize("local,latest,expected", [("2026.10.7", "2026.10.7", False), ("2026.9.10", "2026.10.1", True), ("2026.11.0", "2026.10.7", False)])
def test_inspect_existing_directory_compares_numeric_versions_without_download(tmp_path, monkeypatch, local, latest, expected):
    binary = tmp_path / "cloudflared-windows-amd64.exe"; binary.write_bytes(b"existing")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=f"cloudflared version {local}", stderr=""))
    monkeypatch.setattr(CloudflaredInstaller, "_release", staticmethod(lambda: {"tag_name": latest}))
    download = Mock(side_effect=AssertionError("Inspeção não baixa nem instala."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.urllib.request.urlopen", download)

    result = inspect_cloudflared_directory(tmp_path)

    assert result["candidates"] == [{"executable": str(binary.resolve()), "version": local}]
    assert result["latest_version"] == latest and result["update_available"] is expected
    assert not result["errors"] and result["latest_error"] is None
    assert binary.read_bytes() == b"existing" and list(tmp_path.iterdir()) == [binary]
    download.assert_not_called()


def test_inspect_keeps_existing_binary_usable_when_latest_release_is_unavailable(tmp_path, monkeypatch):
    binary = tmp_path / "cloudflared.exe"; binary.write_bytes(b"existing")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr=""))
    monkeypatch.setattr(CloudflaredInstaller, "_release", staticmethod(Mock(side_effect=TunnelError("release_unavailable", "Consulta oficial indisponível."))))

    result = inspect_cloudflared_directory(tmp_path)

    assert result["candidates"][0]["executable"] == str(binary.resolve())
    assert result["latest_version"] is None and result["update_available"] is None
    assert result["latest_error"] == "Consulta oficial indisponível."


def test_inspect_distinguishes_missing_and_invalid_binaries_and_finds_current_managed_version(tmp_path, monkeypatch):
    current = tmp_path / "versions" / "2026.10.7" / "cloudflared.exe"; current.parent.mkdir(parents=True); current.write_bytes(b"managed")
    invalid = tmp_path / "cloudflared.exe"; invalid.write_bytes(b"invalid")
    def run(command, **_kwargs):
        return SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7" if str(command[0]) == str(current.resolve()) else "some other product", stderr="")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)
    monkeypatch.setattr(CloudflaredInstaller, "_release", staticmethod(lambda: {"tag_name": "2026.10.7"}))

    result = inspect_cloudflared_directory(tmp_path, str(current))
    empty = inspect_cloudflared_directory(tmp_path / "missing")

    assert result["candidates"] == [{"executable": str(current.resolve()), "version": "2026.10.7"}]
    assert result["errors"][0]["executable"] == str(invalid) and result["errors"][0]["code"] == "invalid_executable"
    assert empty["candidates"] == [] and empty["errors"] == []
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("problem", [PermissionError(13, "private-path"), subprocess.TimeoutExpired("cloudflared", 10)])
def test_existing_probe_reports_execution_failure_without_private_output(tmp_path, monkeypatch, problem):
    binary = tmp_path / "cloudflared.exe"; binary.write_bytes(b"existing")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", Mock(side_effect=problem))
    with pytest.raises(TunnelError) as failure:
        probe_cloudflared(binary)
    assert failure.value.code == "invalid_executable" and "private-path" not in str(failure.value)
    assert "errno 13" in str(failure.value) if isinstance(problem, PermissionError) else "10 segundos" in str(failure.value)


@pytest.mark.parametrize("kind", ["relative", "missing", "directory", "link"])
def test_existing_probe_rejects_nonregular_paths_before_execution(tmp_path, monkeypatch, kind):
    binary = tmp_path / "cloudflared.exe"
    if kind == "relative": candidate = Path("cloudflared.exe")
    elif kind == "directory": binary.mkdir(); candidate = binary
    elif kind == "link":
        target = tmp_path / "target.exe"; target.write_bytes(b"existing")
        try: binary.symlink_to(target)
        except OSError: pytest.skip("Links simbólicos indisponíveis neste usuário.")
        candidate = binary
    else: candidate = binary
    execute = Mock(side_effect=AssertionError("Não executar caminho recusado."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", execute)
    with pytest.raises(TunnelError): probe_cloudflared(candidate)
    execute.assert_not_called()


def test_use_existing_from_empty_instance_changes_only_reference_without_vault_or_download(tmp_path, monkeypatch):
    binary = tmp_path / "external" / "cloudflared.exe"; binary.parent.mkdir(); binary.write_bytes(b"existing")
    credentials = Mock(); credentials.password_exists.side_effect = AssertionError("Não consultar cofre."); credentials.resolve.side_effect = AssertionError("Não resolver segredo.")
    config = TunnelConfiguration(tmp_path, credentials=credentials)
    installer = CloudflaredInstaller(config)
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr=""))
    monkeypatch.setattr(installer, "_release", Mock(side_effect=AssertionError("Seleção não consulta release.")))

    result = installer.use_existing(True, binary)
    settings = config.settings()

    assert result["executable"] == settings["cloudflared_executable"] == str(binary.resolve())
    assert settings["install_directory"] == settings["managed_version"] == settings["managed_digest"] == ""
    assert not config.is_configured(settings) and binary.read_bytes() == b"existing"
    credentials.password_exists.assert_not_called(); credentials.resolve.assert_not_called()


def test_use_existing_requires_confirmation_and_preserves_managed_rollback(installed, tmp_path, monkeypatch):
    installer, config, _release, binary = installed
    before = installer.install(True)
    external = tmp_path / "outside.exe"; external.write_bytes(b"external")
    with pytest.raises(TunnelError) as failure: installer.use_existing(False, external)
    assert failure.value.code == "confirmation_required"
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.11.0", stderr=""))

    installer.use_existing(True, external)
    installer.use_existing(True, external)

    settings = config.settings()
    assert settings["previous_executable"] == before["executable"]
    assert settings["previous_version"] == "2026.10.7" and settings["previous_digest"] == before["digest"]
    assert external.read_bytes() == b"external" and Path(before["executable"]).read_bytes() == binary


def test_reselecting_managed_binary_preserves_verified_metadata_only_when_unchanged(installed, monkeypatch):
    installer, config, _release, _binary = installed
    installed_result = installer.install(True)
    before = config.settings()

    installer.use_existing(True, installed_result["executable"])
    assert config.settings() == before

    Path(installed_result["executable"]).write_bytes(b"externally replaced")
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="cloudflared version 2026.10.7", stderr=""))
    installer.use_existing(True, installed_result["executable"])

    assert config.settings()["managed_version"] == config.settings()["managed_digest"] == ""
    assert config.settings()["previous_executable"] == before["previous_executable"]

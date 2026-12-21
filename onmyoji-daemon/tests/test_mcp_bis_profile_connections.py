"""Sondagens administrativas de perfis BIS antes da ativação no MCP."""

from copy import deepcopy
import subprocess
from unittest.mock import Mock, call

import pytest

from onmyoji_daemon.mcp.bis2cmd import Bis2CmdError, Bis2CmdService
from onmyoji_daemon.mcp.bis10cmd import Bis10CmdError, Bis10CmdService
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.credentials import CredentialError


@pytest.fixture(params=["bis2cmd", "bis10cmd"])
def candidate(request, tmp_path):
    jar = tmp_path / "BISCMD.jar"
    jar.write_bytes(b"jar")
    config = McpConfiguration(tmp_path)
    profile = {"enabled": False, "description": "Homologação", "jar_path": str(jar),
               "working_dir": str(tmp_path), "host": "bis.interno", "port": 8081}
    if request.param == "bis2cmd":
        profile.update(java_options="-Xmx256m", credential_profile="infra", credential_entry_path="WildFly",
                       username_field="username", password_field="notes", readable_roots=[], writable_roots=[])
        return Bis2CmdService(tmp_path, Mock()), Bis2CmdError, profile, config.bis2cmd()["defaults"]
    (tmp_path / "libs").mkdir()
    profile.update(locale="pt-BR", jndi_credential_profile="infra", jndi_credential_entry_path="JNDI",
                   jndi_username_field="username", jndi_password_field="password", bis_credential_profile="financeiro",
                   bis_credential_entry_path="BIS10", bis_username_field="url", bis_password_field="notes")
    return Bis10CmdService(tmp_path, Mock()), Bis10CmdError, profile, config.bis10cmd()["defaults"]


def test_probe_authenticates_without_publishing_or_returning_data(candidate, monkeypatch):
    service, error, profile, defaults = candidate
    before = deepcopy((profile, defaults))
    service.credentials.resolve.side_effect = ["login-a", "secret-a", "login-b", "secret-b"]
    bis2 = isinstance(service, Bis2CmdService)
    response = (Mock(returncode=0, stdout=b'BISJSON {"id":2}', stderr=b"") if bis2
                else Mock(returncode=0, stdout="pong", stderr=""))
    run = Mock(return_value=response)
    monkeypatch.setattr(subprocess, "run", run)

    assert service.runtime_available(profile)
    assert service.check_profile_connection(profile, defaults) is None
    assert (profile, defaults) == before
    assert not service.path.exists()
    with pytest.raises(error) as missing:
        service.test_connection("homologacao")
    assert missing.value.code == "config_not_found"
    run.assert_called_once()
    argv, options = run.call_args.args[0], run.call_args.kwargs
    environment = options["env"]
    assert options["cwd"] == profile["working_dir"]
    assert options["timeout"] == defaults["timeout_seconds"]
    assert environment["BISCMD_HOST"] == "bis.interno"
    assert environment["BISCMD_PORT"] == "8081"
    if bis2:
        assert argv == ["java", "-Xmx256m", "-jar", profile["jar_path"], "-facade", "-companiesList"]
        assert service.credentials.resolve.call_args_list == [
            call("infra", "WildFly", "username"), call("infra", "WildFly", "notes")]
        assert environment["BISCMD_USER"] == "login-a"
        assert environment["BISCMD_PASSWORD"] == "secret-a"
    else:
        assert argv == ["java", "-Dfile.encoding=UTF-8", "-jar", profile["jar_path"], "-connect", "-ping"]
        assert service.credentials.resolve.call_args_list == [
            call("infra", "JNDI", "username"), call("infra", "JNDI", "password"),
            call("financeiro", "BIS10", "url"), call("financeiro", "BIS10", "notes")]
        assert environment["BISCMD_LOCALE"] == "pt-BR"
        assert environment["BISCMD_JNDI_USER"] == "login-a"
        assert environment["BISCMD_JNDI_PASSWORD"] == "secret-a"
        assert environment["BISCMD_BIS_USER"] == "login-b"
        assert environment["BISCMD_BIS_PASSWORD"] == "secret-b"


@pytest.mark.parametrize("missing", ["jar_path", "working_dir", "invalid", "null"])
def test_invalid_runtime_never_opens_vault(candidate, missing):
    service, error, profile, defaults = candidate
    if missing == "invalid":
        profile["jar_path"] = None
    elif missing == "null":
        profile = None
    else:
        profile[missing] += ".missing"
    assert not service.runtime_available(profile)
    with pytest.raises(error) as problem:
        service.check_profile_connection(profile, defaults)
    assert problem.value.code == "runtime_not_found"
    service.credentials.resolve.assert_not_called()


def test_bis10_requires_libs_before_opening_either_vault(tmp_path):
    jar = tmp_path / "BISCMD.jar"
    jar.write_bytes(b"jar")
    profile = {"jar_path": str(jar), "working_dir": str(tmp_path)}
    service = Bis10CmdService(tmp_path, Mock())
    assert Bis2CmdService.runtime_available(profile)
    assert not service.runtime_available(profile)
    with pytest.raises(Bis10CmdError) as problem:
        service.check_profile_connection(profile, {})
    assert problem.value.code == "runtime_not_found"
    service.credentials.resolve.assert_not_called()


@pytest.mark.parametrize("failure", ["credentials", "process", "timeout", "response"])
def test_probe_never_discloses_client_errors(candidate, failure, monkeypatch):
    service, error, profile, defaults = candidate
    service.credentials.resolve.return_value = "secret"
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    if failure == "credentials":
        service.credentials.resolve.side_effect = CredentialError("unavailable", "secret")
    elif failure == "process":
        run.side_effect = OSError("secret")
    elif failure == "timeout":
        run.side_effect = subprocess.TimeoutExpired(["java"], timeout=1, stderr=b"secret")
    else:
        message = b"secret" if isinstance(service, Bis2CmdService) else "secret"
        run.return_value = Mock(returncode=1, stdout=message, stderr=message)
    with pytest.raises(error) as problem:
        service.check_profile_connection(profile, defaults)
    assert problem.value.code == "connection_failed"
    assert "secret" not in str(problem.value)
    assert getattr(problem.value, "data", None) is None
    assert profile["enabled"] is False
    assert not service.path.exists()
    if failure == "credentials":
        run.assert_not_called()

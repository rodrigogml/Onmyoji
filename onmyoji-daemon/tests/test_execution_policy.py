"""Contrato da política compartilhada em instalações reais e gravações interrompidas."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import tomllib
from unittest.mock import Mock

import pytest

from onmyoji_daemon import launcher, management, state_layout
from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.execution_gateway import execution_policy as policy
from onmyoji_daemon.instance import telegram_configuration_path
from onmyoji_daemon.state_layout import execution_policy_path, migrate_installation, telegram_state_path
from onmyoji_daemon.supervisor import Supervisor
from onmyoji_daemon.telegram import Settings


def _write(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")


def _settings(root: Path) -> Settings:
    _write(root / "configs/onmyoji-system.toml", f'[codex]\nproject_directory = "{root.as_posix()}"\n')
    _write(root / "configs/daemon/daemon.toml", "[app_server]\nenabled = true\n")
    return Settings.load(root, telegram_configuration_path(root).parent)


@pytest.mark.parametrize("entry", ["installation", "daemon", "notification", "launcher"])
def test_new_installation_uses_separate_defaults_without_legacy_keys(tmp_path, entry):
    assert policy.read_policy(tmp_path) == {
        "max_parallel_conversations": 1, "turn_timeout_seconds": 900, "turn_timeout_enabled": True,
        "interrupt_grace_seconds": 15, "max_pending_items": 50, "max_global_pending_items": 1024,
        "post_turn_results": False,
    }
    assert not execution_policy_path(tmp_path).exists()
    if entry == "installation":
        migrate_installation(tmp_path)
    elif entry == "daemon":
        assert management.prepare_instance(tmp_path)[0]
    elif entry == "notification":
        NotificationConfiguration(tmp_path).configure({"telegram_receiver_enabled": False})
    else:
        launcher._bootstrap(tmp_path, telegram_configuration_path(tmp_path).parent)
    path = execution_policy_path(tmp_path)
    assert path == tmp_path / "configs/daemon/services/gateway/execution.toml"
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {"schema_version": 1, **policy.DEFAULTS}
    channel = telegram_configuration_path(tmp_path)
    if entry in {"notification", "launcher"}:
        document = tomllib.loads(channel.read_text(encoding="utf-8"))
        for section in ("agent", "limits"):
            assert not (document.get(section, {}).keys() & policy.DEFAULTS.keys())
    else:
        assert not channel.exists()


def test_migration_preserves_channels_and_reconciles_each_field_on_current_layout(tmp_path):
    state_layout.migrate(tmp_path)
    channel = telegram_configuration_path(tmp_path)
    path = execution_policy_path(tmp_path)
    _write(channel, 'schema_version=1\n[telegram]\nvault_profile="Cofre"\ntoken_entry="Perfil:Bot"\n'
                    '[agent]\nmax_parallel_conversations=4\nturn_timeout_seconds=654\nbusy_input_policy="steer"\n'
                    'interrupt_grace_seconds=17\npost_turn_results=true\n[limits]\npreparation_workers=8\n'
                    'max_pending_items=7\ncontext_max_messages=37\n[totp]\nreal_password_entry="Privado"\n'
                    '[extra]\n"campo especial"=[1,2]\nmetadados={data=2026-12-22, nome="São Paulo"}\n')
    before = tomllib.loads(channel.read_text(encoding="utf-8"))
    _write(path, "max_parallel_conversations=2\nturn_timeout_seconds=0\nturn_timeout_enabled=false\n"
                 "max_pending_items=true\nmax_global_pending_items=101\npost_turn_results=false\nunknown=true\n")
    backups = [directory / "config-before-delegation-v1.toml"
               for directory in (channel.parent, telegram_state_path(tmp_path))]
    for backup in backups:
        _write(backup, "antigo")
    unaffected = {path.with_name("config.toml"): "schema_version=1\nhttp_port=39395\n",
                  path.with_name("media.json"): '{"telegram_options": {"poll_timeout": 32}}',
                  telegram_state_path(tmp_path) / "gateway-before-delegation-v0.sqlite3": "preservar"}
    for item, content in unaffected.items():
        _write(item, content)
    expected = {"max_parallel_conversations": 2, "turn_timeout_seconds": 654, "turn_timeout_enabled": False,
                "interrupt_grace_seconds": 17, "max_pending_items": 7, "max_global_pending_items": 101,
                "post_turn_results": False}
    assert policy.read_policy(tmp_path) == expected
    migrate_installation(tmp_path)
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {"schema_version": 1, **expected}
    assert policy.read_policy(tmp_path) == expected
    settings = _settings(tmp_path)
    assert settings.turn_timeout is None and settings.parallel == 2
    assert (settings.max_pending_items, settings.max_global_pending_items, settings.interrupt_grace_seconds) == (7, 101, 17)
    assert not settings.post_turn_results and settings.preparation_workers == 8 and settings.busy_input_policy == "steer"
    assert tomllib.loads(channel.read_text(encoding="utf-8")) == {
        **before, "schema_version": 2, "agent": {"busy_input_policy": "steer"},
        "limits": {"context_max_messages": 37, "preparation_workers": 8},
    }
    assert not any(backup.exists() for backup in backups)
    assert all(item.read_text(encoding="utf-8") == content for item, content in unaffected.items())
    assert not list((tmp_path / "tmp").glob("gateway-config-*"))
    published = path.stat().st_mtime_ns, channel.stat().st_mtime_ns
    migrate_installation(tmp_path)
    assert (path.stat().st_mtime_ns, channel.stat().st_mtime_ns) == published


def test_malformed_options_do_not_discard_valid_fields_or_channel_credentials(tmp_path):
    channel = telegram_configuration_path(tmp_path)
    _write(channel, 'schema_version="ilegível"\n[telegram]\nvault_profile="Cofre"\ntoken_entry="Bot"\n'
                    '[agent]\nmax_pending_items=6\nturn_timeout_seconds=invalid\n'
                    '[limits]\nturn_timeout_seconds=123\nmax_parallel_conversations=3\n')
    _write(execution_policy_path(tmp_path), "max_parallel_conversations=0\npost_turn_results=true\nturn_timeout_seconds=[\n")
    migrate_installation(tmp_path)
    settings = _settings(tmp_path)
    assert settings.turn_timeout == 123 and settings.parallel == 3 and settings.max_pending_items == 6
    assert settings.vault_profile == "Cofre" and settings.token_entry == "Bot"
    assert settings.post_turn_results
    migrated = tomllib.loads(channel.read_text(encoding="utf-8"))
    assert migrated["agent"] == {} and migrated["limits"] == {}


@pytest.mark.parametrize("content", ["", "schema_version=true\nagent=[]\nlimits=false\n", "schema_version=2\n[agent]\nturn_timeout_seconds=0\n"])
def test_web_without_bot_uses_defaults_and_retains_duration(tmp_path, content):
    channel = telegram_configuration_path(tmp_path)
    _write(channel.with_name("notification.json"), json.dumps({"schema_version": 1, "telegram_receiver_enabled": False}))
    if content:
        _write(channel, content)
    migrate_installation(tmp_path)
    assert _settings(tmp_path).turn_timeout == 900
    policy.save_policy(tmp_path, policy.DEFAULTS | {"turn_timeout_enabled": False})
    assert _settings(tmp_path).turn_timeout is None
    assert policy.read_policy(tmp_path)["turn_timeout_seconds"] == 900
    if not content:
        assert not channel.exists()


@pytest.mark.parametrize("values", [
    None, {}, policy.DEFAULTS | {"other": 42}, policy.DEFAULTS | {"turn_timeout_enabled": 0},
    policy.DEFAULTS | {"turn_timeout_seconds": False}, policy.DEFAULTS | {"turn_timeout_seconds": 0},
    policy.DEFAULTS | {"turn_timeout_seconds": 2**63}, policy.DEFAULTS | {"interrupt_grace_seconds": 61},
    policy.DEFAULTS | {"max_pending_items": -1}, policy.DEFAULTS | {"max_global_pending_items": 0.5},
    policy.DEFAULTS | {"post_turn_results": "false"}, policy.DEFAULTS | {"max_parallel_conversations": 17},
])
def test_invalid_submission_leaves_existing_file_untouched(tmp_path, values):
    path = execution_policy_path(tmp_path)
    policy.save_policy(tmp_path, policy.DEFAULTS)
    original = path.read_bytes()
    with pytest.raises(ValueError):
        policy.save_policy(tmp_path, values)
    assert path.read_bytes() == original


def test_interrupted_migration_can_finish_after_publication(tmp_path, monkeypatch):
    channel = telegram_configuration_path(tmp_path)
    _write(channel, "schema_version=2\n[agent]\nturn_timeout_seconds=777\n")
    original = channel.read_bytes()
    publish = policy.publish_file

    def fail_cleanup(source, destination, **kwargs):
        assert source.parent == tmp_path / "tmp"
        if destination == channel:
            raise PermissionError("ocupado")
        publish(source, destination, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(policy, "publish_file", fail_cleanup)
        with pytest.raises(state_layout.StateLayoutError):
            migrate_installation(tmp_path)
    assert channel.read_bytes() == original
    assert execution_policy_path(tmp_path).is_file()
    assert not list((tmp_path / "tmp").glob("gateway-config-*"))
    migrate_installation(tmp_path)
    assert policy.read_policy(tmp_path)["turn_timeout_seconds"] == 777
    assert b"turn_timeout_seconds" not in channel.read_bytes()


def test_migration_requires_a_stopped_daemon_and_verified_destination(tmp_path, monkeypatch):
    channel = telegram_configuration_path(tmp_path)
    _write(channel, "schema_version=2\n[agent]\nmax_parallel_conversations=4\n")
    original = channel.read_bytes()
    monkeypatch.setattr(policy, "_active", lambda _root: True)
    with pytest.raises(state_layout.StateLayoutError, match="Pare o daemon"):
        policy.migrate_policy(tmp_path)
    assert not execution_policy_path(tmp_path).exists() and channel.read_bytes() == original
    monkeypatch.setattr(policy, "_active", lambda _root: False)
    monkeypatch.setattr(policy, "save_policy", lambda root, values: _write(execution_policy_path(root), "schema_version=1\n"))
    with pytest.raises(ValueError, match="mudou"):
        policy.migrate_policy(tmp_path)
    assert channel.read_bytes() == original


def test_launcher_checks_process_loss_even_when_unlimited(tmp_path):
    policy.save_policy(tmp_path, policy.DEFAULTS | {"turn_timeout_enabled": False})
    client = Mock()
    client.running.side_effect = [True, False]
    event = Mock()
    event.is_set.return_value = False
    with pytest.raises(launcher.CodexProtocolError):
        launcher._wait_for_turn(tmp_path, client, event)
    event.wait.assert_called_once_with(1)


def test_configuration_cannot_be_published_through_a_redirected_directory(tmp_path, monkeypatch):
    original = Path.resolve
    directory = execution_policy_path(tmp_path).parent

    def redirected(path):
        return tmp_path / "outro" if path.parent == directory else original(path)

    monkeypatch.setattr(Path, "resolve", redirected)
    with pytest.raises(ValueError, match="Caminho"):
        policy.save_policy(tmp_path, policy.DEFAULTS)
    with pytest.raises(state_layout.StateLayoutError, match="locais"):
        policy.migrate_policy(tmp_path)
    assert not directory.exists() and not (tmp_path / "outro").exists()


def test_supervisor_uses_the_shared_grace_even_if_no_turn_timeout_is_configured(tmp_path):
    _write(telegram_configuration_path(tmp_path), "schema_version=2\n[agent]\ninterrupt_grace_seconds=4\n")
    policy.save_policy(tmp_path, policy.DEFAULTS | {"turn_timeout_enabled": False, "interrupt_grace_seconds": 42})
    supervisor = Mock(onmyoji_root=tmp_path)
    supervisor.publications.lock = threading.RLock()
    service = Mock(process_group=None)
    service.process.poll.return_value = None
    supervisor.services = {"telegram": service}
    Supervisor._stop(supervisor, "telegram")
    supervisor._call_service.assert_called_once_with("telegram", "shutdown", {}, timeout=47, skip_busy=True)
    service.process.wait.assert_called_once_with(timeout=47)


def test_launcher_follows_extensions_without_restarting_clock(tmp_path, monkeypatch):
    policy.save_policy(tmp_path, policy.DEFAULTS | {"turn_timeout_seconds": 1})
    event = Mock()
    event.is_set.return_value = False
    current = 0
    monkeypatch.setattr(launcher, "time", Mock(monotonic=lambda: current))

    def update(wait):
        nonlocal current
        current += wait
        policy.save_policy(tmp_path, policy.DEFAULTS | {"turn_timeout_seconds": 3 if current == 1 else 1})

    event.wait.side_effect = update
    assert not launcher._wait_for_turn(tmp_path, Mock(), event)
    assert current == 3
    done = threading.Event()
    done.set()
    assert launcher._wait_for_turn(tmp_path, Mock(), done)

"""Prazos e transições da recuperação de transporte Cloudflare."""
from onmyoji_daemon.cloudflare_tunnel import connector_recovery
from onmyoji_daemon.cloudflare_tunnel.connector_recovery import ConnectorRecovery


def test_short_disconnect_and_new_failure_receive_independent_grace():
    policy = ConnectorRecovery(grace_seconds=10)

    assert not policy.observe(True, 1)
    assert not policy.observe(False, 2)
    assert not policy.observe(True, 11)
    assert not policy.observe(False, 12)
    assert not policy.observe(False, 21)
    assert policy.observe(False, 22)


def test_startup_gives_native_fallback_extra_time():
    policy = ConnectorRecovery(grace_seconds=10)
    policy.started(5)

    assert not policy.observe(False, 24)
    assert policy.observe(False, 25)
    assert not policy.observe(True, 26)
    assert not policy.observe(False, 27)
    assert policy.observe(False, 37)


def test_failures_back_off_until_the_connector_is_stably_ready(monkeypatch):
    monkeypatch.setattr(connector_recovery.random, "uniform", lambda _low, high: high)
    policy = ConnectorRecovery(grace_seconds=5, stable_seconds=20)

    assert not policy.observe(False, 10)
    for _ in range(10):
        policy.failed(10)
    assert policy.status(10)["retry_in_seconds"] == 60
    assert not policy.observe(False, 69)
    assert policy.observe(False, 70)

    policy.started(70)
    assert not policy.observe(True, 75)
    assert not policy.observe(True, 94)
    assert policy.status(94)["failed_attempts"] == 10
    assert not policy.observe(True, 95)
    assert policy.status(95)["failed_attempts"] == 0

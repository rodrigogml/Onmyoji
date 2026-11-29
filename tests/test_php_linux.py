from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from webui import php_linux


@pytest.fixture
def linux(monkeypatch):
    terminal = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(php_linux, "sys", SimpleNamespace(platform="linux", stdin=terminal))

    def release(release_info, managers):
        monkeypatch.setattr(php_linux.platform, "freedesktop_os_release", lambda: release_info)
        monkeypatch.setattr(
            php_linux, "_system_tool",
            lambda name: Path("/usr/bin") / name if name in managers else None,
        )

    return release


@pytest.mark.parametrize(("release", "manager", "package", "operation"), [
    ({"ID": "ubuntu", "VERSION_ID": "24.04"}, "apt-get", "php-cli", "install"),
    ({"ID": "debian", "VERSION_ID": "12"}, "apt-get", "php-cli", "install"),
    ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "21.3"}, "apt-get", "php-cli", "install"),
    ({"ID": "fedora", "VERSION_ID": "44"}, "dnf", "php-cli", "install"),
    ({"ID": "rocky", "ID_LIKE": "rhel fedora", "VERSION_ID": "9.8"}, "dnf", "php:8.2/minimal", "module"),
    ({"ID": "rhel", "VERSION_ID": "8.10"}, "yum", "php:8.2/minimal", "module"),
    ({"ID": "rhel", "VERSION_ID": "10.2"}, "dnf", "php-cli", "install"),
    ({"ID": "opensuse-tumbleweed", "ID_LIKE": "suse opensuse"}, "zypper", "php8-cli", "install"),
    ({"ID": "arch"}, "pacman", "php", "-S"),
])
def test_package_plan_binds_distribution_to_its_native_manager(linux, release, manager, package, operation):
    linux(release, {manager})
    plan = php_linux.linux_php_installation()
    assert plan is not None
    assert plan.manager.name == manager
    assert plan.packages == (package,)
    assert operation in plan.arguments
    assert package in plan.description
    if manager == "pacman":
        assert not plan.refresh
        assert "-y" not in plan.arguments


def test_apt_reads_candidate_epoch_without_trying_to_install_old_php(linux, monkeypatch):
    linux({"ID": "debian", "VERSION_ID": "11"}, {"apt-get", "apt-cache"})

    def query(manager, arguments):
        assert manager.name == "apt-cache"
        assert arguments == ("policy", "php-cli")
        return "php-cli:\n  Installed: (none)\n  Candidate: 2:7.4+76\n"

    monkeypatch.setattr(php_linux, "_query", query)
    with pytest.raises(php_linux.LinuxPhpError, match="não oferecem PHP CLI 8.1"):
        php_linux.linux_php_installation()


def test_apt_rejects_old_candidate_after_refresh_without_installing(linux, monkeypatch):
    linux({"ID": "ubuntu", "VERSION_ID": "22.04"}, {"apt-get", "apt-cache"})
    candidates = iter([None, (7, 4)])
    monkeypatch.setattr(php_linux, "_apt_candidate", lambda: next(candidates))
    monkeypatch.setattr(php_linux.os, "geteuid", lambda: 0, raising=False)
    actions = []
    monkeypatch.setattr(php_linux, "_run_installation", lambda command, *_: actions.append(command))

    with pytest.raises(php_linux.LinuxPhpError, match="anterior a 8.1"):
        php_linux.install_linux_php(php_linux.linux_php_installation(), progress=lambda _: None)
    assert actions == [[str(Path("/usr/bin/apt-get")), "update"]]


def test_alpine_pairs_the_cli_with_sessions_from_the_same_version(linux, monkeypatch):
    linux({"ID": "alpine", "VERSION_ID": "3.24.0"}, {"apk"})
    monkeypatch.setattr(php_linux, "_query", lambda *_: (
        "php85-8.5.12-r0\nphp85-session-8.5.12-r0\nphp86\nphp83\nphp83-session\nphp80\nphp80-session\n"
    ))
    monkeypatch.setattr(php_linux, "linux_php_candidates", lambda: [])
    assert php_linux.linux_php_installation().packages == ("php85", "php85-session")
    monkeypatch.setattr(php_linux, "linux_php_candidates", lambda: [Path("/usr/bin/php83")])
    assert php_linux.linux_php_installation().packages == ("php83", "php83-session")


def test_unsupported_system_does_not_probe_available_package_managers(linux):
    linux({"ID": "unknown"}, {"apt-get", "dnf", "zypper"})
    assert php_linux.linux_php_installation() is None


@pytest.mark.parametrize(("interactive", "sudo_arguments"), [(True, ["--"]), (False, ["-n", "--"])])
def test_installation_lets_sudo_authenticate_only_in_the_terminal(linux, monkeypatch, interactive, sudo_arguments):
    linux({"ID": "fedora"}, {"dnf", "sudo"})
    plan = php_linux.linux_php_installation()
    monkeypatch.setattr(php_linux.sys.stdin, "isatty", lambda: interactive)
    monkeypatch.setattr(php_linux.os, "geteuid", lambda: 1000, raising=False)
    output = [Path("/usr/bin/php")]
    monkeypatch.setattr(php_linux, "linux_php_candidates", lambda: output)
    actions = []
    monkeypatch.setattr(php_linux, "_run_installation", lambda command, *_: actions.append(command))
    assert php_linux.install_linux_php(plan, progress=lambda _: None) == output
    assert actions == [[str(Path("/usr/bin/sudo")), *sudo_arguments, str(plan.manager), *plan.arguments, "php-cli"]]


def test_installation_reports_missing_sudo_without_running_manager(linux, monkeypatch):
    linux({"ID": "fedora"}, {"dnf"})
    plan = php_linux.linux_php_installation()
    monkeypatch.setattr(php_linux.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(php_linux, "_run_installation", lambda *_: pytest.fail("instalou sem privilégio"))
    with pytest.raises(php_linux.LinuxPhpError, match="sudo não está disponível"):
        php_linux.install_linux_php(plan)


def test_installation_reports_progress_without_package_manager_output(monkeypatch):
    observed = threading.Event()
    messages = []

    def progress(message):
        messages.append(message)
        if message.startswith("Aguardando"):
            observed.set()

    def run(_command, **options):
        assert options["stdin"] == options["stdout"] == options["stderr"] == subprocess.DEVNULL
        assert options["cwd"] == "/"
        assert observed.wait(2)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(php_linux, "PROGRESS_INTERVAL", 0.01)
    monkeypatch.setattr(php_linux.subprocess, "run", run)
    with pytest.raises(php_linux.LinuxPhpError, match="Verifique a autorização"):
        php_linux._run_installation(["apt-get", "install", "php-cli"], "a instalação do PHP CLI", progress)
    assert messages[0] == "Iniciando a instalação do PHP CLI pelo gerenciador de pacotes."
    assert messages[1] == "Aguardando a instalação do PHP CLI pelo gerenciador de pacotes."


def test_php_candidates_recognize_versioned_cli_without_executing_it(linux, monkeypatch, tmp_path):
    linux({"ID": "alpine"}, set())
    monkeypatch.setattr(php_linux, "PHP_BINARIES", (tmp_path,))
    for name in ("php", "php8.2", "php85", "php85-fpm", "php-config"):
        binary = tmp_path / name
        binary.write_bytes(b"fixture")
        binary.chmod(0o755)
    assert [entry.name for entry in php_linux.linux_php_candidates()] == ["php", "php8.2", "php85"]

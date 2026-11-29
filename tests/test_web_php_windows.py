from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "webui" / "php_windows.py"
SPEC = importlib.util.spec_from_file_location("php_windows_test_module", SCRIPT)
assert SPEC and SPEC.loader
PHP = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PHP
SPEC.loader.exec_module(PHP)


def make_bundle(extra: str | zipfile.ZipInfo | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("php.exe", b"php-fixture")
        archive.writestr("php8.dll", b"dll-fixture")
        archive.writestr("ext/php_fixture.dll", b"extension-fixture")
        if extra is not None:
            archive.writestr(extra, b"invalid-fixture")
    return buffer.getvalue()


def releases(payload: bytes) -> bytes:
    digest = hashlib.sha256(payload).hexdigest()
    return json.dumps({
        "8.4": {
            "version": "8.4.20",
            "nts-vs17-x64": {"zip": {"path": "php-8.4.20-nts-Win32-vs17-x64.zip", "sha256": digest}},
        },
        "8.6": {
            "version": "8.6.0",
            "nts-vs18-x64": {"zip": {"path": "php-8.6.0-nts-Win32-vs18-x64.zip", "sha256": digest}},
            "nts-vs18-x86": {"zip": {"path": "php-8.6.0-nts-Win32-vs18-x86.zip", "sha256": digest}},
        },
        "8.7": {
            "version": "8.7.0",
            "nts-vs18-x64": {"zip": {"path": "unsafe.zip", "sha256": digest}},
            "ts-vs18-x64": {"zip": {"path": "php-8.7.0-Win32-vs18-x64.zip", "sha256": digest}},
        },
    }).encode("utf-8")


@pytest.mark.parametrize(
    ("system", "machine", "build", "expected"),
    [
        ("Windows", "AMD64", 26100, "x64"),
        ("Windows", "x86", 19045, "x86"),
        ("Windows", "ARM64", 26100, "x64"),
        ("Windows", "ARM64", 19045, "x86"),
        ("Linux", "x86_64", 0, None),
    ],
)
def test_availability_maps_the_windows_package_without_network_or_changes(tmp_path, monkeypatch, system, machine, build, expected):
    monkeypatch.setattr(PHP.platform, "system", lambda: system)
    monkeypatch.setattr(PHP.platform, "machine", lambda: machine)
    monkeypatch.setattr(PHP.sys, "getwindowsversion", lambda: SimpleNamespace(build=build), raising=False)
    monkeypatch.setattr(PHP, "_open", lambda _url: pytest.fail("availability must avoid the network"))

    plan = PHP.windows_php_installation(tmp_path)
    assert PHP._architecture() == expected
    if expected is None:
        assert plan is None
    else:
        assert f"({expected})" in plan and "Microsoft Visual C++ Redistributable" in plan
    assert list(tmp_path.iterdir()) == []


def test_downloads_verified_zip_and_keeps_php_private_in_legacy_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(PHP, "_architecture", lambda: "x64")
    archive = make_bundle()
    calls = []
    messages = []
    expected = PHP.RELEASES_URL + "php-8.6.0-nts-Win32-vs18-x64.zip"
    archived = PHP.RELEASES_URL + "archives/" + expected.rsplit("/", 1)[1]

    def open_package(url):
        calls.append(url)
        if url.endswith("releases.json"):
            return io.BytesIO(releases(archive))
        if url == expected:
            raise HTTPError(url, 404, "fixture", None, None)
        assert url == archived
        return io.BytesIO(archive)

    def validate(path):
        assert path.read_bytes() == b"php-fixture"
        assert (path.parent / "php8.dll").is_file()
        assert (path.parent / "ext" / "php_fixture.dll").is_file()
        return True

    monkeypatch.setattr(PHP, "_open", open_package)
    subprocess.run(["git", "init", str(tmp_path)], capture_output=True, check=True)
    (tmp_path / ".gitignore").write_text("/*\n!/configs/\n!/configs/**\n", encoding="utf-8")
    base = tmp_path / "configs" / "web-runtime" / "php"
    base.mkdir(parents=True)
    local_ignore = base / ".gitignore"
    local_ignore.write_bytes(b"# local\r\n!/notes.txt")

    selected = PHP.install_windows_php(tmp_path, validate, report=messages.append)
    assert selected == base / "8.6.0-x64" / "php.exe"
    assert PHP.windows_php_candidates(tmp_path) == [selected]
    assert calls == [PHP.RELEASES_URL + "releases.json", expected, archived]
    assert local_ignore.read_bytes() == b"# local\r\n!/notes.txt\r\n/*\r\n"
    for path in (selected, local_ignore):
        ignored = subprocess.run(
            ["git", "check-ignore", path.relative_to(tmp_path).as_posix()],
            cwd=tmp_path, check=False, capture_output=True,
        )
        assert ignored.returncode == 0
    assert messages[-1] == "PHP CLI instalado e validado na instância."
    assert list((tmp_path / "tmp").iterdir()) == []

    assert PHP.install_windows_php(tmp_path, validate, report=messages.append) == selected
    assert len(calls) == 3
    assert "já está disponível" in messages[-1]


@pytest.mark.parametrize("failure", ["checksum_mismatch", "invalid_package", "invalid_executable"])
def test_failed_php_install_preserves_other_versions_and_cleans_staging(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(PHP, "_architecture", lambda: "x64")
    old = tmp_path / "configs" / "web-runtime" / "php" / "8.5.0-x64"
    old.mkdir(parents=True)
    older_executable = old / "php.exe"
    older_executable.write_bytes(b"preserved")
    archive = make_bundle("../../outside.exe" if failure == "invalid_package" else None)
    announced = b"differs from archive" if failure == "checksum_mismatch" else archive
    checked_paths = []

    def validate(executable):
        checked_paths.append(executable)
        return False

    monkeypatch.setattr(
        PHP, "_open",
        lambda url: io.BytesIO(releases(announced) if url.endswith("releases.json") else archive),
    )
    with pytest.raises(PHP.WindowsPhpError) as result:
        PHP.install_windows_php(tmp_path, validate, report=lambda _message: None)
    assert result.value.code == failure
    if failure == "invalid_executable":
        assert "Microsoft Visual C++ Redistributable" in str(result.value)
    assert len(checked_paths) == (2 if failure == "invalid_executable" else 1)
    assert older_executable.read_bytes() == b"preserved"
    assert PHP.windows_php_candidates(tmp_path) == [older_executable]
    assert list((tmp_path / "tmp").iterdir()) == []
    assert list(tmp_path.rglob("outside.exe")) == []


def test_refuses_symlink_entry_even_with_correct_archive_digest(tmp_path):
    entry = zipfile.ZipInfo("malicious-link")
    entry.create_system = 3
    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = tmp_path / "php.zip"
    archive.write_bytes(make_bundle(entry))
    with pytest.raises(PHP.WindowsPhpError) as result:
        PHP._extract(archive, tmp_path / "package")
    assert result.value.code == "invalid_package"
    assert not (tmp_path / "package" / "malicious-link").exists()


def test_publish_can_reuse_a_package_published_by_a_concurrent_install(tmp_path, monkeypatch):
    staging = tmp_path / "pending"
    target = tmp_path / "installed"
    staging.mkdir()
    selected = target / "php.exe"

    def publish_earlier(_staging, destination):
        assert destination == target
        destination.mkdir()
        selected.write_bytes(b"from another installer")
        raise PermissionError("Windows cannot replace the existing directory")

    monkeypatch.setattr(Path, "rename", publish_earlier)
    assert PHP._publish(staging, target, lambda executable: executable.read_bytes() == b"from another installer") == selected
    assert staging.is_dir()

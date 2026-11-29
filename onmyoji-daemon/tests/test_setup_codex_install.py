from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

from onmyoji_daemon import setup_codex_install as installer


WINDOWS = "x86_64-pc-windows-msvc"
LINUX = "aarch64-unknown-linux-musl"
VERSION = "0.172.0"


def bundle(target: str, version: str, extra: tarfile.TarInfo | None = None) -> bytes:
    suffix = ".exe" if "-windows-" in target else ""
    entrypoint = f"bin/codex{suffix}"
    executor = f"bin/codex-exec-server{suffix}"
    resource_names = (
        ["codex-resources/codex-command-runner.exe", "codex-resources/codex-windows-sandbox-setup.exe"]
        if suffix else ["codex-resources/bwrap"]
    )
    manifest = {
        "entrypoint": entrypoint, "execServer": executor, "layoutVersion": 1,
        "variant": "codex", "target": target, "version": version,
    }
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in {
            "codex-package.json": json.dumps(manifest).encode(),
            **{
                name: b"fixture"
                for name in [entrypoint, executor, f"bin/codex-code-mode-host{suffix}", f"codex-path/rg{suffix}", *resource_names]
            },
        }.items():
            member = tarfile.TarInfo("./" + name)
            member.size = len(data)
            member.mode = 0o755
            archive.addfile(member, io.BytesIO(data))
        if extra is not None:
            archive.addfile(extra, io.BytesIO(b""))
    return buffer.getvalue()


def metadata(target: str, version: str, payload: bytes, *, size: bool = False) -> bytes:
    asset = {
        "name": f"codex-package-{target}.tar.gz",
        "digest": f"sha256:{hashlib.sha256(payload).hexdigest()}",
        "browser_download_url": "https://untrusted.example/ignored.tar.gz",
    }
    if size:
        asset["size"] = len(payload)
    return json.dumps({"tag_name": "rust-v" + version, "assets": [asset]}).encode()


@pytest.mark.parametrize(("system", "machine", "target"), [("Windows", "AMD64", WINDOWS), ("Linux", "aarch64", LINUX)])
def test_installs_and_discovers_canonical_bundle(tmp_path, monkeypatch, system, machine, target):
    monkeypatch.setattr(installer.platform, "system", lambda: system)
    monkeypatch.setattr(installer.platform, "machine", lambda: machine)
    calls = []
    messages = []
    archive = bundle(target, VERSION)

    def open_release(url):
        calls.append(url)
        if url.endswith("/channels/latest"):
            return io.BytesIO(metadata(target, VERSION, archive))
        expected = f"{installer.OPENAI_RELEASES}/releases/{VERSION}/codex-package-{target}.tar.gz"
        assert url == expected
        return io.BytesIO(archive)

    def probe(command, **options):
        assert command[1:] == ["--version"]
        assert Path(command[0]).read_bytes() == b"fixture"
        assert Path(options["cwd"]).is_relative_to(tmp_path / "tmp")
        assert Path(options["env"]["CODEX_HOME"]).is_relative_to(tmp_path / "tmp")
        assert options["stdin"] == subprocess.DEVNULL
        return subprocess.CompletedProcess(command, 0, f"codex-cli {VERSION}\n", "")

    monkeypatch.setattr(installer, "_open", open_release)
    monkeypatch.setattr(installer.subprocess, "run", probe)
    assert installer.codex_install_supported()
    executable = installer.install_codex(tmp_path, messages.append, lambda: False)
    suffix = ".exe" if system == "Windows" else ""
    assert executable == tmp_path / "configs" / "codex-cli" / f"{VERSION}-{target}" / "bin" / f"codex{suffix}"
    assert installer.managed_codex_executables(tmp_path) == [executable]
    assert len(calls) == 2
    assert installer.install_codex(tmp_path, messages.append, lambda: False) == executable
    assert len(calls) == 3
    assert "já está disponível" in messages[-1]["message"]
    assert list((tmp_path / "tmp").iterdir()) == []


def test_retries_on_official_github_after_channel_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "_target", lambda: WINDOWS)
    archive = bundle(WINDOWS, VERSION)
    calls = []

    def open_release(url):
        calls.append(url)
        if url == f"{installer.OPENAI_RELEASES}/channels/latest":
            raise OSError("channel not reachable")
        if url == installer.GITHUB_LATEST:
            return io.BytesIO(metadata(WINDOWS, VERSION, archive, size=True))
        return io.BytesIO(archive)

    monkeypatch.setattr(installer, "_open", open_release)
    monkeypatch.setattr(installer, "_probe", lambda *_args: None)
    installer.install_codex(tmp_path, lambda _: None, lambda: False)
    assert calls == [
        f"{installer.OPENAI_RELEASES}/channels/latest",
        installer.GITHUB_LATEST,
        f"{installer.GITHUB_RELEASES}/download/rust-v{VERSION}/codex-package-{WINDOWS}.tar.gz",
    ]


@pytest.mark.parametrize("failure", ["checksum_mismatch", "invalid_package", "cancelled"])
def test_failed_update_preserves_previous_package(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(installer, "_target", lambda: WINDOWS)
    selected = "0.171.0"
    archive = bundle(WINDOWS, selected)
    published_payload = archive
    cancelled = False
    probes = []

    def open_release(url):
        if url.endswith("/channels/latest"):
            return io.BytesIO(metadata(WINDOWS, selected, published_payload))
        return io.BytesIO(archive)

    def report(event):
        nonlocal cancelled
        if failure == "cancelled" and selected == VERSION and event["message"].startswith("Extraindo"):
            cancelled = True

    monkeypatch.setattr(installer, "_open", open_release)
    monkeypatch.setattr(installer, "_probe", lambda executable, *_args: probes.append(executable))
    previous = installer.install_codex(tmp_path, report, lambda: cancelled)
    selected = VERSION
    if failure == "invalid_package":
        archive = bundle(WINDOWS, selected, tarfile.TarInfo("../../outside.txt"))
        published_payload = archive
    else:
        archive = bundle(WINDOWS, selected)
        published_payload = archive if failure == "cancelled" else b"modified download"

    with pytest.raises(installer.CodexInstallError) as raised:
        installer.install_codex(tmp_path, report, lambda: cancelled)

    assert raised.value.code == failure
    assert installer.managed_codex_executables(tmp_path) == [previous]
    assert previous.read_bytes() == b"fixture"
    assert len(probes) == 1
    assert list((tmp_path / "tmp").iterdir()) == []
    assert list(tmp_path.rglob("outside.txt")) == []


def test_rejects_redirect_to_address_outside_official_distribution():
    with pytest.raises(installer.CodexInstallError) as raised:
        installer._OfficialRedirects().redirect_request(None, None, 302, "", {}, "http://github.com/download")
    assert raised.value.code == "invalid_release_source"


def test_windows_retries_when_a_temporary_file_lock_blocks_publication(tmp_path, monkeypatch):
    package = tmp_path / "package"
    destination = tmp_path / "destination"
    package.mkdir()
    attempts = []
    rename_original = Path.rename

    def rename(path, target):
        attempts.append((path, target))
        if len(attempts) == 1:
            raise PermissionError("arquivo em uso")
        return rename_original(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr(installer.time, "sleep", lambda _delay: None)

    installer._publish_package(package, destination, VERSION, WINDOWS, tmp_path, lambda: False)

    assert attempts == [(package, destination), (package, destination)]
    assert destination.is_dir() and not package.exists()


def test_managed_package_and_its_local_ignore_are_untracked_in_legacy_instances(tmp_path, monkeypatch):
    monkeypatch.setattr(installer, "_target", lambda: WINDOWS)
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / ".gitignore").write_bytes(b"/*\n!/configs/\n!/configs/**\n")
    base = tmp_path / "configs" / "codex-cli"
    base.mkdir(parents=True)
    ignore = base / ".gitignore"
    existing = "# Regra local preservada\r\n!/manter".encode("utf-8")
    ignore.write_bytes(existing)
    archive = bundle(WINDOWS, VERSION)
    monkeypatch.setattr(
        installer, "_open",
        lambda url: io.BytesIO(metadata(WINDOWS, VERSION, archive) if url.endswith("/latest") else archive),
    )
    monkeypatch.setattr(installer, "_probe", lambda *_args: None)

    executable = installer.install_codex(tmp_path, lambda _: None, lambda: False)
    assert ignore.read_bytes() == existing + b"\r\n/*\r\n"
    installer._keep_managed_files_untracked(base)
    assert ignore.read_bytes() == existing + b"\r\n/*\r\n"
    for path in (ignore, executable):
        checked = subprocess.run(
            ["git", "check-ignore", str(path.relative_to(tmp_path))],
            cwd=tmp_path, check=False, capture_output=True,
        )
        assert checked.returncode == 0

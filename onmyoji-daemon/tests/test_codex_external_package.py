"""Atualiza a instalação manual validada sem alterar caminho ou livre escolha."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import tarfile

import pytest

from onmyoji_daemon import codex_external_package as external
from onmyoji_daemon import setup_codex_install as installer


WINDOWS = "x86_64-pc-windows-msvc"
LINUX = "x86_64-unknown-linux-musl"
TARGET = WINDOWS if os.name == "nt" else LINUX
SUFFIX = ".exe" if os.name == "nt" else ""
EXECUTABLE = "codex" + SUFFIX
PREVIOUS = "0.172.0"
NEW = "0.173.0"


def native(suffix, *, target=TARGET):
    header = bytearray(64)
    if target == WINDOWS:
        header[0:2] = b"MZ"
        header[60:64] = (64).to_bytes(4, "little")
        return bytes(header) + b"PE\0\0\x64\x86" + suffix
    header[0:7] = b"\x7fELF\x02\x01\x01"
    header[18:20] = (62).to_bytes(2, "little")
    return bytes(header) + suffix


def bundle(binary, version):
    entrypoint = f"bin/{EXECUTABLE}"
    exec_server = f"bin/codex-exec-server{SUFFIX}"
    manifests = {"version": version, "target": TARGET, "variant": "codex",
                 "entrypoint": entrypoint, "execServer": exec_server}
    files = {
        entrypoint: binary,
        "codex-package.json": json.dumps(manifests).encode("utf-8"),
        exec_server: b"executor",
        f"bin/codex-code-mode-host{SUFFIX}": b"mode",
        f"codex-path/rg{SUFFIX}": b"search",
    }
    if SUFFIX:
        files["codex-resources/codex-command-runner.exe"] = b"runner"
        files["codex-resources/codex-windows-sandbox-setup.exe"] = b"sandbox"
    else:
        files["codex-resources/bwrap"] = b"bubblewrap"
    return files


def write_files(base, files):
    for name, data in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o750)


def compressed(files):
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.mode = 0o755
            member.size = len(data)
            archive.addfile(member, BytesIO(data))
    return buffer.getvalue()


def releases(monkeypatch, binary, files, standalone):
    name = f"codex-{TARGET}{SUFFIX}.tar.gz" if standalone else f"codex-package-{TARGET}.tar.gz"
    archive = compressed(files)
    digest = hashlib.sha256(archive).hexdigest()
    metadata = json.dumps({
        "tag_name": f"rust-v{NEW}",
        "assets": [{"name": name, "size": len(archive), "digest": f"sha256:{digest}"}],
    }).encode("utf-8")

    def open_asset(url):
        if url.endswith("/channels/latest"):
            return BytesIO(metadata)
        assert url == f"{installer.OPENAI_RELEASES}/releases/{NEW}/{name}"
        return BytesIO(archive)

    def probe(path, version, work):
        assert path.read_bytes() == binary
        assert version == NEW
        assert work.parent.name == "tmp"

    monkeypatch.setattr(installer, "_open", open_asset)
    monkeypatch.setattr(external, "_probe", probe)


@pytest.mark.parametrize("standalone", [True, False])
def test_replaces_exact_manual_installation_and_leaves_no_staging(tmp_path, monkeypatch, standalone):
    root, location = tmp_path / "instance", tmp_path / "manual"
    old, new = native(b"old"), native(b"new")
    if standalone:
        write_files(location, {EXECUTABLE: old})
        active = location / EXECUTABLE
        releases(monkeypatch, new, {f"codex-{TARGET}{SUFFIX}": new}, standalone)
    else:
        write_files(location, bundle(old, PREVIOUS))
        active = location / "bin" / EXECUTABLE
        releases(monkeypatch, new, bundle(new, NEW), standalone)
    mode = active.stat().st_mode
    planned = external.external_codex_package(active, PREVIOUS)
    assert planned is not None and planned.standalone == standalone
    release = external.latest_external_codex_release(planned, lambda: False)
    with external.prepare_external_codex_package(root, planned, release, lambda _: None, lambda: False) as prepared:
        assert prepared.stage.parent == root / "tmp"
        assert active.read_bytes() == old
        with prepared.replace() as path:
            assert path == active and active.read_bytes() == new
    assert active.read_bytes() == new and active.stat().st_mode == mode
    assert list((root / "tmp").iterdir()) == []
    if not standalone:
        assert json.loads((location / "codex-package.json").read_text(encoding="utf-8"))["version"] == NEW


@pytest.mark.parametrize("standalone", [True, False])
def test_validation_failure_restores_previous_manual_installation(tmp_path, monkeypatch, standalone):
    root, location = tmp_path / "instance", tmp_path / "manual"
    old, new = native(b"old"), native(b"new")
    if standalone:
        write_files(location, {EXECUTABLE: old})
        active = location / EXECUTABLE
        releases(monkeypatch, new, {f"codex-{TARGET}{SUFFIX}": new}, standalone)
    else:
        write_files(location, bundle(old, PREVIOUS))
        active = location / "bin" / EXECUTABLE
        releases(monkeypatch, new, bundle(new, NEW), standalone)
    package = external.external_codex_package(active, PREVIOUS)
    release = external.latest_external_codex_release(package, lambda: False)
    with pytest.raises(RuntimeError, match="Catálogo indisponível"):
        with external.prepare_external_codex_package(root, package, release, lambda _: None, lambda: False) as prepared:
            with prepared.replace():
                assert active.read_bytes() == new
                raise RuntimeError("Catálogo indisponível")
    assert active.read_bytes() == old
    assert list((root / "tmp").iterdir()) == []
    if not standalone:
        assert json.loads((location / "codex-package.json").read_text(encoding="utf-8"))["version"] == PREVIOUS


@pytest.mark.parametrize("managed", [
    "node_modules/@openai/codex/bin", "Cellar/codex/0.172.0/bin",
    "AppData/Local/OpenAI/Codex/bin/hashed", ".codex/packages/standalone/releases/old/bin",
    "WinGet/Packages/OpenAI.Codex/bin", "WindowsApps/OpenAI.App/bin",
])
def test_external_direct_replacement_never_overwrites_managed_installations(tmp_path, managed):
    parent = tmp_path / managed
    write_files(parent, {EXECUTABLE: native(b"old")})
    assert external.external_codex_package(parent / EXECUTABLE, PREVIOUS) is None


def test_partially_extracted_package_does_not_fall_back_to_a_single_file(tmp_path):
    write_files(tmp_path, {f"bin/{EXECUTABLE}": native(b"old"), "codex-package.json": b"{}"})
    assert external.external_codex_package(tmp_path / "bin" / EXECUTABLE, PREVIOUS) is None


def test_linux_gnu_elf_maps_to_official_portable_linux_target(tmp_path):
    file = tmp_path / "codex"
    file.write_bytes(native(b"/lib64/ld-linux-x86-64.so.2", target=LINUX))
    assert external._native_target(file) == LINUX


def test_unknown_files_inside_bundle_prevent_replacing_the_directory(tmp_path, monkeypatch):
    root, location = tmp_path / "instance", tmp_path / "manual"
    original = native(b"old")
    new = native(b"new")
    write_files(location, {**bundle(original, PREVIOUS), "notes.txt": b"preserve"})
    active = location / "bin" / EXECUTABLE
    releases(monkeypatch, new, bundle(new, NEW), False)
    package = external.external_codex_package(active, PREVIOUS)
    release = external.latest_external_codex_release(package, lambda: False)
    with pytest.raises(installer.CodexInstallError) as failure:
        with external.prepare_external_codex_package(root, package, release, lambda _: None, lambda: False) as prepared:
            with prepared.replace():
                pytest.fail("a instalação deveria permanecer intacta")
    assert failure.value.code == "update_layout_unsupported"
    assert active.read_bytes() == original
    assert (location / "notes.txt").read_bytes() == b"preserve"


def test_startup_restores_only_the_missing_configured_bundle(tmp_path, monkeypatch):
    root, location = tmp_path / "instance", tmp_path / "manual"
    old, new = native(b"old"), native(b"new")
    write_files(location, bundle(old, PREVIOUS))
    active = location / "bin" / EXECUTABLE
    releases(monkeypatch, new, bundle(new, NEW), False)
    package = external.external_codex_package(active, PREVIOUS)
    release = external.latest_external_codex_release(package, lambda: False)
    with external.prepare_external_codex_package(root, package, release, lambda _: None, lambda: False) as prepared:
        backup = prepared.stage / "previous"
        external._record_bundle_rollback(prepared.receipt, package, backup)
        location.rename(backup)

        assert not external.recover_external_codex_package(root, str(tmp_path / "other" / "bin" / EXECUTABLE))
        assert not active.exists() and backup.is_dir()
        location.mkdir()
        assert not external.recover_external_codex_package(root, str(active))
        location.rmdir()
        assert external.recover_external_codex_package(root, str(active))
        assert active.read_bytes() == old and not prepared.receipt.exists()


def test_failed_directory_swap_restores_original_and_removes_receipt(tmp_path, monkeypatch):
    root, location = tmp_path / "instance", tmp_path / "manual"
    old, new = native(b"old"), native(b"new")
    write_files(location, bundle(old, PREVIOUS))
    active = location / "bin" / EXECUTABLE
    releases(monkeypatch, new, bundle(new, NEW), False)
    package = external.external_codex_package(active, PREVIOUS)
    release = external.latest_external_codex_release(package, lambda: False)
    with external.prepare_external_codex_package(root, package, release, lambda _: None, lambda: False) as prepared:
        replace = Path.replace

        def fail_new_package(source, destination):
            if source == prepared.replacement:
                assert not location.exists() and prepared.receipt.exists()
                raise PermissionError("pasta ocupada durante a troca")
            return replace(source, destination)

        monkeypatch.setattr(Path, "replace", fail_new_package)
        with pytest.raises(installer.CodexInstallError) as failure:
            with prepared.replace():
                pytest.fail("a substituição deveria falhar")
        assert failure.value.code == "update_permission_denied"
        assert active.read_bytes() == old and not prepared.receipt.exists()

"""Instalação simulada, sem baixar SDKs nem executar programas do computador."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

import pytest

from onmyoji_daemon import android_toolchain as tools


def _zip(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as package:
        for name, content in files.items():
            item = zipfile.ZipInfo(name)
            item.external_attr = 0o100755 << 16
            package.writestr(item, content)
    return stream.getvalue()


def _tar(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as package:
        for name, content in files.items():
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(content), 0o755
            package.addfile(item, io.BytesIO(content))
    return stream.getvalue()


def _files(base, files):
    for name, data in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755)


def _jdk():
    return {"release": b'JAVA_VERSION="21.0.3"\n', **{
        "bin/" + tools._binary(exe): b"JDK" for exe in ("java", "javac", "keytool")
    }}


def _sdk():
    files = {"platforms/android-36/android.jar": b"platform"}
    for version in ("35.0.0", "36.0.0"):
        for name in (tools._binary("aapt"), tools._binary("aapt2"), tools._binary("zipalign"),
                     "lib/apksigner.jar", "lib/d8.jar"):
            files[f"build-tools/{version}/{name}"] = b"tools"
    return files


def _gradle():
    return {"bin/" + tools._gradle_name(): b"gradle", "lib/gradle-launcher-8.14.3.jar": b"jar"}


_VOICE = b"modelo de teste"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_supported", lambda: True)
    monkeypatch.setattr(tools, "_MODEL_SHA256", hashlib.sha256(_VOICE).hexdigest())
    monkeypatch.setattr(tools, "_candidates", lambda home: (
        [home / "jdk-21"], [home / "sdk"], [home / tools._GRADLE / "bin" / tools._gradle_name()],
    ))
    monkeypatch.setattr(tools, "_open", lambda url: pytest.fail("Acesso à rede inesperado"))
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **kw: pytest.fail("Execução de programa inesperada"))
    return tmp_path / "instância Android"


@pytest.mark.parametrize("windows", [False, True], ids=["linux", "windows"])
def test_installs_with_consent_then_reuses_after_tmp_cleanup(root, monkeypatch, windows):
    monkeypatch.setattr(tools, "_WINDOWS", windows)
    jdk = (_zip if windows else _tar)({"jdk-21/" + key: value for key, value in _jdk().items()})
    gradle = _zip({"gradle-8.14.3/" + key: value for key, value in _gradle().items()})
    sdk = _zip({"cmdline-tools/lib/sdkmanager-classpath.jar": b"manager"})
    host = "win" if windows else "linux"
    monkeypatch.setattr(tools, "_GRADLE_SHA256", hashlib.sha256(gradle).hexdigest())
    monkeypatch.setitem(tools._COMMAND_TOOLS, host, (len(sdk), hashlib.sha1(sdk, usedforsecurity=False).hexdigest()))
    downloads = []

    def download(url):
        downloads.append(url)
        if url.startswith("https://corretto.aws/downloads/"):
            assert url.endswith("windows-jdk.zip" if windows else "linux-jdk.tar.gz")
            return io.BytesIO(hashlib.sha256(jdk).hexdigest().encode() if "/latest_sha256/" in url else jdk)
        if url == "https://downloads.gradle.org/distributions/gradle-8.14.3-bin.zip":
            return io.BytesIO(gradle)
        if url == f"https://dl.google.com/android/repository/commandlinetools-{host}-14742923_latest.zip":
            return io.BytesIO(sdk)
        assert url == "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
        return io.BytesIO(_VOICE)

    def sdk_manager(command, **kwargs):
        assert not kwargs.get("shell") and kwargs["timeout"] > 0
        assert kwargs["input"].startswith(b"y\n")
        assert "--licenses" not in command
        assert command[-4:] == ["--install", "platforms;android-36", "build-tools;35.0.0", "build-tools;36.0.0"]
        assert Path(command[0]).is_file()
        assert Path(command[command.index("-cp") + 1]).is_file()
        assert kwargs["cwd"].is_relative_to(root / "tmp")
        assert "JAVA_TOOL_OPTIONS" not in kwargs["env"]
        sdk_home = Path(kwargs["env"]["ANDROID_HOME"])
        assert sdk_home.is_relative_to(kwargs["cwd"])
        _files(sdk_home, _sdk())
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "opcao-privada")
    monkeypatch.setattr(tools, "_open", download)
    monkeypatch.setattr(tools.subprocess, "run", sdk_manager)
    before = dict(os.environ)
    assert not tools.diagnose(root)["ready"]
    with pytest.raises(ValueError, match="licenças"):
        tools.prepare(root, print, False)
    assert not downloads and not root.exists()
    progress = []
    tools.prepare(root, progress.append, True)
    report = tools.diagnose(root)
    assert report["ready"] and all(c["ready"] for c in report["components"])
    assert "instância" not in json.dumps([report, progress], ensure_ascii=False)
    assert "opcao-privada" not in str(report)
    assert len(downloads) == 5
    assert not (root / "configs").exists()
    assert not list((root / "tmp/android").glob("install-*"))
    shutil.rmtree(root / "tmp")
    assert tools.diagnose(root)["ready"]
    tools.prepare(root, progress.append, False)
    assert len(downloads) == 5
    assert (root / "tmp/android" / tools._MODEL).read_bytes() == _VOICE
    env = tools.environment(root)
    for key in ("JAVA_HOME", "ANDROID_HOME", "GRADLE", "GRADLE_USER_HOME"):
        assert Path(env[key]).is_relative_to(root / "state/android")
    assert env["ANDROID_HOME"] == env["ANDROID_SDK_ROOT"]
    assert env["TMPDIR"] == str(root / "tmp/android")
    assert dict(os.environ) == before


def test_reuses_configured_sdk_jdk_and_cached_gradle_without_mutations(tmp_path, monkeypatch):
    root = tmp_path / "root"
    jdk, sdk, cache = (tmp_path / name for name in ("jdk", "sdk", "cache"))
    gradle = cache / "wrapper/dists/gradle-8.14.3-bin/abc/gradle-8.14.3"
    _files(jdk, _jdk())
    _files(sdk, _sdk())
    _files(gradle, _gradle())
    _files(root / "tmp/android", {tools._MODEL: _VOICE})
    monkeypatch.setattr(tools, "_MODEL_SHA256", hashlib.sha256(_VOICE).hexdigest())
    monkeypatch.setattr(tools, "_supported", lambda: True)
    monkeypatch.setattr(tools, "_open", lambda url: pytest.fail("Rede indisponível"))
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    monkeypatch.setenv("ONMYOJI_JAVA_HOME", str(jdk))
    monkeypatch.setenv("ANDROID_HOME", str(sdk))
    monkeypatch.setenv("GRADLE_USER_HOME", str(cache))
    monkeypatch.delenv("GRADLE", raising=False)
    tools.prepare(root, print, False)
    env = tools.environment(root)
    assert env["GRADLE"] == str(gradle / "bin" / tools._gradle_name())
    assert env["ANDROID_HOME"] == str(sdk)
    assert env["JAVA_HOME"] == str(jdk)
    assert not (root / "state/android/toolchain").exists()
    assert not (root / "configs").exists()


def test_refuses_mismatched_versions_and_missing_sdk_parts(root):
    home = root / "state/android/toolchain"
    _files(home / "jdk-21", _jdk() | {"release": b'JAVA_VERSION="17.0.13"\n'})
    _files(home / "sdk", {name: data for name, data in _sdk().items() if "35.0.0" not in name})
    _files(home / tools._GRADLE, {"bin/" + tools._gradle_name(): b"other"})
    _files(root / "tmp/android", {tools._MODEL: b"corrompido"})
    report = tools.diagnose(root)
    assert not report["ready"]
    missing = {item["name"] for item in report["components"] if not item["ready"]}
    assert missing == {"JDK 21", "Build Tools 35.0.0", "Gradle 8.14.3", "Vosk português 0.3"}
    with pytest.raises(ValueError, match="Prepare"):
        tools.environment(root)


def test_integrity_failure_never_publishes_a_partial_jdk(root, monkeypatch):
    monkeypatch.setattr(tools, "_open", lambda url: io.BytesIO(b"0" * 64))
    with pytest.raises(ValueError, match="integridade"):
        tools.prepare(root, print, True)
    assert not (root / "state").exists()
    assert not list((root / "tmp/android").iterdir())


def test_existing_incompatible_installation_is_preserved(root, monkeypatch):
    home = root / "state/android/toolchain/jdk-21"
    _files(home, {"local": b"Manter"})

    def stage_jdk(stage):
        _files(stage / "jdk", _jdk())
        return stage / "jdk"

    monkeypatch.setattr(tools, "_jdk", stage_jdk)
    with pytest.raises(ValueError, match="preservado"):
        tools.prepare(root, print, True)
    assert (home / "local").read_bytes() == b"Manter"
    assert not (home / "bin").exists()
    assert not (root / "configs").exists()


@pytest.mark.parametrize("name", ["../outside", "dir/../../outside", "C:/outside", "..\\outside"])
def test_rejects_unsafe_zip_members(tmp_path, name):
    archive = tmp_path / "archive.zip"
    archive.write_bytes(_zip({name: b"invalid"}))
    with pytest.raises(ValueError, match="Caminho"):
        tools._unpack(archive, tmp_path / "stage")
    assert not (tmp_path / "outside").exists()

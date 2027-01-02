"""Compilação isolada. Somente a etapa de assinatura recebe a chave privada."""
from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
import zipfile

from onmyoji_daemon import android_toolchain
import distribute
from instance_brand import generate, ICON, sources

MODEL = "vosk-model-small-pt-0.3.zip"


def snapshot(root: Path, workspace: Path, skin: dict, setup: str, target: Path):
    app = root / "android-app"
    for source in (*sources(app), app / "version.txt", root / ICON):
        destination = workspace / source.relative_to(root)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    version = workspace / distribute.VERSION
    version.parent.mkdir(parents=True)
    version.write_text(f'SETUP_VERSION = "{setup}"\n', encoding="utf-8")
    generate(root, skin, workspace / "android-app/src/brand/res")
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(workspace.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(workspace).as_posix())


def recover(workspace: Path, source: Path, expected: str):
    if distribute.digest(source) != expected:
        raise ValueError("A cópia da versão anterior falhou na verificação de integridade.")
    with zipfile.ZipFile(source) as archive:
        for entry in archive.infolist():
            path = workspace / entry.filename
            if (not path.resolve().is_relative_to(workspace) or ":" in entry.filename or
                    not (entry.filename.startswith("android-app/") or entry.filename in (ICON, distribute.VERSION))):
                raise ValueError("Cópia de fontes inválida.")
            archive.extract(entry, workspace)


def next_version(version: str, bump: str) -> str:
    major, minor, patch = distribute.semver(version)
    if bump not in {"major", "minor", "patch"}:
        raise ValueError("Escolha revisão, menor ou maior.")
    if version == "0.0.0":
        return "1.0.0"
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def compile_app(root: Path, workspace: Path, release: Path, metadata: dict, identity: dict,
                store: bool, progress, env: dict | None = None) -> dict:
    env = env or android_toolchain.environment(root)
    jdk = Path(env["JAVA_HOME"]) / "bin"
    sdk = Path(env["ANDROID_HOME"]) / "build-tools/36.0.0"
    model = workspace / "tmp/android" / MODEL
    model.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "tmp/android" / MODEL, model)
    version, code = metadata["version"], metadata["versionCode"]
    package = identity["applicationId"]
    args = [sys.executable, "-B", str(workspace / "android-app/build.py"),
            "-PinstanceId=" + package, "-PinstanceOrigin=" + metadata["origin"],
            "-PinstanceCode=" + str(code), "-PonmyojiAppVersion=" + version, "assembleInstance"]
    if store:
        args.append("bundleStore")
    progress("Compilando o aplicativo e o pacote da loja." if store else "Compilando o aplicativo.")
    result = subprocess.run(args, cwd=workspace, env=env, capture_output=True, timeout=2700)
    if result.returncode:
        # O log bruto pode conter endereços, dados locais e variáveis do ambiente.
        task = re.search(rb"Execution failed for task '(:[A-Za-z0-9:_-]{1,100})'", result.stdout + result.stderr)
        stage = " em " + task[1].decode() if task else ""
        raise ValueError(f"Falha do Gradle{stage}. Verifique as dependências, a rede e o espaço em disco.")
    outputs = model.parent / "build/outputs"
    unsigned, = (outputs / "apk/instance").glob("*-unsigned.apk")
    slug = unicodedata.normalize("NFKD", metadata["name"]).encode("ascii", "ignore").decode()
    slug = re.sub("[^A-Za-z0-9_-]+", "-", slug).strip("-_")[:64] or "Shikigami"
    target = release / f"{slug}-{version}.apk"
    progress("Assinando o APK e conferindo a identidade, a voz e o Android Auto.")
    key = workspace.parent / "signing.p12"
    secret = {**env, "APK_STORE_PASS": identity["password"]}
    try:
        with os.fdopen(os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(base64.b64decode(identity["pkcs12"], validate=True))
        subprocess.run([str(jdk / "java"), "-jar", str(sdk / "lib/apksigner.jar"), "sign",
                        "--ks", str(key), "--ks-key-alias", "shikigami", "--ks-pass", "env:APK_STORE_PASS",
                        "--v4-signing-enabled", "false", "--out", str(target), str(unsigned)],
                       env=secret, check=True, capture_output=True, timeout=180)
        if store:
            bundle, = (outputs / "bundle/store").glob("*.aab")
            signed = target.with_suffix(".aab")
            subprocess.run([str(jdk / "jarsigner"), "-keystore", str(key), "-storepass:env", "APK_STORE_PASS",
                            "-signedjar", str(signed), str(bundle), "shikigami"],
                           env=secret, check=True, capture_output=True, timeout=180)
            subprocess.run([str(jdk / "jarsigner"), "-verify", str(signed)], env=env,
                           check=True, capture_output=True, timeout=180)
            with zipfile.ZipFile(signed) as archive:
                manifest = archive.read("base/manifest/AndroidManifest.xml")
                if b"REQUEST_INSTALL_PACKAGES" in manifest or (package + ".play").encode() not in manifest:
                    raise ValueError("Variante da loja inválida.")
            metadata["bundle"] = {"file": signed.name, "bytes": signed.stat().st_size,
                                  "sha256": distribute.digest(signed), "applicationId": package + ".play"}
    finally:
        key.unlink(missing_ok=True)
    verified = distribute.inspect(target, version, metadata["setupVersion"], code, jdk, sdk, package)
    if verified["certificateSha256"] != identity["certificateSha256"]:
        raise ValueError("Assinatura divergente da identidade do Shikigami.")
    return {**metadata, **verified, "applicationId": package}

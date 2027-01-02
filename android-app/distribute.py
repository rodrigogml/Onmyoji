"""Publicação do APK com o Onmyōji. Executar apenas no repositório do publicador."""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import zipfile

APP = Path(__file__).resolve().parent
ROOT = APP.parent
VERSION = "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
TEMP = ROOT / "tmp/android"
DIST = APP / "distribution"
APP_VERSION = APP / "version.txt"
MANIFEST = DIST / "manifest.json"
KEYS = ROOT / "configs/android-publisher"
PASSWORD = KEYS / "password"
KEY = KEYS / "signing.p12"
INPUTS = ("android-app", "webui/public/assets/pwa-icon-512.png", VERSION, ":(exclude)android-app/distribution")
CATALOG = MANIFEST.relative_to(ROOT).as_posix()
PACKAGES = "android-app/distribution/*.apk"
WINDOWS = os.name == "nt"


def semver(value: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", value):
        raise ValueError("Use MAJOR.MINOR.PATCH em android-app/version.txt.")
    major, minor, patch = map(int, value.split("."))
    return major, minor, patch


def next_version(current: str, prior: dict | None) -> str:
    selected = semver(current)
    if not prior:
        return current
    # A primeira distribuição assinada usou a data da base, após o app de teste 1.0.0.
    old = prior["version"] if "setupVersion" in prior else "1.0.0"
    major, minor, patch = semver(old)
    if current == old:
        return f"{major}.{minor}.{patch + 1}"
    if selected not in ((major, minor, patch + 1), (major, minor + 1, 0), (major + 1, 0, 0)):
        raise ValueError(f"Escolha a próxima revisão, menor ou maior a partir de {old}.")
    return current


def apk_for(version: str) -> Path:
    semver(version)
    return DIST / f"Onmyoji-{version}.apk"


def product(source: str) -> tuple[str, int]:
    match = re.search(r'^SETUP_VERSION\s*=\s*"(\d{4}\.\d{2}\.\d{2}\.\d+)"\s*$', source, re.M)
    if not match:
        raise ValueError("SETUP_VERSION ausente ou inválida.")
    version = match[1]
    day, revision = version.rsplit(".", 1)
    days = (date.fromisoformat(day.replace(".", "-")) - date(2020, 1, 1)).days
    code = days * 10000 + int(revision) + 1
    if revision != str(int(revision)) or int(revision) >= 10000 or not 1 <= code <= 2100000000:
        raise ValueError("Versão fora da faixa de versionCode.")
    return version, code


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8").strip()


def toolchain() -> tuple[Path, Path]:
    # O hook também funciona em terminais Windows sem variáveis do Android Studio.
    if WINDOWS:
        java = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Java/jdk-21"
        if java.is_dir() and not os.environ.get("ONMYOJI_JAVA_HOME"):
            os.environ["JAVA_HOME"] = str(java)
        if "LOCALAPPDATA" in os.environ:
            os.environ.setdefault("ANDROID_HOME", str(Path(os.environ["LOCALAPPDATA"]) / "Android/Sdk"))
    if os.environ.get("ONMYOJI_JAVA_HOME"):
        os.environ["JAVA_HOME"] = os.environ["ONMYOJI_JAVA_HOME"]
    if not os.environ.get("GRADLE"):
        gradle = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle"))
        name = "gradle.bat" if WINDOWS else "gradle"
        cached = sorted(gradle.glob(f"wrapper/dists/gradle-8.14.3-*/*/gradle-8.14.3/bin/{name}"))
        if cached:
            os.environ["GRADLE"] = str(cached[0])
    if not os.environ.get("JAVA_HOME") or not os.environ.get("ANDROID_HOME"):
        raise ValueError("Configure JAVA_HOME e ANDROID_HOME no publicador.")
    jdk = Path(os.environ["JAVA_HOME"]) / "bin"
    sdk = Path(os.environ["ANDROID_HOME"]) / "build-tools/36.0.0"
    if not (sdk / "lib/apksigner.jar").is_file() or not jdk.is_dir():
        raise ValueError("Confira o JDK e o Android SDK Build Tools 36.0.0.")
    return jdk, sdk


def signing_env() -> dict[str, str]:
    return {**os.environ, "APK_STORE_PASS": PASSWORD.read_text(encoding="ascii").strip()}


def initialize(jdk: Path) -> None:
    # Operação explícita, sem rotação automática se uma máquina perder a chave.
    if any(DIST.glob("*.apk")) or MANIFEST.exists() or git("ls-files", "--", PACKAGES, CATALOG) or KEYS.exists():
        raise ValueError("Publicador já inicializado. Restaure o material de assinatura original.")
    if git("check-ignore", "--", "configs/android-publisher/signing.p12") != "configs/android-publisher/signing.p12":
        raise ValueError("Área de credenciais sem proteção contra inclusão no Git.")
    KEYS.mkdir(mode=0o700, parents=True)
    with os.fdopen(os.open(PASSWORD, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as output:
        output.write(secrets.token_urlsafe(48))
    subprocess.run([str(jdk / "keytool"), "-genkeypair", "-keystore", str(KEY), "-storetype", "PKCS12",
                    "-storepass:env", "APK_STORE_PASS", "-keypass:env", "APK_STORE_PASS",
                    "-keyalg", "RSA", "-keysize", "3072", "-validity", "15000", "-alias", "onmyoji",
                    "-dname", "CN=Onmyoji Android"], env=signing_env(), check=True)
    print("Identidade de assinatura criada. Faça backup privado do diretório do publicador.")


def inspect(apk: Path, version: str, setup: str, code: int, jdk: Path, sdk: Path,
            package_id: str = "org.onmyoji.mobile") -> dict:
    signer = [str(jdk / "java"), "-jar", str(sdk / "lib/apksigner.jar")]
    proof = subprocess.check_output([*signer, "verify", "--print-certs", str(apk)], encoding="utf-8")
    fingerprint = re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", proof)
    if len(fingerprint) != 1:
        raise ValueError("O APK deve ter exatamente uma identidade de assinatura.")
    aapt = str(sdk / "aapt")
    package = subprocess.check_output([aapt, "dump", "badging", str(apk)], encoding="utf-8")
    manifest = subprocess.check_output([aapt, "dump", "xmltree", str(apk), "AndroidManifest.xml"], encoding="utf-8")
    expected = f"package: name='{package_id}' versionCode='{code}' versionName='{version}'"
    if not package.startswith(expected) or "application-debuggable" in package or "sdkVersion:'29'" not in package:
        raise ValueError("Identidade, versão ou variante inesperada no APK.")
    if not all(field in manifest for field in ("RadioCarService", "VoiceService", "androidx.car.app.category.CALLING")):
        raise ValueError("A integração de voz e Android Auto é obrigatória no instalador.")
    with zipfile.ZipFile(apk) as archive:
        if "assets/model-pt/final.mdl" not in archive.namelist() or "networkSecurityConfig" in manifest:
            raise ValueError("Modelo de voz ausente ou configuração de testes no APK.")
    return {"version": version, "setupVersion": setup, "file": apk.name,
            "versionCode": code, "bytes": apk.stat().st_size, "sha256": digest(apk),
            "certificateSha256": fingerprint[0]}


def previous() -> dict | None:
    if git("ls-tree", "--name-only", "HEAD", "--", CATALOG):
        return json.loads(git("show", "HEAD:" + CATALOG))
    return None


def publish(version: str, setup: str, code: int, jdk: Path, sdk: Path, prior: dict | None) -> list[str]:
    if not KEY.is_file() or not PASSWORD.is_file():
        raise ValueError("Restaure a assinatura do publicador antes de gerar uma versão.")
    if prior and code <= prior["versionCode"]:
        raise ValueError("Incremente SETUP_VERSION antes de publicar outro APK.")
    apk = apk_for(version)
    old = None
    if prior:
        old = apk_for(prior["version"]) if "setupVersion" in prior else DIST / "Onmyoji.apk"
        if old.exists() and (old.is_symlink() or digest(old) != prior["sha256"]):
            raise ValueError("O APK anterior foi modificado localmente.")
    if any(path not in (apk, old) or path.is_symlink() for path in DIST.glob("*.apk")):
        raise ValueError("Há outro APK no diretório de distribuição. Confira os arquivos locais.")
    subprocess.run([sys.executable, "-B", str(APP / "build.py"),
                    f"-PonmyojiAppVersion={version}", "assemblePilot"], check=True, cwd=ROOT)
    unsigned, = (TEMP / "build/outputs/apk/pilot").glob("*-unsigned.apk")
    with tempfile.TemporaryDirectory(dir=TEMP) as folder:
        signed = Path(folder) / apk.name
        subprocess.run([str(jdk / "java"), "-jar", str(sdk / "lib/apksigner.jar"), "sign",
                        "--ks", str(KEY), "--ks-key-alias", "onmyoji", "--ks-pass", "env:APK_STORE_PASS",
                        "--v4-signing-enabled", "false", "--out", str(signed), str(unsigned)],
                       env=signing_env(), check=True)
        record = inspect(signed, version, setup, code, jdk, sdk)
        if prior and record["certificateSha256"] != prior["certificateSha256"]:
            raise ValueError("Assinatura diferente da versão publicada. Restaure a chave original.")
        description = Path(folder) / MANIFEST.name
        description.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
        DIST.mkdir(exist_ok=True)
        signed.replace(apk)
        description.replace(MANIFEST)
        if APP_VERSION.read_text(encoding="utf-8").strip() != version:
            version_file = Path(folder) / APP_VERSION.name
            version_file.write_text(version + "\n", encoding="utf-8", newline="\n")
            version_file.replace(APP_VERSION)
        if old and old.exists():
            old.replace(Path(folder) / old.name)
    print(f"APK {version} assinado e verificado, com Android Auto.")
    outputs = [CATALOG, apk.relative_to(ROOT).as_posix(), APP_VERSION.relative_to(ROOT).as_posix()]
    if old and git("ls-files", "--", old.relative_to(ROOT).as_posix()):
        outputs.append(old.relative_to(ROOT).as_posix())
    return outputs


def install_hook() -> None:
    hook = ROOT / ".git/hooks/pre-commit"
    if subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=ROOT, stdout=subprocess.DEVNULL).returncode != 1:
        raise ValueError("Há um caminho personalizado de hooks. Integre --staged ao fluxo existente.")
    body = '#!/bin/sh\n# onmyoji-android-publisher\nexec python -B android-app/distribute.py --staged\n'
    if hook.exists():
        if hook.read_text(encoding="utf-8") != body:
            raise ValueError("Hook existente preservado. Integre --staged ao fluxo existente.")
        return
    hook.parent.mkdir(exist_ok=True)
    with hook.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(body)
    if not WINDOWS:
        hook.chmod(0o755)
    print("Compilação por versão habilitada nesta cópia do publicador.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    for name in ("init-key", "install-hook", "publish", "check", "staged"):
        action.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    if args.install_hook:
        return install_hook()
    TEMP.mkdir(exist_ok=True, parents=True)
    os.environ.update(TEMP=str(TEMP), TMP=str(TEMP), TMPDIR=str(TEMP))
    if args.staged:
        changed = git("diff", "--cached", "--name-only", "--", *INPUTS[:-1])
        if not changed:
            return
        if git("diff", "--name-only", "--", *INPUTS) or git("ls-files", "--others", "--exclude-standard", "--", *INPUTS):
            raise ValueError("Há fontes Android fora do índice. Separe-as antes da publicação.")
        if git("diff", "--name-only", "--", PACKAGES, CATALOG):
            raise ValueError("Há alterações locais no instalador fora do índice. Confira antes de publicar.")
    jdk, sdk = toolchain()
    if args.init_key:
        return initialize(jdk)
    source = git("show", ":" + VERSION) if args.staged else (ROOT / VERSION).read_text(encoding="utf-8")
    setup, code = product(source)
    version = APP_VERSION.read_text(encoding="utf-8").strip()
    if args.check:
        apk = apk_for(version)
        if (list(DIST.glob("*.apk")) != [apk] or apk.is_symlink()
                or inspect(apk, version, setup, code, jdk, sdk) != json.loads(MANIFEST.read_text(encoding="utf-8"))):
            raise ValueError("O catálogo não corresponde ao APK.")
        print(f"APK {version} verificado.")
        return
    prior = previous()
    outputs = publish(next_version(version, prior), setup, code, jdk, sdk, prior)
    if args.staged:
        git("add", "-A", "--", *outputs)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Distribuição Android interrompida. {error}")

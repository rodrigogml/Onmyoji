"""Ambiente local de publicação Android. O diagnóstico não instala nem executa ferramentas."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import Callable
from urllib.parse import urlsplit
import urllib.request
import zipfile

from .state_layout import state_path


_WINDOWS = os.name == "nt"
_GRADLE = "gradle-8.14.3"
_GRADLE_SHA256 = "bd71102213493060956ec229d946beee57158dbd89d0e62b91bca0fa2c5f3531"
# Versão e SHA-256 compartilhados com android-app/build.py.
_MODEL = "vosk-model-small-pt-0.3.zip"
_MODEL_SHA256 = "6e1ce909032e1afa7a88e68a3d628ecafff302bdf195befab308826c395e93b7"
# Tamanho e checksum oficiais de cmdline-tools;20.0 no repository2-4.xml do Google.
_COMMAND_TOOLS = {
    "win": (150532528, "16b3f45ddb3d85ea6bbe6a1c0b47146daf0db450"),
    "linux": (172789259, "48833c34b761c10cb20bcd16582129395d121b27"),
}
_SDK_PACKAGES = ("platforms;android-36", "build-tools;35.0.0", "build-tools;36.0.0")


def _safe(path: Path) -> Path:
    if path.resolve() != path:
        raise ValueError("O armazenamento do ambiente Android contém um redirecionamento.")
    return path


def _home(root: Path) -> Path:
    return _safe(state_path(root, "android", "toolchain"))


def _temporary(root: Path) -> Path:
    return _safe(root.resolve() / "tmp" / "android")


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _binary(name: str) -> str:
    return name + ".exe" if _WINDOWS else name


def _gradle_name() -> str:
    return "gradle.bat" if _WINDOWS else "gradle"


def _is_jdk(home: Path) -> bool:
    if not all(_executable(home / "bin" / _binary(name)) for name in ("java", "keytool", "javac")):
        return False
    try:
        with (home / "release").open(encoding="utf-8") as source:
            return bool(re.search(r'^JAVA_VERSION="21[."]', source.read(65536), re.MULTILINE))
    except (OSError, UnicodeError):
        return False


def _is_gradle(executable: Path) -> bool:
    return (_executable(executable)
            and (executable.resolve().parent.parent / "lib/gradle-launcher-8.14.3.jar").is_file())


def _sdk_parts(sdk: Path) -> tuple[bool, bool, bool]:
    def tools(version: str) -> bool:
        home = sdk / "build-tools" / version
        return (all(_executable(home / _binary(name)) for name in ("aapt", "aapt2", "zipalign"))
                and (home / "lib/apksigner.jar").is_file() and (home / "lib/d8.jar").is_file())

    return (sdk / "platforms/android-36/android.jar").is_file(), tools("35.0.0"), tools("36.0.0")


def _configured(*keys: str):
    for key in keys:
        value = os.environ.get(key)
        if value and Path(value).is_absolute():
            yield Path(value)


def _candidates(home: Path) -> tuple[list[Path], list[Path], list[Path]]:
    jdk = [*_configured("ONMYOJI_JAVA_HOME"), home / "jdk-21", *_configured("JAVA_HOME")]
    sdk = [home / "sdk", *_configured("ANDROID_HOME", "ANDROID_SDK_ROOT")]
    gradle = [*_configured("GRADLE"), home / _GRADLE / "bin" / _gradle_name()]
    if _WINDOWS:
        jdk.extend(path / "Java/jdk-21" for path in _configured("ProgramFiles"))
        sdk.extend(path / "Android/Sdk" for path in _configured("LOCALAPPDATA"))
    else:
        jdk.extend(sorted(Path("/usr/lib/jvm").glob("*21*")))
        sdk.extend((Path.home() / "Android/Sdk", Path("/opt/android-sdk"), Path("/usr/lib/android-sdk")))
    if javac := shutil.which("javac"):
        jdk.append(Path(javac).resolve().parent.parent)
    if launcher := shutil.which(_gradle_name()):
        gradle.append(Path(launcher).resolve())
    for cache in (*_configured("GRADLE_USER_HOME"), Path.home() / ".gradle"):
        gradle.extend(sorted(cache.glob(f"wrapper/dists/{_GRADLE}-*/*/{_GRADLE}/bin/{_gradle_name()}")))
    return jdk, sdk, gradle


def _valid_model(archive: Path) -> bool:
    if not _safe(archive).is_file() or archive.stat().st_size > 128 * 1024 * 1024:
        return False
    with archive.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == _MODEL_SHA256


@dataclass(frozen=True)
class _Tools:
    jdk: Path | None
    sdk: Path | None
    sdk_parts: tuple[bool, bool, bool]
    gradle: Path | None
    model: Path | None

    @property
    def ready(self) -> bool:
        return all((self.jdk, self.sdk, self.gradle, self.model))


def _discover(root: Path) -> _Tools:
    home = _home(root)
    for name in ("jdk-21", "sdk", _GRADLE):
        _safe(home / name)
    jdks, sdks, gradles = _candidates(home)
    jdk = next((path for path in jdks if _is_jdk(path)), None)
    gradle = next((path for path in gradles if _is_gradle(path)), None)
    # Não misture ferramentas de SDKs distintos nem complete uma instalação do usuário.
    sdk, parts = max(((path, _sdk_parts(path)) for path in sdks), key=lambda item: sum(item[1]))
    model = next((path for path in (state_path(root, "android", "models", _MODEL), _temporary(root) / _MODEL)
                  if _valid_model(path)), None)
    return _Tools(jdk, sdk if all(parts) else None, parts, gradle, model)


def _supported() -> bool:
    return (_WINDOWS or sys.platform == "linux") and platform.machine().lower() in {"x86_64", "amd64"}


def diagnose(root: Path) -> dict:
    """Mostra a prontidão local sem expor caminhos, configuração ou variáveis do processo."""
    try:
        tools = _discover(root)
    except (OSError, RuntimeError, ValueError):
        return {"ready": False, "components": [
            {"name": "Armazenamento Android", "status": "Indisponível", "ready": False},
        ]}
    platform_ok = _supported()
    checks = [
        ("Windows ou Linux x64", platform_ok),
        ("JDK 21", tools.jdk is not None),
        ("Android SDK 36", tools.sdk_parts[0]),
        ("Build Tools 35.0.0", tools.sdk_parts[1]),
        ("Build Tools 36.0.0", tools.sdk_parts[2]),
        ("Gradle 8.14.3", tools.gradle is not None),
        ("Vosk português 0.3", tools.model is not None),
    ]
    return {"ready": platform_ok and tools.ready, "components": [
        {"name": name, "status": "Disponível" if ready else "Indisponível", "ready": ready}
        for name, ready in checks
    ]}


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Redirecionamento inseguro na preparação do Android.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str):
    return urllib.request.build_opener(_HttpsOnly()).open(url, timeout=90)


def _download(url: str, target: Path, digest: str, size: int | None = None) -> None:
    # O índice oficial do Google fornece SHA-1 e tamanho. Os demais pacotes usam SHA-256.
    checksum = hashlib.sha1(usedforsecurity=False) if size is not None else hashlib.sha256()
    count = 0
    with _open(url) as response, target.open("xb") as output:
        while block := response.read(1024 * 1024):
            count += len(block)
            if count > (size or 512 * 1024 * 1024):
                raise ValueError("O tamanho do pacote Android excedeu o limite.")
            checksum.update(block)
            output.write(block)
    if (size is not None and count != size) or checksum.hexdigest() != digest:
        raise ValueError("A verificação de integridade de um pacote Android falhou.")


def _unpack(archive: Path, target: Path) -> Path:
    target.mkdir()
    if archive.name.endswith(".tar.gz"):
        with tarfile.open(archive, "r:gz") as package:
            # O JDK Linux pode conter links internos para arquivos de licença.
            if not hasattr(tarfile, "data_filter"):
                raise ValueError("Atualize o Python para extrair o JDK com segurança.")
            package.extractall(target, filter="data")
    else:
        with zipfile.ZipFile(archive) as package:
            for item in package.infolist():
                mode = item.external_attr >> 16
                if (":" in item.filename or "\\" in item.filename or item.filename.startswith("/")
                        or ".." in item.filename.split("/") or stat.S_ISLNK(mode)):
                    raise ValueError("Caminho inválido em pacote Android.")
                extracted = Path(package.extract(item, target))
                if mode & 0o111 and not _WINDOWS:
                    extracted.chmod(0o755)
    contents = list(target.iterdir())
    if len(contents) != 1 or not contents[0].is_dir() or contents[0].is_symlink():
        raise ValueError("Estrutura inesperada em pacote Android.")
    return contents[0]


def _jdk(stage: Path) -> Path:
    archive = stage / ("amazon-corretto-21-x64-windows-jdk.zip" if _WINDOWS
                       else "amazon-corretto-21-x64-linux-jdk.tar.gz")
    base = "https://corretto.aws/downloads/"
    with _open(base + "latest_sha256/" + archive.name) as response:
        checksum = response.read(128).strip()
    if not re.fullmatch(rb"[a-f0-9]{64}", checksum):
        raise ValueError("Não foi possível confirmar o SHA-256 do JDK 21.")
    _download(base + "latest/" + archive.name, archive, checksum.decode("ascii"))
    return _unpack(archive, stage / "jdk")


def _gradle(stage: Path) -> Path:
    archive = stage / f"{_GRADLE}-bin.zip"
    _download("https://downloads.gradle.org/distributions/" + archive.name, archive, _GRADLE_SHA256)
    return _unpack(archive, stage / "gradle")


def _process_env(jdk: Path, sdk: Path, temp: Path) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "JAVA_OPTS", "GRADLE_OPTS",
                "ANDROID_SDK_HOME", "ANDROID_SDK_MANAGER_OPTS", "REPO_OS_OVERRIDE"):
        env.pop(key, None)
    env.update(JAVA_HOME=str(jdk), ONMYOJI_JAVA_HOME=str(jdk), ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk),
               ANDROID_USER_HOME=str(temp / "android-home"), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
               PATH=str(jdk / "bin") + os.pathsep + env.get("PATH", ""))
    return env


def _sdk(stage: Path, jdk: Path) -> Path:
    host = "win" if _WINDOWS else "linux"
    size, digest = _COMMAND_TOOLS[host]
    archive = stage / f"commandlinetools-{host}-14742923_latest.zip"
    _download("https://dl.google.com/android/repository/" + archive.name, archive, digest, size)
    sdk = stage / "sdk"
    tools = sdk / "cmdline-tools/latest"
    tools.parent.mkdir(parents=True)
    _unpack(archive, stage / "tools").rename(tools)
    # Equivalente ao sdkmanager sem shell, sem configuração pessoal e sem aceitar
    # licenças de outros pacotes do catálogo por meio de --licenses.
    command = [str(jdk / "bin" / _binary("java")), f"-Duser.home={stage}", f"-Djava.io.tmpdir={stage}",
               f"-Dcom.android.sdklib.toolsdir={tools}", "-cp", str(tools / "lib/sdkmanager-classpath.jar"),
               "com.android.sdklib.tool.sdkmanager.SdkManagerCli", f"--sdk_root={sdk}", "--install", *_SDK_PACKAGES]
    result = subprocess.run(command, cwd=stage, env=_process_env(jdk, sdk, stage), input=b"y\n" * 8,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800)
    if result.returncode:
        raise ValueError("O SDK Manager não conseguiu instalar a plataforma e as Build Tools do Android.")
    return sdk


def _publish(source: Path, target: Path, valid: bool) -> Path:
    if not valid:
        raise ValueError("Pacote Android incompleto ou incompatível.")
    if os.path.lexists(target):
        raise ValueError("Há um pacote Android local incompatível. O conteúdo existente foi preservado.")
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    return target


def _model(root: Path, stage: Path, source: Path | None) -> None:
    cache = _safe(state_path(root, "android", "models", _MODEL))
    build = _safe(_temporary(root) / _MODEL)
    if source is None:
        source = stage / _MODEL
        _download("https://alphacephei.com/vosk/models/" + _MODEL, source, _MODEL_SHA256)
    for target in (cache, build):
        if source == target or _valid_model(target):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        candidate = stage / "checked.zip"
        shutil.copyfile(source, candidate)
        if not _valid_model(candidate):
            raise ValueError("Modelo de voz inválido.")
        candidate.replace(target)


def prepare(root: Path, progress: Callable[[str], None], accept_licenses: bool) -> None:
    """Reaproveita instalações compatíveis e nunca altera o SDK pessoal do operador."""
    if not _supported():
        raise ValueError("A preparação do Android requer Windows ou Linux x64.")
    try:
        tools = _discover(root)
        if not tools.ready and accept_licenses is not True:
            raise ValueError("Confirme as licenças antes de baixar os componentes Android.")
        temp = _temporary(root)
        home = _home(root)
        temp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp, prefix="install-") as directory:
            stage = Path(directory)
            jdk = tools.jdk
            if jdk is None:
                progress("Instalando o JDK 21.")
                candidate = _jdk(stage)
                jdk = _publish(candidate, home / "jdk-21", _is_jdk(candidate))
            if tools.gradle is None:
                progress("Instalando o Gradle 8.14.3.")
                candidate = _gradle(stage)
                _publish(candidate, home / _GRADLE, _is_gradle(candidate / "bin" / _gradle_name()))
            if tools.sdk is None:
                progress("Instalando o Android SDK 36 e as Build Tools 35 e 36.")
                candidate = _sdk(stage, jdk)
                _publish(candidate, home / "sdk", all(_sdk_parts(candidate)))
            progress("Verificando o modelo de voz em português.")
            _model(root, stage, tools.model)
        if not _discover(root).ready:
            raise ValueError("O ambiente de compilação Android está incompleto.")
    except (OSError, RuntimeError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile) as error:
        raise ValueError("A preparação do Android falhou. Verifique a conexão e o armazenamento.") from error


def environment(root: Path) -> dict[str, str]:
    """Ambiente para subprocess.run sem alterações globais no processo ou no sistema."""
    try:
        tools = _discover(root)
        if not (_supported() and tools.jdk and tools.sdk and tools.gradle and tools.model):
            raise ValueError("Prepare o ambiente de compilação Android antes de continuar.")
        env = _process_env(tools.jdk, tools.sdk, _temporary(root))
        env["GRADLE"] = str(tools.gradle)
        env["GRADLE_USER_HOME"] = str(_safe(state_path(root, "android", "gradle-home")))
        return env
    except (OSError, RuntimeError) as error:
        raise ValueError("Não foi possível acessar o ambiente de compilação Android.") from error

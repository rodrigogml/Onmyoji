"""Compilação local com dados transitórios em tmp/ e modelo de voz verificado."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

APP = Path(__file__).resolve().parent
TEMP = APP.parent / "tmp" / "android"
MODEL = "vosk-model-small-pt-0.3"
DIGEST = "6e1ce909032e1afa7a88e68a3d628ecafff302bdf195befab308826c395e93b7"


def model():
    archive = TEMP / (MODEL + ".zip")
    if not archive.exists():
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen("https://alphacephei.com/vosk/models/" + archive.name, timeout=90) as source:
            with partial.open("wb") as target:
                shutil.copyfileobj(source, target)
        if hashlib.sha256(partial.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Download do modelo inválido.")
        partial.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Verificação do modelo local falhou.")
    target = TEMP / "assets" / "model-pt"
    with zipfile.ZipFile(archive) as package:
        for item in package.infolist():
            if item.is_dir():
                continue
            path = target / Path(item.filename).relative_to(MODEL)
            if not path.resolve().is_relative_to(target.resolve()):
                raise ValueError("Caminho inválido no pacote.")
            path.parent.mkdir(parents=True, exist_ok=True)
            data = package.read(item)
            if not path.exists() or path.read_bytes() != data:
                path.write_bytes(data)


def main():
    TEMP.mkdir(exist_ok=True, parents=True)
    os.environ.update(TEMP=str(TEMP), TMP=str(TEMP), TMPDIR=str(TEMP), ANDROID_USER_HOME=str(TEMP / "android-home"))
    os.environ["GRADLE_OPTS"] = os.environ.get("GRADLE_OPTS", "") + f' "-Djava.io.tmpdir={TEMP}"'
    model()
    executable = os.environ.get("GRADLE") or shutil.which("gradle")
    if not executable:
        raise SystemExit("Configure GRADLE com o caminho do Gradle 8.14.3.")
    tasks = sys.argv[1:] or ["testDebugUnitTest", "assembleDebug"]
    return subprocess.call([executable, "--no-daemon", "--console=plain", "--project-cache-dir",
                            str(TEMP / "project-cache"), f"-Pkotlin.project.persistent.dir={TEMP / 'kotlin'}",
                            *tasks], cwd=APP)


if __name__ == "__main__":
    sys.exit(main())

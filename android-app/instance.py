"""Administração Android por JSON. Invocado pelo painel ou localmente com --wait."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "onmyoji-daemon/src"))
sys.path.insert(0, str(ROOT / "android-app"))

from onmyoji_daemon import android_toolchain
from onmyoji_daemon.config_publication import write_instance_text
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.state_layout import state_path, SETUP_VERSION
import distribute
import instance_brand as brand
import instance_build as build
import instance_identity as keys


def read(path: Path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def message(exc: Exception) -> str:
    # Não repasse exceções de bibliotecas, comandos ou caminhos privados ao navegador.
    if type(exc) in (ValueError, PublicHostError, Busy) and re.fullmatch(r"[^/\\\r\n]{1,350}", str(exc)):
        return str(exc)
    if isinstance(exc, subprocess.TimeoutExpired):
        return "Tempo de compilação esgotado. Confira a conexão e tente novamente."
    if isinstance(exc, subprocess.CalledProcessError):
        return "Falha ao assinar ou verificar o pacote Android."
    return "Não foi possível concluir a operação. Confira o ambiente Android e o armazenamento."


class Busy(ValueError):
    pass


@contextlib.contextmanager
def exclusive(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy("Há uma operação Android em andamento.") from None
        yield  # O fechamento libera o bloqueio mesmo após uma interrupção.


def saved_skin(php: str):
    return json.loads(subprocess.check_output([php, str(ROOT / "webui/android_skin.php")],
                                              cwd=ROOT, stderr=subprocess.DEVNULL, timeout=20))


class Android:
    def __init__(self, root: Path, skin: dict, php: str | None = None):
        self.root = root.resolve()
        self.skin = skin
        self.php = php
        self.state = state_path(self.root, "android")
        self.temp = self.root / "tmp/android"
        if self.state.resolve() != self.state or self.temp.resolve() != self.temp:
            raise ValueError("Armazenamento Android inválido.")
        self.lock = self.state / "build.lock"
        self.releases = self.state / "releases"
        self.preferences = self.root / "configs/android-instance/settings.json"
        if self.preferences.resolve() != self.preferences:
            raise ValueError("Diretório de preferências Android inválido.")

    def write(self, name: str, data):
        target = self.state / name
        if target.resolve() != target:
            raise ValueError("Armazenamento Android inválido.")
        write_instance_text(self.root, target, json.dumps(data, ensure_ascii=False))

    def settings(self):
        return read(self.preferences) or {"origin": brand.hosts(self.root)[1], "policy": "prepare"}

    def save_settings(self, data):
        write_instance_text(self.root, self.preferences, json.dumps({k: data[k] for k in ("origin", "policy")}))

    def job(self):
        job = read(self.state / "job.json", {"running": False, "stage": "", "error": "", "log": []})
        if job["running"] and time.time() > job["started"] + 30:
            try:
                with exclusive(self.lock):
                    job = read(self.state / "job.json")
                    if job["running"] and time.time() > job["started"] + 30:
                        job.update(running=False, stage="Interrompido", error="A operação foi interrompida. Tente novamente.")
                        self.write("job.json", job)
            except Busy:
                pass
        return job

    def status(self):
        settings = self.settings()
        current = read(self.state / "published.json")
        candidate = self.candidate(current)
        identity_error = ""
        try:
            key = keys.identity(self.root)
        except ValueError as exc:
            key, identity_error = None, message(exc)
        history = [current] if current else []
        if self.releases.is_dir():
            entries = sorted((p for p in self.releases.iterdir() if p.name.isdecimal()), key=lambda p: -int(p.name))
            for path in entries:
                meta = read(path / "manifest.json")
                if meta and meta.get("versionCode") != (current or {}).get("versionCode") and (path / "published.json").is_file():
                    history.append({**meta, "publishedAt": read(path / "published.json")["publishedAt"]})
                    if len(history) == 30:
                        break
        latest = candidate or current
        return dict(settings=settings, hosts=sorted(brand.hosts(self.root)[0]),
                    environment=android_toolchain.diagnose(self.root),
                    identity={k: key[k] for k in ("applicationId", "certificateSha256")} if key else None,
                    identityError=identity_error,
                    job={k: v for k, v in self.job().items() if k in ("running", "stage", "log", "error")},
                    outdated=bool(latest and self.changed(latest, settings)),
                    published=current, candidate=candidate, history=history)

    def changed(self, meta, settings):
        return bool(self.skin.get("invalid")) or meta["fingerprint"] != brand.fingerprint(
            self.root, settings["origin"], self.skin)

    def candidate(self, current):
        candidate = read(self.state / "candidate.json")
        if candidate and (not current or candidate["versionCode"] > current["versionCode"]):
            return candidate
        return None

    def previous(self, code):
        if type(code) is not int or code <= 0:
            raise ValueError("Escolha uma versão publicada.")
        directory = self.releases / str(code)
        if directory.resolve() != directory or not (directory / "published.json").is_file():
            raise ValueError("Escolha uma versão publicada.")
        return read(directory / "manifest.json")

    def publish(self, code: int):
        current = read(self.state / "published.json")
        meta = self.candidate(current)
        if not meta or type(code) is not int or meta["versionCode"] != code:
            raise ValueError("A versão em preparação mudou. Atualize a página.")
        directory = self.releases / str(code)
        key = keys.identity(self.root, True)
        if (directory.resolve() != directory or meta != read(directory / "manifest.json")
                or key["versionCode"] != code or key["applicationId"] != meta["applicationId"]
                or key["certificateSha256"] != meta["certificateSha256"]):
            raise ValueError("A versão não corresponde à identidade deste aplicativo.")
        settings = self.settings()
        brand.verify_host(self.root, settings["origin"])
        if self.php:
            self.skin = saved_skin(self.php)
        if self.changed(meta, settings) or settings["origin"] != meta["origin"]:
            raise ValueError("A configuração ou a base Android mudou. Compile novamente.")
        for artifact in [meta] + ([meta["bundle"]] if "bundle" in meta else []):
            path = directory / artifact["file"]
            if (path.resolve().parent != directory or path.resolve() != path or not path.is_file()
                    or path.stat().st_size != artifact["bytes"] or distribute.digest(path) != artifact["sha256"]):
                raise ValueError("Pacote alterado ou incompleto. A versão publicada foi preservada.")
        published = {**meta, "publishedAt": int(time.time())}
        # O ponteiro é a única escrita que ativa a nova versão. A atual já consta no histórico.
        if current:
            self.write(f"releases/{current['versionCode']}/published.json", {"publishedAt": current["publishedAt"]})
        self.write("published.json", published)

    def build(self, request: dict, progress):
        if self.skin.get("invalid"):
            raise ValueError("Revise os avisos da Skin salva antes de compilar o aplicativo.")
        settings = self.settings()
        origin = settings["origin"]
        progress("Validando a origem HTTPS do painel.")
        brand.verify_host(self.root, origin)
        if not self.preferences.exists():
            self.save_settings(settings)
        previous = self.previous(request["versionCode"]) if request["action"] == "rollback" else None
        notes = request.get("notes", "").strip()
        if len(notes) > 2048 or type(request.get("store", False)) is not bool:
            raise ValueError("Confira as opções e limite as notas a 2048 caracteres.")
        bump = request.get("bump", "patch")
        progress("Conferindo os componentes de compilação.")
        android_toolchain.prepare(self.root, progress, False)
        key = keys.identity(self.root, True)
        version = build.next_version(key["version"], bump)
        code = max(key["versionCode"] + 1, int(time.time()) - 1577836800)
        if not 1 <= code <= 2100000000:
            raise ValueError("Limite de versionCode atingido. Verifique o relógio.")
        fingerprint = brand.fingerprint(self.root, origin, self.skin)
        base = (self.root / "android-app/version.txt").read_text("utf-8").strip()
        metadata = dict(version=version, versionCode=code, name=self.skin["name"].strip(), origin=origin,
                        baseVersion=base, setupVersion=SETUP_VERSION, notes=notes, fingerprint=fingerprint,
                        publishedAt=0)
        self.temp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.temp, prefix="app-") as staging:
            workspace = Path(staging) / "w"
            release = Path(staging) / "release"
            release.mkdir()
            source = release / "source.zip"
            if previous:
                progress("Recuperando a versão anterior com um novo número.")
                if previous["applicationId"] != key["applicationId"] or previous["certificateSha256"] != key["certificateSha256"]:
                    raise ValueError("A versão anterior pertence a outro aplicativo.")
                shutil.copyfile(self.releases / str(request["versionCode"]) / source.name, source)
                build.recover(workspace, source, previous["sourceSha256"])
                metadata.update(name=previous["name"], baseVersion=previous["baseVersion"],
                                setupVersion=previous["setupVersion"], restoredFrom=previous["versionCode"],
                                notes="Restauração da versão " + previous["version"])
            else:
                progress("Gerando ícone, tela de abertura e cores da Skin.")
                build.snapshot(self.root, workspace, self.skin, SETUP_VERSION, source)
            metadata["sourceSha256"] = distribute.digest(source)
            result = build.compile_app(self.root, workspace, release, metadata, key,
                                       request.get("store", bool(previous and "bundle" in previous)), progress)
            if self.php:
                self.skin = saved_skin(self.php)
            if self.changed(result, self.settings()):
                raise ValueError("A base mudou durante a compilação. Compile novamente.")
            (release / "manifest.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            self.releases.mkdir(exist_ok=True)
            if self.releases.resolve() != self.releases:
                raise ValueError("Armazenamento de versões inválido.")
            keys.reserve(self.root, key, version, code)
            release.rename(self.releases / str(code))
            self.write("candidate.json", result)
            progress("Versão " + version + " verificada.")
        if settings["policy"] == "publish" and not previous:
            self.publish(code)
            progress("Versão publicada.")

    def run(self, request, job):
        def progress(stage):
            job["log"] = (job["log"] + [stage])[-30:]
            job["stage"] = stage
            self.write("job.json", job)
        try:
            if request["action"] == "prepare":
                android_toolchain.prepare(self.root, progress, request.get("acceptLicenses") is True)
            else:
                self.build(request, progress)
            job.update(running=False, stage="Concluído")
        except Exception as exc:
            job.update(running=False, stage="Falha", error=message(exc))
        self.write("job.json", job)

    def dispatch(self, request, *, wait=False, worker=None):
        action = request["action"]
        if action == "status":
            return self.status()
        self.job()
        with exclusive(self.lock):
            job = read(self.state / "job.json", {})
            if worker:
                if worker == job.get("id") and job.get("running") and action in {"build", "rollback", "prepare"}:
                    self.run(request, job)
                return {}
            if job.get("running"):
                raise Busy("Há uma operação Android em andamento.")
            if action == "auto":
                settings = self.settings()
                latest = read(self.state / "published.json")
                last = self.candidate(latest) or latest
                if (settings["policy"] not in ("prepare", "publish") or not last or not self.changed(last, settings)
                        or job.get("error") and time.time() - job.get("started", 0) < 3600):
                    return {}
                request = dict(action="build", bump="patch", notes="Atualização da base Android ou da Skin.",
                               store="bundle" in last)
                action, wait = "build", True
            if action in ("probe", "confirm"):
                host, validation = brand.validation_for(self.root, self.settings()["origin"])
                args = host["alias"], "web-ui", host["revision"]
                if action == "probe":
                    link = validation.start_external(*args)
                    return {k: link[k] for k in ("url", "nonce", "expires_at")}
                validation.confirm_external(*args, request["nonce"])
            elif action == "save":
                brand.require_host(self.root, request["origin"])
                if request["policy"] not in ("manual", "prepare", "publish"):
                    raise ValueError("Escolha uma política de atualização.")
                self.save_settings(request)
            elif action == "publish":
                self.publish(request["versionCode"])
            elif action == "backup":
                return {"backup": keys.backup(self.root, request["password"])}
            elif action == "restore":
                keys.restore(self.root, request["password"], request["backup"])
            elif action in {"build", "rollback", "prepare"}:
                if action == "prepare" and request.get("acceptLicenses") is not True:
                    raise ValueError("Confirme as licenças dos componentes Android.")
                if action == "rollback":
                    self.previous(request["versionCode"])
                job = dict(id=uuid.uuid4().hex, started=int(time.time()), running=True,
                           stage="Iniciando", log=[], error="")
                self.write("job.json", job)
                if wait:
                    self.run(request, job)
                    if job["error"]:
                        raise ValueError(job["error"])
                else:
                    try:
                        command = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()),
                                   "--worker", job["id"], "--php", self.php or "php"]
                        process = subprocess.Popen(command, cwd=self.root, stdin=subprocess.PIPE,
                                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                   start_new_session=os.name != "nt", close_fds=True,
                                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        with process.stdin as stream:
                            stream.write(json.dumps({**request, "skin": self.skin}).encode())
                    except Exception:
                        job.update(running=False, stage="Falha", error="Não foi possível iniciar a tarefa Android.")
                        self.write("job.json", job)
                        raise
            else:
                raise ValueError("Operação Android inválida.")
        return self.status()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--worker")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--php", default="php")
    args = parser.parse_args()
    try:
        request = {"action": "auto"} if args.auto else json.loads(sys.stdin.buffer.read(131073))
        skin = request.pop("skin", None)
        if skin is None:
            skin = saved_skin(args.php)
        controller = Android(ROOT, skin, args.php)
        for attempt in range(51):
            try:
                result = controller.dispatch(request, wait=args.wait, worker=args.worker)
                break
            except Busy:
                if not args.worker or attempt == 50:
                    raise ValueError("Há uma operação Android em andamento.") from None
                time.sleep(0.1)
        print(json.dumps({"ok": True, **result}))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": message(exc)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Operações da instalação inicial compartilhadas pelo console e pela Web UI."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from .codex_app_server import CodexProtocolError
from .codex_model_catalog import fetch_models, model_identifier, preferred_reasoning_effort, reasoning_efforts_for_model, valid_service_tier
from .config_publication import write_instance_text
from .linux_service import execution_profile_path, load_execution_profile, save_execution_profile
from .mcp.reconciliation import McpReconciliation, McpReconciliationError
from .state_layout import (
    LAYOUT_VERSION, SETUP_VERSION, MemoryMigrationBlocked, StateLayoutError, codex_home,
    migrate_installation as migrate_state_layout, version_path as state_version_path,
)

SYSTEM_BEGIN = "# BEGIN ONMYOJI MANAGED CODEX SETTINGS"
SYSTEM_END = "# END ONMYOJI MANAGED CODEX SETTINGS"
INSTANCE_SKILLS_DIRECTORY = "shikigami-skills"
SHIKIGAMI_SKILLS_STATE = "configs/shikigami/skills.toml"
SANDBOXES = ["read-only", "workspace-write", "danger-full-access"]
APPROVALS = ["on-request", "never"]
WEB_REASONING_SUMMARIES = ("none", "auto", "concise", "detailed")


@dataclass(frozen=True)
class Skill:
    identifier: str
    title: str
    source: Path
    description: str
    setup_script: Path | None = None


def discover(root: Path, *, describe_scripts: bool = True) -> list[Skill]:
    """Lê metadados das skills sem executar scripts quando chamado pela Web UI."""
    skills: list[Skill] = []
    directory = root / INSTANCE_SKILLS_DIRECTORY
    scripts = sorted(directory.glob("*/setupSkill.py")) if describe_scripts else []
    for script in scripts:
        result = subprocess.run([sys.executable, str(script), "--onmyoji-root", str(root), "--action", "describe", "--json"], text=True, encoding="utf-8", errors="replace", capture_output=True, env={**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        try:
            data = json.loads(result.stdout) if result.returncode == 0 else {}
            skills.append(Skill(data["id"], data["title"], script.parent, data.get("description", ""), script))
        except (json.JSONDecodeError, KeyError):
            continue
    instance_directory = root / INSTANCE_SKILLS_DIRECTORY
    for skill_file in sorted(instance_directory.glob("*/SKILL.md")):
        source = skill_file.parent
        if (source / "setupSkill.py").is_file():
            continue
        identifier = source.name
        title = identifier.replace("-", " ").replace("_", " ").title()
        skills.append(Skill(identifier, title, source, "Skill do Shikigami sem configuração."))
    return skills


def config_path(root: Path) -> Path: return codex_home(root) / "config.toml"


def system_path(root: Path) -> Path: return root / "configs" / "onmyoji-system.toml"


def skill_state_path(root: Path) -> Path: return root / SHIKIGAMI_SKILLS_STATE


def verify_state_layout(root: Path, *, signal_memory_stop: bool = False) -> tuple[bool, str]:
    """Aplica migrações de layout antes de qualquer serviço usar arquivos locais."""
    try:
        moved = migrate_state_layout(root)
    except StateLayoutError as error:
        if signal_memory_stop and isinstance(error, MemoryMigrationBlocked):
            raise
        return False, str(error)
    marker = state_version_path(root)
    if moved:
        return True, "Estado operacional migrado para state/: " + ", ".join(moved) + "."
    return True, f"Layout de estado v{LAYOUT_VERSION} confirmado pelo setup {SETUP_VERSION} ({marker.relative_to(root)})."


def default_system() -> dict[str, object]:
    return {
        "shikigami_identity": "",
        "shikigami_installed": False,
        "python_mode": "isolated",
        "python_base_executable": "",
        "python_executable": "",
        "executable": "",
        "model": "gpt-6.1-sol",
        "model_reasoning_effort": "medium",
        "service_tier": "",
        "show_comments": False,
        "model_reasoning_summary": "none",
        "show_execution": False,
        "project_directory": "",
        "sandbox_mode": "workspace-write",
        "approval_policy": "on-request",
        "additional_writable_directories": [],
    }


def discover_codex_executables() -> list[str]:
    """Encontra todas as instalações locais do Codex visíveis pelo PATH atual."""
    candidates: list[str] = []

    def add(path: str | Path | None) -> None:
        if not path:
            return
        candidate = Path(path).expanduser()
        if candidate.is_file():
            resolved = str(candidate.resolve())
            if resolved.casefold() not in {value.casefold() for value in candidates}:
                candidates.append(resolved)

    names = ("codex", "codex.exe", "codex.cmd", "codex.bat")
    for name in names:
        add(shutil.which(name))
    for raw_directory in os.environ.get("PATH", "").split(os.pathsep):
        if not raw_directory:
            continue
        directory = Path(raw_directory.strip('"'))
        for name in names:
            add(directory / name)
    return candidates


def catalog_model(catalog: list[dict[str, object]], identifier: str) -> dict[str, object] | None:
    """Localiza um modelo pelo identificador persistido na configuração."""
    return next((model for model in catalog if model_identifier(model) == identifier), None)


def diagnostic_detail(completed: subprocess.CompletedProcess[str]) -> str:
    """Resume a saída de um comando sem expor valores sensíveis em telas de diagnóstico."""
    detail = (completed.stdout or completed.stderr or "").strip()
    return re.sub(r"(?i)(token|password|secret|access[_-]?token)\s*[=:]\s*\S+", r"\1=[redacted]", detail)[-500:]


def validate_codex_executable(executable: str) -> tuple[bool, str]:
    """Confirma que o executável configurado inicia e responde à consulta de versão."""
    if not executable:
        return False, "Executável do Codex-CLI não configurado."
    try:
        completed = subprocess.run([executable, "--version"], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=20)
    except OSError as error:
        return False, f"Não foi possível iniciar o executável: {error}"
    except subprocess.TimeoutExpired:
        return False, "A consulta de versão do Codex-CLI excedeu 20 segundos."
    if completed.returncode != 0:
        return False, diagnostic_detail(completed) or f"O Codex-CLI terminou com código {completed.returncode}."
    return True, diagnostic_detail(completed) or "Codex-CLI respondeu à consulta de versão."


def codex_setup_directory(root: Path) -> Path:
    """Retorna a área temporária para comandos auxiliares do Codex-CLI."""
    directory = root.resolve() / "tmp" / "codex-cli"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def validate_codex_login(root: Path, data: dict[str, object]) -> tuple[bool, str]:
    """Confirma a autenticação do CODEX_HOME da instância sem revelar credenciais."""
    executable_ok, executable_detail = validate_codex_executable(str(data["executable"]))
    if not executable_ok:
        return False, executable_detail
    try:
        environment = codex_setup_environment(root)
        completed = subprocess.run([str(data["executable"]), "login", "status"], cwd=str(codex_setup_directory(root)), env=environment, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=20)
    except (OSError, McpReconciliationError) as error:
        return False, f"Não foi possível consultar o login do Codex-CLI: {error}"
    except subprocess.TimeoutExpired:
        return False, "A consulta de login do Codex-CLI excedeu 20 segundos."
    if completed.returncode != 0:
        return False, diagnostic_detail(completed) or "Nenhum login ativo foi encontrado para esta instância."
    return True, diagnostic_detail(completed) or "Login do Codex-CLI confirmado."


def fetch_codex_model_catalog(
    root: Path, executable: str, *, timeout: float = 30, configurable_only: bool = True,
) -> tuple[list[dict[str, object]] | None, str]:
    """Consulta o catálogo da conta, com opção de incluir modelos sem ajuste de esforço."""
    try:
        environment = codex_setup_environment(root)
        process = subprocess.Popen([executable, "app-server"], cwd=str(codex_setup_directory(root)), env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, McpReconciliationError) as error:
        return None, f"Não foi possível iniciar o App Server do Codex: {error}"
    assert process.stdin and process.stdout
    messages: queue.Queue[str | None] = queue.Queue()

    def read_output() -> None:
        for line in process.stdout:
            messages.put(line)
        messages.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()

    def send(message: dict[str, object]) -> None:
        process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        process.stdin.flush()

    def receive(identifier: int, timeout: float) -> dict[str, object] | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = messages.get(timeout=max(0, deadline - time.monotonic()))
                if line is None:
                    return None
                message = json.loads(line)
            except (queue.Empty, json.JSONDecodeError):
                continue
            if isinstance(message, dict) and message.get("id") == identifier:
                return message
        return None

    next_id = 1

    def request(method: str, params: dict[str, object], *, timeout: float) -> dict[str, object]:
        nonlocal next_id
        identifier = next_id
        next_id += 1
        send({"method": method, "id": identifier, "params": params})
        response = receive(identifier, timeout)
        if response is None or not isinstance(result := response.get("result"), dict):
            raise CodexProtocolError("O App Server não retornou o catálogo de modelos.")
        return result

    try:
        send({"method": "initialize", "id": 0, "params": {"clientInfo": {"name": "onmyoji_setup", "title": "Onmyōji Setup", "version": "1"}}})
        initialization = receive(0, timeout)
        if initialization is None or not isinstance(initialization.get("result"), dict):
            return None, "O App Server do Codex não confirmou a inicialização."
        send({"method": "initialized", "params": {}})
        models = fetch_models(request, timeout=timeout)
    except CodexProtocolError as error:
        return None, str(error)
    except OSError:
        return None, "A comunicação com o App Server do Codex foi interrompida."
    finally:
        with suppress(OSError):
            process.stdin.close()
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)
    catalog = [model for model in models if reasoning_efforts_for_model(model)] if configurable_only else models
    if not catalog:
        return None, "A conta não possui modelos configuráveis visíveis no catálogo do Codex."
    return catalog, f"{len(catalog)} modelo(s) disponível(is) para a conta atual."


def check_catalog_selection(catalog: list[dict[str, object]], data: dict[str, object]) -> tuple[bool, str]:
    model = catalog_model(catalog, str(data["model"]).strip())
    if model is None:
        return False, f"O modelo configurado ({data['model']}) não está disponível para a conta atual."
    effort = str(data["model_reasoning_effort"])
    efforts = reasoning_efforts_for_model(model)
    if not effort and not efforts:
        return True, f"Modelo {model_identifier(model)} confirmado pelo catálogo atual."
    if effort not in efforts:
        return False, f"O esforço {effort} não é compatível com o modelo {model_identifier(model)} na conta atual."
    return True, f"Modelo {model_identifier(model)} e esforço {effort} confirmados pelo catálogo atual."


def validate_codex_selection(root: Path, data: dict[str, object]) -> tuple[bool, str]:
    """Garante que modelo e raciocínio ainda pertencem ao catálogo autenticado atual."""
    catalog, detail = codex_model_catalog(root, data, configurable_only=bool(data["model_reasoning_effort"]))
    return (False, detail) if catalog is None else check_catalog_selection(catalog, data)


def run_codex_model_check(root: Path, data: dict[str, object]) -> tuple[bool, str]:
    """Exercita, em somente leitura, um modelo já confirmado pelo catálogo."""
    executable = str(data["executable"])
    model = str(data["model"]).strip()
    effort = str(data["model_reasoning_effort"])
    command = [executable, "exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", "--model", model]
    if effort:
        command.extend(("--config", f"model_reasoning_effort={json.dumps(effort)}"))
    command.append("Responda exatamente: OK")
    try:
        environment = codex_setup_environment(root)
        completed = subprocess.run(
            command, cwd=str(codex_setup_directory(root)), env=environment, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120,
        )
    except (OSError, McpReconciliationError) as error:
        return False, f"Não foi possível iniciar a validação do modelo: {error}"
    except subprocess.TimeoutExpired:
        return False, "A validação do modelo excedeu 120 segundos."
    if completed.returncode != 0:
        detail = diagnostic_detail(completed)
        return False, detail or f"O Codex-CLI recusou o modelo com código {completed.returncode}."
    return True, f"Modelo {model} respondeu à execução de validação."


def load_system(root: Path) -> dict[str, object]:
    path = system_path(root)
    if not path.exists(): return default_system()
    try: raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError: return default_system()
    values = default_system()
    shikigami = raw.get("shikigami", {})
    if isinstance(shikigami, dict):
        if isinstance(shikigami.get("identity"), str): values["shikigami_identity"] = shikigami["identity"].strip()
        if isinstance(shikigami.get("installed"), bool): values["shikigami_installed"] = shikigami["installed"]
    python = raw.get("python", {})
    if isinstance(python, dict):
        if python.get("mode") in {"isolated", "global"}: values["python_mode"] = python["mode"]
        if isinstance(python.get("base_python"), str): values["python_base_executable"] = python["base_python"]
        if isinstance(python.get("executable"), str): values["python_executable"] = python["executable"]
    else:
        # Migração sem remoção: o próximo salvamento centraliza a escolha antiga.
        try:
            legacy = tomllib.loads((root / "configs" / "daemon" / "daemon.toml").read_text(encoding="utf-8")).get("runtime", {})
        except (OSError, tomllib.TOMLDecodeError):
            legacy = {}
        if isinstance(legacy, dict):
            legacy_mode = str(legacy.get("mode") or "dedicated")
            if legacy_mode == "global":
                values["python_mode"] = "global"; values["python_executable"] = str(legacy.get("executable") or "")
            else:
                values["python_mode"] = "isolated"; values["python_base_executable"] = str(legacy.get("base_python") or legacy.get("executable") or sys.executable)
    for key, value in raw.get("codex", {}).items():
        if key in ("show_comments", "show_execution"):
            if type(value) is bool:
                values[key] = value
        elif key == "model_reasoning_summary":
            if value in WEB_REASONING_SUMMARIES:
                values[key] = value
        elif key in values and isinstance(value, str):
            values[key] = value
        if key == "additional_writable_directories" and isinstance(value, list) and all(isinstance(item, str) for item in value): values[key] = value
    return values


def render_system(data: dict[str, object]) -> str:
    codex_keys = tuple(key for key in default_system() if not key.startswith(("shikigami_", "python_")))
    data = {"service_tier": "", "show_comments": False, "model_reasoning_summary": "none", "show_execution": False, **data}
    mode = data.get("python_mode", "isolated")
    base = data.get("python_base_executable", "") if mode == "isolated" else ""
    executable = data.get("python_executable", "") if mode == "global" else ""
    return "\n".join(["schema_version = 2", "", "[shikigami]", f"identity = {json.dumps(data['shikigami_identity'], ensure_ascii=False)}", f"installed = {str(bool(data['shikigami_installed'])).lower()}", "", "[python]", f"mode = {json.dumps(mode)}", f"base_python = {json.dumps(base)}", f"executable = {json.dumps(executable)}", "", "[codex]", *[f"{key} = {json.dumps(data[key], ensure_ascii=False)}" for key in codex_keys]]) + "\n"


def replace_block(text: str, begin: str, end: str, block: str) -> str:
    """Publica as chaves globais antes das tabelas TOML já existentes."""
    marker_pattern = rf"(?m)^({re.escape(begin)}|{re.escape(end)})[ \t]*(?:\n|$)"
    markers = []
    for marker in re.finditer(marker_pattern, text):
        try:
            tomllib.loads(text[:marker.start()])
        except tomllib.TOMLDecodeError:
            continue
        markers.append(marker)
    if markers:
        if [marker.group(1) for marker in markers] != [begin, end]:
            raise ValueError("Os marcadores do bloco gerenciado do Codex estão incompletos.")
        first, last = markers
        text = text[:first.start()] + text[last.end():]
    for candidate in re.finditer(r"(?m)^[ \t]*\[", text):
        try:
            tomllib.loads(text[:candidate.start()])
        except tomllib.TOMLDecodeError:
            continue
        parts = (text[:candidate.start()].rstrip(), block, text[candidate.start():].rstrip())
        return "\n\n".join(part for part in parts if part) + "\n"
    return "\n\n".join(part for part in (text.rstrip(), block) if part) + "\n"


def render_codex_system(data: dict[str, object]) -> str:
    lines = [SYSTEM_BEGIN, "# Gerado por setupOnmyoji.py."]
    # O Onmyōji gerencia a atualização no prefixo local da identidade dedicada.
    # O CLI não pode tentar instalar no prefixo global do npm durante uma sessão.
    lines.append("check_for_update_on_startup = false")
    for key in ("model", "model_reasoning_effort", "approval_policy", "sandbox_mode"):
        if key != "model_reasoning_effort" or data[key]:
            lines.append(f"{key} = {json.dumps(data[key], ensure_ascii=False)}")
    if data.get("service_tier"):
        lines.append(f"service_tier = {json.dumps(data['service_tier'], ensure_ascii=False)}")
    lines.extend(["", "[sandbox_workspace_write]", f"writable_roots = {json.dumps(data['additional_writable_directories'], ensure_ascii=False)}"])
    lines.append(SYSTEM_END)
    return "\n".join(lines)


def prepare_codex_home(root: Path) -> Path:
    """Cria o home do Codex e recupera o TOML gerenciado se ele estiver ausente."""
    home = codex_home(root)
    home.mkdir(parents=True, exist_ok=True)
    config = config_path(root)
    if not config.exists() and system_path(root).is_file():
        with McpReconciliation(root).configuration_update():
            if not config.exists():
                content = replace_block("", SYSTEM_BEGIN, SYSTEM_END, render_codex_system(load_system(root)))
                write_instance_text(root, config, content)
    return home


def codex_setup_environment(root: Path) -> dict[str, str]:
    """Prepara diagnóstico e login para usar o mesmo home da execução normal."""
    home = str(prepare_codex_home(root))
    return {**os.environ, "CODEX_HOME": home, "CODEX_SQLITE_HOME": home, "ONMYOJI_ROOT": str(root.resolve())}


def workspace_directory(data: dict[str, object]) -> Path | None:
    """Retorna a pasta de trabalho resolvida, quando ela foi configurada."""
    project = str(data["project_directory"]).strip()
    return Path(project).expanduser().resolve() if project else None


def resolve_writable_directory(data: dict[str, object], directory: str) -> Path | None:
    """Resolve uma raiz extra relativa à pasta de trabalho, sem alterar o texto salvo."""
    path = Path(directory).expanduser()
    if path.is_absolute():
        return path.resolve()
    workspace = workspace_directory(data)
    return (workspace / path).resolve() if workspace else None


def writable_directory_relation(root: Path, data: dict[str, object], candidate: Path, directories: list[str]) -> tuple[bool, str]:
    """Impede raízes que concederiam escrita à instância ou ao workspace por herança."""
    root = root.resolve()
    workspace = workspace_directory(data)
    protected = [("a instância do Onmyōji", root), ("o CODEX_HOME", codex_home(root))]
    if workspace:
        protected.append(("pasta de trabalho", workspace))
    for label, protected_path in protected:
        if candidate == protected_path or protected_path.is_relative_to(candidate):
            return False, f"O diretório inclui {label} ou um de seus diretórios anteriores e não pode ser liberado para escrita adicional."
    for directory in directories:
        existing = resolve_writable_directory(data, directory)
        if not existing:
            continue
        if candidate == existing:
            return False, f"Esse diretório já está configurado como {directory}."
        if candidate.is_relative_to(existing):
            return False, f"Esse diretório já está coberto pela raiz configurada {directory}."
        if existing.is_relative_to(candidate):
            return True, f"A nova raiz também abrange {directory}; ela amplia a área de escrita já configurada."
    return True, ""


def validate_system(data: dict[str, object], require_ready: bool = False, root: Path | None = None) -> tuple[bool, str]:
    if not isinstance(data.get("shikigami_identity"), str): return False, "Nome do Shikigami inválido."
    if not isinstance(data.get("shikigami_installed"), bool): return False, "Estado de instalação do Shikigami inválido."
    if data["shikigami_installed"] and not str(data["shikigami_identity"]).strip(): return False, "Informe o nome do Shikigami antes de concluir a instalação."
    if not isinstance(data.get("model"), str) or not data["model"].strip(): return False, "Informe um modelo do Codex."
    if not isinstance(data.get("model_reasoning_effort"), str) or data["model_reasoning_effort"] and not data["model_reasoning_effort"].strip(): return False, "Esforço de raciocínio do Codex inválido."
    if not valid_service_tier(data.get("service_tier", "")): return False, "Velocidade do Codex inválida."
    if data.get("model_reasoning_summary", "none") not in WEB_REASONING_SUMMARIES:
        return False, "Resumo de raciocínio inválido."
    if any(type(data.get(key, False)) is not bool for key in ("show_comments", "show_execution")):
        return False, "Preferências do Log do Trabalho inválidas."
    if data["sandbox_mode"] not in SANDBOXES: return False, "Modo de sandbox inválido."
    if data["approval_policy"] not in APPROVALS: return False, "Política de aprovação inválida."
    executable = str(data["executable"])
    if not executable: return False, "Configure o executável do Codex-CLI."
    if not (Path(executable).is_file() or shutil.which(executable)): return False, f"Executável Codex não encontrado: {executable}."
    project = str(data["project_directory"])
    if project and not Path(project).is_dir(): return False, f"Pasta de projeto não encontrada: {project}."
    directories = data["additional_writable_directories"]
    if not isinstance(directories, list) or not all(isinstance(directory, str) for directory in directories): return False, "Lista de diretórios adicionais inválida."
    normalized: list[str] = []
    for directory in directories:
        resolved = resolve_writable_directory(data, directory)
        if not resolved: return False, f"Defina a pasta do projeto antes de usar um diretório adicional relativo: {directory}."
        normalized.append(str(resolved))
        if not resolved.is_dir(): return False, f"Diretório adicional não encontrado: {directory}."
        if root:
            allowed, message = writable_directory_relation(root, data, resolved, [value for value in directories if value != directory])
            if not allowed: return False, message
    if len(normalized) != len(set(normalized)): return False, "A lista de diretórios adicionais contém caminhos repetidos."
    if require_ready and not project: return False, "Defina a pasta do projeto antes de executar o Codex."
    if require_ready and root:
        selected, selection_message = validate_codex_selection(root, data)
        if not selected: return False, selection_message
    return True, "Configuração do Codex-CLI válida." if project else "Configuração salva; defina a pasta do projeto antes de executar o Codex."


def save_system(root: Path, data: dict[str, object], validate: bool = True) -> tuple[bool, str]:
    valid, message = validate_system(data, root=root)
    if validate and not valid: return False, message
    system, codex = system_path(root), config_path(root)
    try:
        with McpReconciliation(root).configuration_update() as mark_pending:
            old_codex = codex.read_text(encoding="utf-8") if codex.exists() else None
            system_content = render_system(data)
            codex_content = replace_block(old_codex or "", SYSTEM_BEGIN, SYSTEM_END, render_codex_system(data))
            tomllib.loads(system_content)
            tomllib.loads(codex_content)
            write_instance_text(root, codex, codex_content)
            try:
                mark_pending()
                write_instance_text(root, system, system_content)
            except (OSError, McpReconciliationError):
                if old_codex is None:
                    codex.unlink(missing_ok=True)
                else:
                    write_instance_text(root, codex, old_codex)
                raise
    except ValueError as error:
        return False, f"Não foi possível validar os arquivos de configuração: {error}"
    except (OSError, McpReconciliationError) as error:
        return False, f"Falha ao salvar; alteração desfeita: {error}"
    return True, message if valid else "Configuração inicial salva."


def ensure_shikigami_configuration(root: Path) -> tuple[dict[str, object] | None, str]:
    """Inicializa a seção local do Shikigami sem alterar artefatos antigos."""
    data = load_system(root)
    path = system_path(root)
    try: raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except tomllib.TOMLDecodeError: raw = {}
    section = raw.get("shikigami", {}) if isinstance(raw, dict) else {}
    needs_save = not isinstance(section, dict) or not isinstance(section.get("identity"), str) or not isinstance(section.get("installed"), bool) or not isinstance(raw.get("python") if isinstance(raw, dict) else None, dict)
    if needs_save:
        ok, message = save_system(root, data, validate=False)
        if not ok: return None, message
    return data, "Configuração inicial pronta."


def validate_setup_python(executable: Path, isolated: bool) -> tuple[bool, str, bool]:
    """Valida versão e, quando necessário, a capacidade de criar ambientes venv."""
    try:
        version = subprocess.run([str(executable), "-I", "-B", "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}'); assert sys.version_info >= (3, 11)"], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"Não foi possível validar o Python: {error}", False
    if version.returncode != 0:
        return False, diagnostic_detail(version) or "O interpretador precisa ser Python 3.11 ou superior.", False
    label = (version.stdout or "").strip()
    if not isolated:
        return True, f"Python {label} validado.", False
    try:
        venv = subprocess.run([str(executable), "-I", "-B", "-c", "import venv; assert hasattr(venv, 'EnvBuilder')"], text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"Não foi possível validar o módulo venv: {error}", True
    if venv.returncode != 0:
        return False, diagnostic_detail(venv) or f"Python {label} não possui o módulo venv funcional.", True
    return True, f"Python {label} e módulo venv validados.", False


def enabled_ids(root: Path, skills: list[Skill] | None = None) -> set[str]:
    discovered = skills if skills is not None else discover(root)
    path = skill_state_path(root)
    if not path.exists(): return set()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return set()
    states = data.get("skills", {})
    if not isinstance(states, dict): return set()
    known = {skill.identifier for skill in discovered}
    return {identifier for identifier, state in states.items() if identifier in known and isinstance(state, dict) and state.get("enabled") is True}


def render_skill_state(identifiers: set[str], skills: list[Skill]) -> str:
    """Gera o estado local de publicação das skills próprias do Shikigami."""
    lines = ["schema_version = 1", ""]
    for skill in sorted(skills, key=lambda item: item.identifier):
        lines.extend([f"[skills.{json.dumps(skill.identifier, ensure_ascii=False)}]", f"enabled = {'true' if skill.identifier in identifiers else 'false'}", 'mode = "managed_copy"', f"source = {json.dumps(skill.source.name, ensure_ascii=False)}", ""])
    return "\n".join(lines)


def conflicting_skill_ids(skills: list[Skill]) -> set[str]:
    """IDs devem ser únicos no estado local de publicação."""
    identifiers = [skill.identifier for skill in skills]
    return {identifier for identifier in identifiers if identifiers.count(identifier) > 1}


def is_skill_enabled(root: Path, skill: Skill, skills: list[Skill] | None = None) -> bool:
    return skill.identifier in enabled_ids(root, skills)


def _save_enabled(root: Path, identifiers: set[str], skills: list[Skill]) -> tuple[bool, str]:
    from .skill_editor import SkillEditorError, read_file_bytes, resolve_entry, write_atomic

    conflicts = identifiers & conflicting_skill_ids(skills)
    if conflicts: return False, f"IDs de skills do Shikigami em conflito: {', '.join(sorted(conflicts))}. Renomeie uma delas antes de habilitá-la."
    known = {skill.identifier for skill in skills}
    unknown = identifiers - known
    if unknown: return False, f"Skills não encontradas: {', '.join(sorted(unknown))}."
    root = root.resolve(strict=True)
    try:
        content = render_skill_state(identifiers, skills)
        tomllib.loads(content)
        for directory in ('configs', 'configs/shikigami'):
            resolve_entry(root, directory, must_exist=False).mkdir(exist_ok=True)
        path = resolve_entry(root, SHIKIGAMI_SKILLS_STATE, must_exist=False)
        previous = read_file_bytes(path) if path.exists() else None
        write_atomic(root, path, content.encode('utf-8'), previous=previous)
    except (OSError, SkillEditorError, tomllib.TOMLDecodeError) as error:
        return False, f"Não foi possível salvar o estado das skills: {error}"
    return True, "Estado das skills atualizado."


def save_enabled(root: Path, identifiers: set[str], skills: list[Skill]) -> tuple[bool, str]:
    from .skill_editor import SkillEditorError, skill_editor_lock

    try:
        with skill_editor_lock(root):
            return _save_enabled(root, identifiers, skills)
    except (OSError, SkillEditorError) as error:
        return False, f"Não foi possível salvar o estado das skills: {error}"


def change_skill_publication(root: Path, identifier: str, enabled: bool, skills: list[Skill]) -> tuple[bool, str]:
    """Aplica a escolha do terminal sobre o catálogo lido dentro da trava da Web UI."""
    from .skill_editor import SkillEditorError, skill_editor_lock

    try:
        with skill_editor_lock(root):
            state = _skill_state_status(root)
            if state is not None and not state[0]:
                return state
            if state is not None:
                records = tomllib.loads(skill_state_path(root).read_text(encoding="utf-8")).get("skills", {})
                added = records.keys() - {skill.identifier for skill in skills}
                # O menu pode ter sido aberto antes de o painel criar uma skill sem script.
                if added:
                    discovered = [skill for skill in discover(root, describe_scripts=False)
                                  if skill.identifier in added
                                  and records[skill.identifier].get("source", skill.identifier) == skill.source.name]
                    skills = [*skills, *discovered]
            identifiers = enabled_ids(root, skills)
            (identifiers.add if enabled else identifiers.discard)(identifier)
            return _save_enabled(root, identifiers, skills)
    except (OSError, SkillEditorError) as error:
        return False, f"Não foi possível salvar o estado das skills: {error}"


def _skill_state_status(root: Path) -> tuple[bool, str] | None:
    if skill_state_path(root).exists():
        try:
            data = tomllib.loads(skill_state_path(root).read_text(encoding="utf-8"))
            records = data.get("skills", {})
            if data.get("schema_version") != 1 or not isinstance(records, dict): raise ValueError("estrutura inválida")
            for identifier, state in records.items():
                if not isinstance(identifier, str) or not isinstance(state, dict) or type(state.get("enabled")) is not bool or state.get("mode") != "managed_copy" or not isinstance(state.get("source", identifier), str): raise ValueError("registro inválido")
        except (OSError, tomllib.TOMLDecodeError, ValueError) as error: return False, f"O estado das skills é inválido: {error}"
        return True, "Estado das skills válido."
    return None


def ensure_skill_state(root: Path, skills: list[Skill]) -> tuple[bool, str]:
    from .skill_editor import SkillEditorError, skill_editor_lock

    try:
        with skill_editor_lock(root):
            status = _skill_state_status(root)
            return status if status is not None else _save_enabled(root, set(), skills)
    except (OSError, SkillEditorError) as error:
        return False, f"Não foi possível ler o estado das skills: {error}"


def codex_model_catalog(root: Path, data: dict[str, object], *, configurable_only: bool = True) -> tuple[list[dict[str, object]] | None, str]:
    """Retorna o catálogo atual somente depois de validar executável e autenticação."""
    logged_in, login_detail = validate_codex_login(root, data)
    if not logged_in:
        return None, login_detail
    return fetch_codex_model_catalog(root, str(data["executable"]), configurable_only=configurable_only)


class InitialSetupError(Exception):
    """Uma falha da instalação inicial identificada por um código estável."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@contextmanager
def initial_installation_lock(root: Path, *, filename: str = "setup-initial.lock") -> Iterator[None]:
    """Serializa a preparação e a conclusão entre processos de setup."""
    path = root / "tmp" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise InitialSetupError("setup_busy", "Outra configuração está em andamento. Tente novamente.") from error
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def initial_revision(root: Path) -> str:
    """Identifica a revisão das configurações que a conclusão usa ou grava."""
    digest = hashlib.sha256()
    for path in (system_path(root), config_path(root), execution_profile_path(root), skill_state_path(root)):
        try:
            content = path.read_bytes()
            digest.update(b"\1" + len(content).to_bytes(8, "big"))
            digest.update(content)
        except FileNotFoundError:
            digest.update(b"\0")
    return digest.hexdigest()


def require_initial_revision(root: Path, revision: str) -> None:
    if load_system(root)["shikigami_installed"]:
        raise InitialSetupError("already_installed", "A instalação já foi concluída.")
    if initial_revision(root) != revision:
        raise InitialSetupError("setup_changed", "A configuração mudou. Reabra a instalação para revisar os valores atuais.")


def complete_initial_installation(
    root: Path,
    revision: str,
    data: dict[str, object],
    discover_skills: Callable[[Path], list[Skill]],
    execution_profile: dict[str, object] | None = None,
) -> dict[str, object]:
    """Prepara o catálogo de skills e publica a configuração inicial validada."""
    with initial_installation_lock(root):
        require_initial_revision(root, revision)
        candidate = {**data, "shikigami_installed": True}
        valid, message = validate_system(candidate, root=root)
        if not valid:
            raise InitialSetupError("invalid_configuration", message)
        migrated, message = verify_state_layout(root)
        if not migrated:
            raise InitialSetupError("state_migration_failed", message)
        ready, message = ensure_skill_state(root, discover_skills(root))
        if not ready:
            raise InitialSetupError("skill_state_failed", message)
        profile = execution_profile_path(root)
        old_profile = profile.read_text(encoding="utf-8") if execution_profile is not None and profile.exists() else None
        try:
            if execution_profile is not None:
                save_execution_profile(root, execution_profile)
            saved, message = save_system(root, candidate)
            if not saved:
                raise InitialSetupError("system_configuration_failed", message)
        except (InitialSetupError, OSError):
            if execution_profile is not None:
                if old_profile is None:
                    profile.unlink(missing_ok=True)
                else:
                    write_instance_text(root, profile, old_profile)
            raise
        return candidate


def current_execution_profile(data: dict[str, object], account: str) -> dict[str, object]:
    """Registra o usuário que executará a instância Linux sem delegação."""
    return {
        "mode": "current", "identity": data["shikigami_identity"], "account": account,
        "home": str(Path.home()), "workspace": data["project_directory"], "installer_user": account,
        "installer_access": True, "validated": True,
    }


def current_account() -> str:
    """Identifica a conta efetiva dos comandos locais, inclusive em execução delegada."""
    if os.name == "posix":
        import pwd
        try:
            return pwd.getpwuid(os.geteuid()).pw_name
        except KeyError:
            pass
    return getpass.getuser()


def web_setup_state(root: Path) -> tuple[str, str, dict[str, object], str]:
    """Retorna o estado publicável e a pendência operacional da instalação local."""
    with initial_installation_lock(root):
        revision = initial_revision(root)
        data = load_system(root)
        if data["shikigami_installed"]:
            return "installed", revision, data, ""
        if os.name != "nt":
            profile = load_execution_profile(root)
            if profile.get("mode") == "dedicated":
                return "terminal_required", revision, data, "A identidade Linux dedicada deve ser concluída pelo setup no console."
            if execution_profile_path(root).exists() and profile.get("account") != current_account():
                return "terminal_required", revision, data, "Abra o setup no console com a conta que iniciou a instalação."
        project = workspace_directory(data)
        if not data["shikigami_identity"] or project is None or not project.is_dir() or not os.access(project, os.R_OK | os.W_OK | os.X_OK):
            return "terminal_required", revision, data, "Defina a identidade e uma pasta de trabalho acessível pelo setup no console."
        try:
            existing = tomllib.loads(system_path(root).read_text(encoding="utf-8"))
        except (FileNotFoundError, tomllib.TOMLDecodeError):
            existing = {}
        template = tomllib.loads(render_system(default_system()))
        if existing.get("schema_version") not in {1, 2} or any(
            key not in template or isinstance(value, dict) and (
                not isinstance(template[key], dict) or value.keys() - template[key].keys()
            ) for key, value in existing.items()
        ):
            return "terminal_required", revision, data, "A configuração existente exige revisão pelo setup no console."
        if not skill_state_path(root).is_file() and any((root / INSTANCE_SKILLS_DIRECTORY).glob("*/setupSkill.py")):
            return "terminal_required", revision, data, "Use o setup no console para inicializar o catálogo das skills com configuração própria."
        return "pending", revision, data, ""

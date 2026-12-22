"""Cria uma instância local de Shikigami a partir do upstream Onmyōji."""
from __future__ import annotations

import re
import os
import json
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Callable

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_UPSTREAM_URL = "https://github.com/rodrigogml/Onmyoji.git"
TEMPLATE_DIRECTORY = Path("shikigami-template")
SETUP_WEB_CONTINUE_CONSOLE = 10
PROTECTED_FILES = ("README.md", "AGENTS.md", ".gitignore", "instructions.md", "environment.toml")
UPSTREAM_SETUP_FILES = (
    "setupOnmyoji.py", "setupInitial.py", "bootstrapShikigami.py",
    "onmyoji-daemon/setupDaemon.py", "onmyoji-daemon/setupMcp.py",
    "webui/start_setup.py", "webui/setup_router.php", "webui/public/setup.php",
    "webui/php_linux.py", "webui/php_windows.py",
    "webui/start.py", "webui/start.ps1", "webui/panel_router.php", "webui/src/auth.php",
)
WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{number}" for number in range(1, 10)), *(f"LPT{number}" for number in range(1, 10))}
TEXT_LOGO = """⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢰⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⡀⣚⡀⣀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣀⣤⣴⡶⠿⠍⠛⠓⣸⡀⠛⠻⠽⠷⣶⣤⣀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣀⣴⡾⠛⠉⠰⡆⡠⠤⣴⠋⣹⡉⢳⡤⠄⡀⡆⠉⠙⠻⣶⣄⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⣠⣾⠿⠹⡀⠀⠀⠀⠀⠀⠀⠻⣜⣋⣛⡼⠃⠀⠀⠀⠀⠀⠀⡥⠙⢿⣦⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⡀⠀⢀⣞⠝⠁⠀⠀⠙⢦⠀⢀⣠⡴⠶⠚⢊⣿⣇⠚⠲⠦⣤⡀⠀⣠⠎⠀⠀⠀⠙⣷⣄⠀⢀⡀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⡗⢤⣿⠏⠐⠑⠀⠀⠀⢀⡻⠊⠁⠀⠀⠀⣾⣿⣿⡄⠀⠀⠀⠙⠺⣇⠀⠀⠀⠒⠁⠈⢿⣆⣐⡆⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⣇⡿⢯⠖⠋⡛⢦⡀⣰⠏⠀⠀⣠⡶⡛⣼⡿⠻⢿⣿⣈⡳⣦⠀⠀⠘⢷⡀⣰⠚⣛⠓⣌⠿⣆⡇⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠈⣿⢹⠹⣜⠾⠛⣱⠧⣭⣤⣬⣭⣭⣭⣵⣿⣥⠤⢤⣭⣧⣭⣬⣥⣭⣬⣬⡥⢧⡚⠛⢓⡼⢹⢻⡧⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⣤⢿⣘⣀⣈⠉⠉⠁⣷⠈⠛⢿⣯⣍⢉⣿⠃⠊⠉⢻⣶⣡⣌⢈⣿⣿⠟⠉⢸⡄⠉⠉⢉⣀⣸⣸⢳⡀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⣿⡼⠀⠀⠀⠀⠀⣿⠀⠀⠀⣭⡻⣿⣯⡳⡀⢈⣸⡿⣹⣿⡝⣫⡆⠀⠀⣸⠇⠀⠀⠀⠀⢸⢸⠎⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⣽⣧⠀⢩⠀⠀⠀⠸⣇⠀⠀⠐⣹⣿⠙⠻⣊⣭⡿⠞⠉⢹⣿⡑⠀⠀⢠⡟⠀⠀⠀⢨⠀⢼⣿⡌⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⡧⢿⣆⢸⠀⡀⠀⠀⠘⢧⡀⢰⣿⣿⣴⡾⠟⢯⢞⠿⣷⣤⣿⣧⢀⣰⠟⠀⠀⢀⡀⢸⣄⣿⠃⡇⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠧⠈⢿⣾⠊⠁⠢⣀⡴⠒⠲⢿⠿⢋⠁⠀⠀⢸⠀⠀⠈⢙⠻⣿⠶⢓⠶⣄⠠⠂⠉⣺⣿⠃⠠⠅⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠁⠀⠀⠻⣷⣄⢁⣿⢸⣷⣿⣌⡇⠉⠛⠓⠖⢾⠶⠒⠛⠉⠁⣏⢾⣿⣷⢸⠆⢁⣴⡿⠁⠀⠈⠁⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠻⣿⣍⡓⠶⠖⠋⠄⠀⠀⠀⢀⢸⢀⠀⠀⠀⠀⡌⠲⠶⠖⣫⣴⠿⠋⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠙⠫⣗⣦⣌⣀⠀⠀⠀⢸⢸⢸⠂⠀⠀⢀⣉⣤⣶⠽⠛⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⢀⣤⣶⣦⣤⣄⣀⠀⠀⠀⠀⠀⠀⠀⠈⠙⠓⠺⠯⠥⠄⢸⠠⠬⠭⠿⠒⠋⠉⠀⠀⠀⠀⠀⠀⠀⠀⢀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⣤⣾⣿⠿⠛⠻⠛⠻⣿⣷⡄⡀⢀⣀⠀⠀⠀⣠⡄⠀⣠⣄⠀⢹⠁⢠⣤⠀⣤⣤⠄⠀⢠⣤⠀⠀⡋⠭⣭⣍⡃⠀⢠⣤⡄⠀⢤⣤⠄⠀
⠀⣾⣿⡿⠃⠀⠀⡀⠀⠀⠘⣿⣿⡄⣸⣿⣷⣄⠀⢸⠀⠀⢸⢿⣆⠀⣠⢿⣷⠀⠈⠻⣧⣠⠎⠀⣴⠃⠀⠀⠀⠙⣿⡆⠠⣿⡇⠀⢸⣿⠀⠀
⠀⢿⣿⣧⡀⠀⠸⠿⠃⠀⢀⣿⣿⠇⢸⠃⠈⠻⣷⣽⠀⠀⣾⠊⢿⣿⠋⢻⣿⠀⠀⠀⣿⡇⠀⠀⣿⡄⠀⠀⠀⠀⣸⠇⠰⣿⡇⠀⢸⣿⠀⠀
⠀⠈⠻⢿⣷⣀⣀⠀⠀⣠⣾⣿⠏⠀⠾⠦⠀⠀⠈⢿⠀⠰⠿⠄⠈⠃⠀⠼⠿⠆⠀⠀⣿⠧⠀⠀⠈⠻⠷⠤⠤⠒⠁⠀⢠⣿⠁⠀⠼⠿⠄⠀
⠀⠀⠀⠀⠉⠉⣉⣥⣾⡿⠟⣁⣀⣀⣀⣀⣀⣀⣀⣀⣀⡀⣀⠀⠀⠀⠀⠀⢀⡀⣀⣈⣀⣀⣀⣀⣀⣀⣀⣀⣀⣀⠀⠔⠋⠁⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠨⠙⠛⠋⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠀⠀⠀⠀⠀⠈⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀"""


class BootstrapError(RuntimeError):
    """Indica que não foi possível criar uma instância com segurança."""


class Ui:
    """Camada visual compartilhada com o setup, sem dependências externas."""
    enabled = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    reset = "\x1b[0m"; bold = "\x1b[1m"
    violet = "\x1b[38;5;141m"; cyan = "\x1b[38;5;80m"; green = "\x1b[38;5;78m"; red = "\x1b[38;5;203m"; slate = "\x1b[38;5;245m"

    @classmethod
    def text(cls, value: str, *styles: str) -> str:
        return "".join(styles) + value + cls.reset if cls.enabled and styles else value


def terminal_width() -> int:
    """Retorna a largura visual compartilhada com os cabeçalhos do setup."""
    return max(56, min(shutil.get_terminal_size((78, 24)).columns, 96))


def opening_logo() -> None:
    """Exibe o logo textual centralizado sem redimensionar suas linhas."""
    width = terminal_width()
    for line in TEXT_LOGO.splitlines():
        print(line.center(width))


def identifier_for(name: str) -> str:
    """Normaliza o nome exibido em um identificador seguro para diretórios."""
    normalized = unicodedata.normalize("NFKD", name.strip())
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii").lower()
    identifier = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    if not identifier or identifier in {".", ".."} or identifier.upper() in WINDOWS_RESERVED_NAMES:
        raise BootstrapError("Informe um nome de Shikigami válido.")
    return identifier


def directory_component_for(name: str) -> str:
    """Preserva o nome informado para a pasta, normalizando apenas espaços."""
    component = "-".join(name.strip().split())
    if not component or "/" in component or "\\" in component or component.rstrip(". ").upper() in WINDOWS_RESERVED_NAMES:
        raise BootstrapError("Informe um nome de Shikigami válido.")
    return component


def directory_name_for(value: str, label: str) -> str:
    """Aceita somente o nome de uma pasta filha da base selecionada."""
    name = value.strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name or Path(name).name != name or name.rstrip(". ").upper() in WINDOWS_RESERVED_NAMES:
        raise BootstrapError(f"{label} deve conter somente o nome de uma pasta válida.")
    return name


def git(arguments: list[str], *, cwd: Path | None = None, capture: bool = False, allow_failure: bool = False) -> subprocess.CompletedProcess[str]:
    """Executa Git sem depender de um shell e converte falhas em erro orientativo."""
    try:
        completed = subprocess.run(["git", *arguments], cwd=str(cwd) if cwd else None, text=True, encoding="utf-8", errors="replace", capture_output=capture, check=False)
    except OSError as error:
        raise BootstrapError("Git não está disponível. Instale o Git e execute novamente.") from error
    if completed.returncode and not allow_failure:
        detail = (completed.stderr or completed.stdout or "falha sem detalhes").strip()
        raise BootstrapError(f"Git não concluiu {' '.join(arguments)}: {detail}")
    return completed


def require_new_directory(path: Path, label: str) -> None:
    """Impede que a instalação sobrescreva diretórios existentes ou caminhos inválidos."""
    if path.exists():
        raise BootstrapError(f"{label} já existe: {path}")
    if not path.parent.is_dir():
        raise BootstrapError(f"A pasta pai de {label} não existe: {path.parent}")


def remote_is_empty(remote_url: str) -> bool:
    """Confirma que o origin informado não contém branches ou tags."""
    completed = git(["ls-remote", "--heads", "--tags", remote_url], capture=True)
    return not completed.stdout.strip()


def copy_template(template: Path, destination: Path, replacements: dict[str, str]) -> None:
    """Projeta os arquivos básicos da instância preservando a estrutura do template."""
    if not template.is_dir():
        raise BootstrapError(f"Template da instância não foi encontrado: {template}")
    for source in sorted(template.rglob("*")):
        if source.is_symlink():
            raise BootstrapError(f"O template não pode conter links simbólicos: {source}")
        relative = source.relative_to(template)
        target = destination / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        content = source.read_text(encoding="utf-8")
        for placeholder, value in replacements.items():
            content = content.replace(placeholder, value)
        target.parent.mkdir(parents=True, exist_ok=True)
        newline = "\n" if target.suffix.lower() == ".toml" else None
        target.write_text(content, encoding="utf-8", newline=newline)


def configure_merge_protection(repository: Path) -> None:
    """Preserva a identidade local e mantém os scripts de setup sob o upstream."""
    driver = f'"{sys.executable}" -c "import sys; sys.exit(0)"'
    upstream_driver = f'"{sys.executable}" -c "import shutil, sys; shutil.copyfile(sys.argv[2], sys.argv[1])" %A %B'
    git(["config", "merge.shikigami-local.name", "Preserva arquivos locais do Shikigami"], cwd=repository)
    git(["config", "merge.shikigami-local.driver", driver], cwd=repository)
    git(["config", "merge.shikigami-upstream.name", "Prioriza scripts de setup do Onmyōji"], cwd=repository)
    git(["config", "merge.shikigami-upstream.driver", upstream_driver], cwd=repository)
    attributes = repository / ".git" / "info" / "attributes"
    attributes.parent.mkdir(parents=True, exist_ok=True)
    marker = "# Arquivos de identidade preservados pelo bootstrap do Shikigami."
    upstream_marker = "# Scripts de setup recebem a versão do upstream em conflitos."
    existing = attributes.read_text(encoding="utf-8") if attributes.exists() else ""
    generated = {marker, upstream_marker, *(f"{path} merge=shikigami-local" for path in PROTECTED_FILES), *(f"{path} merge=shikigami-upstream" for path in UPSTREAM_SETUP_FILES)}
    retained = [line for line in existing.splitlines() if line not in generated]
    retained.extend([marker, *(f"{path} merge=shikigami-local" for path in PROTECTED_FILES), upstream_marker, *(f"{path} merge=shikigami-upstream" for path in UPSTREAM_SETUP_FILES)])
    attributes.write_text("\n".join(retained).strip() + "\n", encoding="utf-8")
    hook = repository / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.exists() and "onmyoji-setup-guard" not in hook.read_text(encoding="utf-8"):
        raise BootstrapError("Já existe um hook pre-commit; configure a proteção dos scripts de setup manualmente.")
    guarded = "\n".join(UPSTREAM_SETUP_FILES)
    hook.write_text("#!/bin/sh\n# onmyoji-setup-guard\nwhile IFS= read -r path\ndo\n    if git diff --cached --quiet -- \"$path\"; then continue; fi\n    echo \"Erro: $path pertence ao Onmyōji e não pode ser incluído em um commit do Shikigami.\" >&2\n    exit 1\ndone <<'ONMYOJI_SETUP_FILES'\n" + guarded + "\nONMYOJI_SETUP_FILES\n", encoding="utf-8", newline="\n")
    hook.chmod(hook.stat().st_mode | 0o111)


def configure_identity(repository: Path, ask: Callable[[str], str]) -> None:
    """Garante identidade Git local para o commit inicial da instância."""
    for field, label in (("user.name", "Nome do autor Git"), ("user.email", "E-mail do autor Git")):
        current = git(["config", "--get", field], cwd=repository, capture=True, allow_failure=True).stdout.strip()
        if current:
            continue
        value = ask(f"{label}: ").strip()
        if not value:
            raise BootstrapError(f"{label} é obrigatório para registrar a instância.")
        git(["config", field, value], cwd=repository)


def write_initial_configuration(repository: Path, name: str, workspace_directory: Path) -> None:
    """Registra a identidade e o workspace para retomar a configuração nos dois canais."""
    path = repository / "configs" / "onmyoji-system.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    identity = json.dumps(name, ensure_ascii=False)
    workspace = json.dumps(str(workspace_directory.resolve()), ensure_ascii=False)
    content = f"schema_version = 1\n\n[shikigami]\nidentity = {identity}\ninstalled = false\n\n[codex]\nproject_directory = {workspace}\n"
    path.write_text(content, encoding="utf-8", newline="\n")


def require_prerequisites() -> None:
    """Confirma o Python inicial e o Git antes de criar os diretórios."""
    if sys.version_info < (3, 11):
        raise BootstrapError("Use Python 3.11 ou superior para criar e configurar a instância.")
    git(["--version"], capture=True)


def create_instance(name: str, instance_directory: Path, workspace_directory: Path, upstream_url: str, origin_url: str | None, ask: Callable[[str], str]) -> None:
    """Clona a base, aplica a identidade inicial e opcionalmente publica no origin vazio."""
    require_prerequisites()
    if os.path.normcase(str(instance_directory.resolve())) == os.path.normcase(str(workspace_directory.resolve())):
        raise BootstrapError("A pasta da instância e a pasta de trabalho precisam ser diferentes.")
    require_new_directory(instance_directory, "A pasta da instância")
    require_new_directory(workspace_directory, "A pasta de trabalho")
    if origin_url and not remote_is_empty(origin_url):
        raise BootstrapError("O repositório origin já contém conteúdo. Configure essa migração manualmente para tratar conflitos.")
    git(["clone", "--origin", "upstream", "--branch", "main", upstream_url, str(instance_directory)])
    workspace_directory.mkdir()
    copy_template(instance_directory / TEMPLATE_DIRECTORY, instance_directory, {"{{SHIKIGAMI_NAME}}": name, "{{SHIKIGAMI_ID}}": identifier_for(name)})
    write_initial_configuration(instance_directory, name, workspace_directory)
    configure_identity(instance_directory, ask)
    configure_merge_protection(instance_directory)
    git(["add", "--", *PROTECTED_FILES], cwd=instance_directory)
    git(["commit", "-m", f"Cria a instância {name}"], cwd=instance_directory)
    if origin_url:
        git(["remote", "add", "origin", origin_url], cwd=instance_directory)
        git(["push", "-u", "origin", "main"], cwd=instance_directory)


def clear_screen() -> None:
    """Limpa a tela antes de transferir a instalação para o setup da instância."""
    os.system("cls" if os.name == "nt" else "clear")


def run_instance_setup(instance_directory: Path) -> int:
    """Inicia o setup recém-clonado usando o mesmo Python do instalador."""
    setup = instance_directory / "setupOnmyoji.py"
    if not setup.is_file():
        raise BootstrapError("O setup da instância não foi encontrado após o clone.")
    try:
        completed = subprocess.run([sys.executable, "-B", str(setup)], cwd=str(instance_directory), check=False)
    except OSError as error:
        raise BootstrapError("Não foi possível iniciar o setup da nova instância.") from error
    if completed.returncode:
        raise BootstrapError(f"O setup da nova instância terminou com código {completed.returncode}.")
    return 0


def run_web_setup(instance_directory: Path) -> int:
    """Delega a sessão local ao lançador que acompanha a base recém-clonada."""
    launcher = instance_directory / "webui" / "start_setup.py"
    if not launcher.is_file():
        raise BootstrapError("O assistente web não está disponível na base clonada.")
    try:
        return subprocess.run([sys.executable, "-B", str(launcher)], cwd=str(instance_directory), check=False).returncode
    except OSError as error:
        raise BootstrapError("Não foi possível iniciar o assistente web.") from error


def show_setup_resume(instance_directory: Path, output: Callable[[str], None]) -> None:
    """Exibe como retomar a configuração em uma instância já criada."""
    output(f"Para retomar, abra o terminal em {instance_directory} e execute:")
    output("  Web (padrão) — python -B webui/start_setup.py")
    output("  Console deprecado (somente instalação) — python -B setupOnmyoji.py")


def choose_setup(instance_directory: Path, ask: Callable[[str], str], output: Callable[[str], None]) -> int:
    """Oferece os dois assistentes após preparar a instância."""
    output(f"\nInstância criada em {instance_directory}.")
    while True:
        output("  1. Console deprecado (somente instalação)\n  2. Continuar no navegador (Web, padrão)\n  X. Configurar mais tarde")
        try:
            choice = ask(Ui.text("› Opção [2]: ", Ui.violet, Ui.bold)).strip().casefold() or "2"
        except (EOFError, KeyboardInterrupt):
            choice = "x"
        if choice == "x":
            show_setup_resume(instance_directory, output)
            return 0
        if choice == "1":
            clear_screen()
            try:
                return run_instance_setup(instance_directory)
            except BootstrapError:
                show_setup_resume(instance_directory, output)
                raise
        if choice == "2":
            try:
                web_status = run_web_setup(instance_directory)
                if web_status == 0:
                    return 0
                if web_status == SETUP_WEB_CONTINUE_CONSOLE:
                    output("Escolha 1 para continuar a instalação pelo console deprecado ou 2 para reabrir a Web.")
                    continue
            except KeyboardInterrupt:
                show_setup_resume(instance_directory, output)
                return 0
            except BootstrapError as error:
                output(str(error))
            output("O assistente Web foi encerrado com erro. Tente novamente ou use o console deprecado para concluir a instalação.")
            continue
        output("Escolha 1, 2 ou X.")


def prompt_path(message: str, default: Path, ask: Callable[[str], str]) -> Path:
    """Lê um caminho, usando o destino sugerido quando a resposta é vazia."""
    value = ask(Ui.text(f"› {message} [{default}]: ", Ui.violet, Ui.bold)).strip()
    return Path(value).expanduser().resolve() if value else default.resolve()


def prompt_directory_name(message: str, default: str, base: Path, ask: Callable[[str], str]) -> Path:
    """Lê o nome de uma pasta a ser criada diretamente na pasta-base."""
    value = ask(Ui.text(f"› {message} [{default}]: ", Ui.violet, Ui.bold)).strip() or default
    return base / directory_name_for(value, message)


def interactive(ask: Callable[[str], str] = input, output: Callable[[str], None] = print) -> int:
    """Conduz a criação interativa de uma instância de Shikigami."""
    if output is print:
        opening_logo()
        print("\n  " + Ui.text("ONMYŌJI / INSTALADOR DE SHIKIGAMI", Ui.bold, Ui.violet))
        print("  " + Ui.text("Cria uma instância, seu workspace e a identidade local", Ui.slate))
    else:
        output("ONMYŌJI / INSTALADOR DE SHIKIGAMI")
    try:
        name = ask(Ui.text("› Nome do Shikigami: ", Ui.violet, Ui.bold)).strip()
        identifier_for(name)
        directory_component = directory_component_for(name)
        base = prompt_path("Pasta base", Path.cwd(), ask)
        instance = prompt_directory_name("Nome da pasta da instância", f"Shikigami-{directory_component}", base, ask)
        workspace = prompt_directory_name("Nome da pasta de trabalho", f"Shikigami-{directory_component}-Work", base, ask)
        upstream = ask(Ui.text(f"› Repositório do Onmyōji [{DEFAULT_UPSTREAM_URL}]: ", Ui.violet, Ui.bold)).strip() or DEFAULT_UPSTREAM_URL
        origin = ask(Ui.text("› Repositório remoto próprio (vazio, opcional): ", Ui.violet, Ui.bold)).strip() or None
        output("\n  " + Ui.text("Instância:", Ui.cyan, Ui.bold) + f" {instance}\n  " + Ui.text("Workspace:", Ui.cyan, Ui.bold) + f" {workspace}\n  " + Ui.text("Upstream:", Ui.cyan, Ui.bold) + f"  {upstream}\n  " + Ui.text("Origin:", Ui.cyan, Ui.bold) + f"    {origin or '(não configurado)'}")
        if ask(Ui.text("› Confirmar criação? [s/N]: ", Ui.violet, Ui.bold)).strip().lower() not in {"s", "sim"}:
            output("\n  Instalação cancelada.")
            return 0
        try:
            create_instance(name, instance, workspace, upstream, origin, ask)
        except OSError as error:
            raise BootstrapError(f"Não foi possível preparar os arquivos da instância: {error}") from error
        return choose_setup(instance, ask, output)
    except BootstrapError as error:
        output("\n  " + Ui.text("!", Ui.red, Ui.bold) + f" {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(interactive())

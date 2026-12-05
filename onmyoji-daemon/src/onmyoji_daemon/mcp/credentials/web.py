"""Operações de perfis KeePass autorizadas pelo painel administrativo."""

from __future__ import annotations

import argparse
import copy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import Any

from ...instance import identity
from ..configuration import McpConfiguration, McpConfigurationError
from ..reconciliation import McpReconciliationError
from . import profile_operations as operations
from .keepass import CredentialError, KeePassCredentialResolver
from .profile_lock import vault_catalog_revision, vault_profile_lock


_NAME = re.compile(r"[A-Za-z0-9_-]+\Z")
_CLI_VERSION = re.compile(r"(?:KeePassXC(?:-CLI)?[ \t]+)?([0-9]{1,4}(?:\.[0-9]{1,4}){1,3})", re.IGNORECASE)
_CLI_OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*(?![\w-])")
_CLI_PROBE_TIMEOUT = 2
_VAULT_ACCESS_TIMEOUT = 2
_COMMON = {"name", "revision"}
_FIELDS = {
    "status": set(),
    "access_profiles": set(),
    "access_open": _COMMON,
    "access_diagnose": _COMMON,
    "create": _COMMON | {"mode", "database", "executable", "roots", "password", "password_confirmation", "confirm", "file_revision", "windows_target"},
    "update": _COMMON | {"database", "executable", "roots"},
    "auth": _COMMON | {"windows_target"},
    "password": _COMMON | {"password", "provider"},
    "test": _COMMON,
    "remove": _COMMON | {"confirm"},
}
_MAX_PAYLOAD = 32768


def _field(payload: dict, key: str, limit: int, *, required: bool = False) -> str:
    value = payload.get(key, "")
    if not isinstance(value, str) or len(value) > limit or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CredentialError("invalid_input", "Confira os campos do formulário KeePass.")
    if required and not value:
        raise CredentialError("invalid_input", "Preencha os campos obrigatórios do formulário KeePass.")
    return value


def _native_tools() -> dict[str, tuple[str, list[str]]]:
    """Resolve somente executáveis em diretórios absolutos definidos no host."""
    directories = [Path(value) for value in os.get_exec_path() if Path(value).is_absolute()]
    if os.name == "nt":
        directories.extend(Path(value) / "KeePassXC" for key in ("ProgramFiles", "ProgramFiles(x86)") if (value := os.environ.get(key)))
    candidates = {"native": ("KeePassXC CLI nativo", "keepassxc-cli.exe" if os.name == "nt" else "keepassxc-cli")}
    if os.name != "nt":
        candidates["flatpak"] = ("KeePassXC via Flatpak", "flatpak")
    choices = {}
    for key, (label, filename) in candidates.items():
        for directory in directories:
            executable = directory / filename
            if executable.is_file() and os.access(executable, os.X_OK):
                command = [str(executable)]
                if key == "flatpak":
                    command.extend(["run", "--command=keepassxc-cli", "org.keepassxc.KeePassXC"])
                    if not _flatpak_installed(executable):
                        break
                choices[key] = (label, command)
                break
    return choices


def _flatpak_installed(executable: Path) -> bool:
    try:
        result = subprocess.run([str(executable), "info", "org.keepassxc.KeePassXC"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _executable_label(command: list[str]) -> str:
    if Path(command[0]).name == "flatpak" and "org.keepassxc.KeePassXC" in command:
        return "KeePassXC via Flatpak"
    return Path(command[0]).name


def _executable_choices(data: dict) -> dict[str, tuple[str, list[str]]]:
    choices = _native_tools()
    commands = [command for _, command in choices.values()]
    for name, vault in sorted(data["vaults"].items()):
        command = vault.get("cli_command") if isinstance(vault, dict) else None
        if _NAME.fullmatch(name) and isinstance(command, list) and command and all(isinstance(arg, str) and arg for arg in command) and command not in commands:
            choices[f"configured:{name}"] = (f"{_executable_label(command)} · {name}", command)
            commands.append(command)
    return choices


def _probe_cli(command: list[str], *arguments: str) -> str:
    """Consulta somente metadados do executável, sem abrir o cofre."""
    try:
        completed = subprocess.run([*command, *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", timeout=_CLI_PROBE_TIMEOUT)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return completed.stdout if completed.returncode == 0 else ""


class KeePassWebProfiles:
    """Edita o catálogo da instância e encaminha segredos ao provedor do sistema."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.config = McpConfiguration(self.root)
        self.platform = "windows" if os.name == "nt" else "linux"
        self.internal = self.root / "configs" / "mcp" / "vaults"
        self.windows_prefix = f"{identity(self.root)}/MCP/KeePass/"

    def run(self, action: str, payload: dict) -> dict:
        """Executa ações conhecidas contra a revisão informada pelo operador."""
        if action not in _FIELDS or not isinstance(payload, dict) or payload.keys() - _FIELDS[action]:
            raise CredentialError("invalid_action", "Operação KeePass inválida.")
        if action == "status":
            return self.status()
        if action == "access_profiles":
            return self._access_profiles()
        name = _field(payload, "name", 1024, required=True)
        if not _NAME.fullmatch(name):
            raise CredentialError("invalid_name", "Use somente letras, números, hífen ou sublinhado no nome do perfil.")
        with vault_profile_lock(self.root):
            revision = vault_catalog_revision(self.root)
            if _field(payload, "revision", 64) != revision:
                raise CredentialError("stale_revision", "Os perfis KeePass mudaram. Confira os dados atualizados e tente novamente.")
            if action in {"access_open", "access_diagnose"}:
                return self._access(action, name)
            data = self._catalog()
            if action == "create":
                return {"message": self._create(data, name, payload)}
            if name not in data["profiles"]:
                raise CredentialError("profile_missing", "Perfil KeePass não encontrado.")
            message = {
                "update": self._update, "auth": self._auth, "password": self._password,
                "test": self._test, "remove": self._remove,
            }[action](data, name, payload)
            return {"message": message}

    def _access_profiles(self) -> dict:
        """Lista apenas identificadores da configuração, sem consultar o cofre ou o CLI."""
        revision = vault_catalog_revision(self.root)
        profiles = self.config.credentials().get("profiles")
        if not isinstance(profiles, dict):
            raise McpConfigurationError("Estrutura de perfis de vault inválida.")
        names = sorted(name for name, profile in profiles.items() if len(name) <= 1024 and _NAME.fullmatch(name) and isinstance(profile, dict))
        if revision != vault_catalog_revision(self.root):
            raise CredentialError("stale_revision", "Os perfis KeePass mudaram durante a leitura. Recarregue a seção.")
        return {"revision": revision, "profiles": names}

    def _access(self, action: str, name: str) -> dict:
        """Abre o perfil ou testa seu CLI sob a revisão autorizada do catálogo."""
        data = self.config.credentials()
        profiles = data.get("profiles")
        profile = profiles.get(name) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict):
            raise CredentialError("profile_missing", "Perfil KeePass não encontrado.")
        resolver = KeePassCredentialResolver(self.root)
        if action == "access_open":
            resolver.test_profile_access(name, timeout_seconds=_VAULT_ACCESS_TIMEOUT)
            return {}

        vaults = data.get("vaults")
        vault_name = profile.get("vault")
        vault = vaults.get(vault_name) if isinstance(vaults, dict) and isinstance(vault_name, str) else None
        command = vault.get("cli_command", ["keepassxc-cli"]) if isinstance(vault, dict) else None
        return self._diagnose_access(resolver, name, command)

    @staticmethod
    def _diagnose_access(resolver: KeePassCredentialResolver, name: str, command: list[str] | None) -> dict:
        capabilities = {"list": False, "totp": False}
        if not isinstance(command, list) or not command or not all(isinstance(value, str) and value for value in command):
            return {"version": "", "capabilities": capabilities, "state": "unavailable"}
        version_output = _probe_cli(command, "--version")
        version = _CLI_VERSION.fullmatch(version_output.strip())
        if not version:
            return {"version": "", "capabilities": capabilities, "state": "unavailable"}

        list_options = set(_CLI_OPTION.findall(_probe_cli(command, "help", "ls")))
        totp_options = set(_CLI_OPTION.findall(_probe_cli(command, "help", "show")))
        capabilities = {"list": {"--recursive", "--flatten"} <= list_options, "totp": "--totp" in totp_options}
        state = "incompatible"
        if all(capabilities.values()):
            try:
                resolver.test_profile_access(name, timeout_seconds=_VAULT_ACCESS_TIMEOUT)
            except (OSError, ValueError):
                state = "open_failed"
            else:
                state = "ready"
        return {"version": version[1], "capabilities": capabilities, "state": state}

    def _catalog(self) -> dict:
        data = self.config.credentials()
        if not isinstance(data.get("profiles"), dict):
            raise McpConfigurationError("Estrutura de perfis de vault inválida.")
        for name, profile in data.get("profiles", {}).items():
            auth = profile.get("auth") if isinstance(profile, dict) else None
            linux = auth.get("linux") if isinstance(auth, dict) else None
            if isinstance(linux, dict) and linux.get("mode") == "protected_file" and not linux.get("path"):
                profile["auth"]["linux"] = operations.protected_password_auth(name, self.root)
        self.config._validate_credentials(data)
        return data

    def status(self) -> dict:
        """Apresenta metadados de perfis, opções locais de CLI e cofres recuperáveis."""
        revision = vault_catalog_revision(self.root)
        data = self._catalog()
        if revision != vault_catalog_revision(self.root):
            raise CredentialError("stale_revision", "Os perfis KeePass mudaram durante a leitura. Recarregue a seção.")
        profiles = []
        for name, profile in sorted(data["profiles"].items()):
            vault = data["vaults"][profile["vault"]]
            profiles.append({
                "name": name, "database": vault["database"][self.platform],
                "executable": _executable_label(vault["cli_command"]),
                "roots": profile["allowed_entry_roots"],
                "auth_mode": profile["auth"][self.platform].get("mode", ""),
                "windows_target": profile["auth"]["windows"].get("target", "") if self.platform == "windows" else "",
                "shared_vault": any(other != name and value["vault"] == profile["vault"] for other, value in data["profiles"].items()),
            })
        return {
            "revision": revision, "platform": self.platform,
            "suggested_name": "" if "default" in data["profiles"] or "default" in data["vaults"] else "default",
            "windows_target_prefix": self.windows_prefix if self.platform == "windows" else "",
            "executables": [{"id": key, "label": label} for key, (label, _) in _executable_choices(data).items()],
            "profiles": profiles, "internal_vaults": self._internal_vaults(data),
        }

    def _internal_vaults(self, data: dict) -> list[dict]:
        if self.internal.resolve() != self.internal or not self.internal.is_dir():
            return []
        paths = self.internal.glob("*.kdbx")
        associated = set()
        for vault in data["vaults"].values():
            settings = vault.get("database") if isinstance(vault, dict) else None
            path = settings.get(self.platform) if isinstance(settings, dict) else None
            if isinstance(path, str) and path:
                try:
                    associated.add(self._database_path(path))
                except (CredentialError, OSError, ValueError, RuntimeError):
                    continue
        result = []
        for path in sorted(paths):
            if not _NAME.fullmatch(path.stem) or path.stem in data["profiles"] or path.stem in data["vaults"] or path.is_symlink() or path in associated:
                continue
            try:
                file_stat = path.stat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(file_stat.st_mode):
                result.append({"name": path.stem, "database": str(path), "revision": _file_revision(file_stat), "recreatable": file_stat.st_nlink == 1})
        return result

    def _database_path(self, path: str) -> Path:
        candidate = Path(path).expanduser()
        if self.platform == "windows" and (candidate.drive.startswith("\\") or (candidate.drive and not candidate.is_absolute())):
            raise CredentialError("invalid_database", "Informe o caminho de um KDBX no servidor Onmyōji.")
        if not candidate.is_absolute():
            candidate = self.root / candidate
        candidate = candidate.resolve()
        if self.platform == "windows" and candidate.drive.startswith("\\"):
            raise CredentialError("invalid_database", "Informe o caminho de um KDBX no servidor Onmyōji.")
        return candidate

    def _internal_destination(self, name: str) -> Path:
        path = operations.local_vault_path(self.root, name)
        if len(name) > 200 or path.is_reserved() or self.internal.resolve() != self.internal or path.is_symlink():
            raise CredentialError("invalid_database", "Escolha um nome válido para um cofre interno regular, em uma pasta sem links.")
        return path

    def _command(self, data: dict, choice: str, database: str) -> list[str]:
        choices = _executable_choices(data)
        if choice and choice not in choices:
            raise CredentialError("invalid_executable", "Selecione um KeePassXC disponibilizado no servidor.")
        selected = choices[choice] if choice else next(iter(choices.values()), None)
        if selected is None or not operations.keepassxc_command_available(selected[1]):
            raise CredentialError("cli_not_found", "KeePassXC CLI indisponível. Confira a instalação no servidor.")
        command = selected[1]
        return operations.scope_flatpak_to_database(command, database) if database else command

    def _default_auth(self, data: dict, name: str, target: str, *, previous_target: str = "") -> dict:
        auth = operations.default_profile_auth(name, self.root, windows_target=target or None)
        if self.platform == "windows":
            destination = auth["windows"]["target"]
            if destination != previous_target and not destination.casefold().startswith(self.windows_prefix.casefold()):
                raise CredentialError("invalid_auth", "Use um destino do Gerenciador de Credenciais com o prefixo da instância.")
            if destination.casefold() == self.windows_prefix.casefold():
                raise CredentialError("invalid_auth", "Informe o nome da credencial após o prefixo da instância.")
            for other, profile in data["profiles"].items():
                if other != name and profile["auth"]["windows"].get("target", "").casefold() == destination.casefold():
                    raise CredentialError("invalid_auth", "Este destino de credencial já pertence a outro perfil KeePass.")
        return auth

    def _create(self, data: dict, name: str, payload: dict) -> str:
        if name in data["profiles"] or name in data["vaults"]:
            raise CredentialError("profile_exists", "Já existe um perfil ou cofre registrado com esse nome.")
        mode = _field(payload, "mode", 16, required=True)
        if mode not in {"local", "existing", "recreate"}:
            raise CredentialError("invalid_input", "Escolha se deseja criar ou associar o KDBX.")
        raw_path = _field(payload, "database", 4096).strip()
        if mode == "existing" and raw_path:
            database = self._database_path(raw_path)
        else:
            database = self._internal_destination(name)
        if mode == "local" and database.exists():
            raise CredentialError("local_exists", "Já existe um KDBX interno com esse nome. Associe o arquivo existente ou escolha outro nome.")
        if mode == "existing" and not database.is_file():
            raise CredentialError("database_missing", "Arquivo KDBX não encontrado no servidor.")
        if mode == "recreate":
            if _field(payload, "confirm", 16).casefold() != "recriar":
                raise CredentialError("confirmation_required", "Confirme a perda das entradas do cofre existente para recriá-lo.")
            try:
                original = database.lstat()
            except FileNotFoundError:
                original = None
            if original is None or _file_revision(original) != _field(payload, "file_revision", 64):
                raise CredentialError("stale_database", "O KDBX mudou desde a confirmação. Confira o arquivo antes de recriá-lo.")
            operations.validate_local_vault_recreation(self.root, data, database)

        password = _field(payload, "password", 4096, required=True)
        if mode != "existing" and password != _field(payload, "password_confirmation", 4096):
            raise CredentialError("password_mismatch", "As senhas mestras não conferem.")
        command = self._command(data, _field(payload, "executable", 1024), str(database))
        vault = {"cli_command": command, "database": {"windows": "", "linux": ""}}
        vault["database"][self.platform] = str(database)
        auth = self._default_auth(data, name, _field(payload, "windows_target", 512).strip())
        data["vaults"][name] = vault
        data["profiles"][name] = {"vault": name, "allowed_entry_roots": _roots(payload), "auth": auth}
        self.config._validate_credentials(data)
        if mode == "recreate":
            operations.recreate_local_vault(self.config, data, name, password, expected_database=original)
            return "Cofre interno recriado e perfil KeePass salvo."
        if mode == "local":
            operations.create_local_vault(self.root, vault, password)
        else:
            KeePassCredentialResolver.validate_vault_access(vault, data["defaults"], password)
        try:
            operations.store_profile_password(name, auth, self.root, password)
        except operations.ProfileOperationError as error:
            if mode == "local":
                raise CredentialError("storage_failed", "O KDBX interno foi criado. Associe-o para concluir o cadastro após corrigir o armazenamento da senha mestra.") from error
            raise
        self.config.save_credentials(data)
        return "Perfil KeePass salvo."

    def _update(self, data: dict, name: str, payload: dict) -> str:
        profile = data["profiles"][name]
        vault = data["vaults"][profile["vault"]]
        current_path = vault["database"][self.platform]
        raw_path = _field(payload, "database", 4096).strip()
        database = str(self._database_path(raw_path)) if raw_path and raw_path != current_path else current_path
        choice = _field(payload, "executable", 1024) or "current"
        if choice == "current":
            if database != current_path and database:
                vault["cli_command"] = operations.scope_flatpak_to_database(vault["cli_command"], database)
        else:
            vault["cli_command"] = self._command(data, choice, database)
        vault["database"][self.platform] = database
        profile["allowed_entry_roots"] = _roots(payload)
        self.config.save_credentials(data)
        return "Perfil KeePass atualizado."

    def _auth(self, data: dict, name: str, payload: dict) -> str:
        auth = data["profiles"][name]["auth"]
        default = self._default_auth(data, name, _field(payload, "windows_target", 512).strip(), previous_target=auth["windows"].get("target", ""))
        auth[self.platform] = default[self.platform]
        self.config.save_credentials(data)
        return "Autenticação KeePass atualizada. Salve a senha mestra no provedor e teste o acesso."

    def _password(self, data: dict, name: str, payload: dict) -> str:
        password = _field(payload, "password", 4096, required=True)
        provider = _field(payload, "provider", 24) or "current"
        profile = data["profiles"][name]
        auth = copy.deepcopy(profile["auth"])
        if provider == "protected_file" and self.platform == "linux" and auth["linux"].get("mode") == "command":
            auth["linux"] = operations.protected_password_auth(name, self.root)
        elif provider != "current":
            raise CredentialError("invalid_auth", "Provedor de senha mestra inválido para este perfil.")
        elif self.platform == "linux" and auth["linux"].get("mode") == "command":
            lookup = auth["linux"]["command"]
            if len(lookup) < 3 or Path(lookup[0]).name != "secret-tool" or lookup[1] != "lookup":
                raise CredentialError("invalid_auth", "Atualize a senha no provedor legado ou use um arquivo local protegido.")
        destination = operations.store_profile_password(name, auth, self.root, password)
        if auth != self.config.credentials()["profiles"][name]["auth"]:
            profile["auth"] = auth
            self.config.save_credentials(data)
        return f"Senha mestra salva em {destination}."

    def _test(self, data: dict, name: str, payload: dict) -> str:
        KeePassCredentialResolver(self.root).test_profile_access(name)
        return "Acesso ao cofre confirmado."

    def _remove(self, data: dict, name: str, payload: dict) -> str:
        if _field(payload, "confirm", 16).casefold() != "remover":
            raise CredentialError("confirmation_required", "Digite REMOVER para confirmar a remoção do perfil KeePass.")
        vault = data["profiles"].pop(name)["vault"]
        if all(other["vault"] != vault for other in data["profiles"].values()):
            data["vaults"].pop(vault)
        self.config.save_credentials(data)
        return "Perfil KeePass removido. O arquivo KDBX foi preservado."


def _roots(payload: dict) -> list[str]:
    return [root.strip() for root in _field(payload, "roots", 4096).split(";") if root.strip()]


def _file_revision(info: os.stat_result) -> str:
    return sha256(f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}".encode("ascii")).hexdigest()


def main() -> int:
    """Recebe JSON por stdin e responde somente com dados públicos ou erro operacional."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action", choices=_FIELDS)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(_MAX_PAYLOAD + 1)
        if len(raw) > _MAX_PAYLOAD:
            raise CredentialError("invalid_input", "Dados do formulário KeePass excedem o limite.")
        result = KeePassWebProfiles(args.home).run(args.action, json.loads(raw))
        response: dict[str, Any] = {"ok": True, "data": result}
    except CredentialError as error:
        response = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except McpConfigurationError as error:
        response = {"ok": False, "error": {"code": "invalid_catalog", "message": str(error)}}
    except (McpReconciliationError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        response = {"ok": False, "error": {"code": "operation_failed", "message": "Não foi possível concluir a operação KeePass. Confira a configuração e as permissões da instância."}}
    print(json.dumps(response, ensure_ascii=True))
    return 0 if response["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

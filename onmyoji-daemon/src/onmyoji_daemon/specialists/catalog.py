"""Preferências administrativas e catálogo público dos especialistas do Gateway."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
import tomllib

from ..execution_gateway.execution_policy import publish_configuration
from ..state_layout import specialists_path
from .discovery import CatalogDirectories, discover
from .manifest import Package, SLUG, SpecialistError, SpecialistInvocation


_PUBLICATION = Lock()


def _preferences(data: dict) -> tuple[bool, list[str]]:
    if not isinstance(data, dict) or data.keys() - {"enabled", "roots", "revision"}:
        raise SpecialistError("invalid_request", "Configuração de especialistas inválida.")
    enabled, roots = data.get("enabled"), data.get("roots")
    if type(enabled) is not bool or not isinstance(roots, list) or len(roots) > 32 or any(
            not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 4096
            for value in roots):
        raise SpecialistError("invalid_request", "Informe a ativação e até 32 pastas de especialistas.")
    return enabled, list(dict.fromkeys(roots))


class SpecialistCatalog:
    """Resolve cada chamada na origem atual, sem persistir cópias de pacotes ou conceder permissões."""

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.path = specialists_path(self.root)

    def _read(self) -> tuple[bool, list[str], str]:
        try:
            if self.path.is_symlink() or self.path.resolve() != self.path:
                raise ValueError
            try:
                document = self.path.read_bytes()
            except FileNotFoundError:
                return False, [], sha256(b"").hexdigest()
            fields = tomllib.loads(document.decode("utf-8"))
            if fields.pop("schema_version", None) != 1 or fields.keys() != {"enabled", "roots"}:
                raise ValueError
            enabled, roots = _preferences(fields)
            return enabled, roots, sha256(document).hexdigest()
        except (OSError, RuntimeError, ValueError) as error:
            raise SpecialistError("invalid_specialist_settings", "Verifique a configuração de especialistas do Gateway.") from error

    def _report(self, enabled: bool, roots: list[str], revision: str) -> dict:
        packages, diagnostics = discover(self.root, roots)
        return {"enabled": enabled, "roots": roots, "revision": revision, "diagnostics": diagnostics,
                "specialist_count": len(packages), "work_count": sum(len(p.card["works"]) for p in packages.values())}

    def enabled(self) -> bool:
        """Informa a ativação sem percorrer as pastas nem ler os pacotes."""
        return self._read()[0]

    def settings(self) -> dict:
        return self._report(*self._read())

    def validate(self, data: dict) -> dict:
        """Simula a descoberta sem habilitar o catálogo ou gravar preferências."""
        if not isinstance(data, dict):
            raise SpecialistError("invalid_request", "Configuração de especialistas inválida.")
        enabled, roots = _preferences({"enabled": False, **data})
        return self._report(enabled, roots, self._read()[2])

    def save(self, data: dict) -> dict:
        enabled, roots = _preferences(data)
        with _PUBLICATION:
            _, previous, revision = self._read()
            if data.get("revision") != revision:
                raise SpecialistError("revision_conflict", "As pastas mudaram em outra sessão. Recarregue a configuração.")
            directories = CatalogDirectories(self.root)
            # A desativação deve continuar disponível mesmo quando uma origem salva saiu do ar.
            sources = [Path(item) if not enabled and item in previous else directories.root(item) for item in roots]
            roots = [str(path) for path in dict.fromkeys(sources)]
            document = {"schema_version": 1, "enabled": enabled, "roots": roots}
            text = "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in document.items())
            try:
                publish_configuration(self.root, self.path, text)
            except (OSError, ValueError) as error:
                raise SpecialistError("specialist_settings_unavailable", "Não foi possível salvar as preferências.") from error
        return self._report(enabled, roots, sha256(text.encode("utf-8")).hexdigest())

    def browse(self, data: dict) -> dict:
        return CatalogDirectories(self.root).browse(data)

    def project_root(self, workspace: Path, folder: str) -> Path:
        """Restringe a leitura à subpasta do diretório efetivo, inclusive no despacho de uma mensagem da fila."""
        from ..web_conversations.projects import normalize_specialists_folder

        try:
            relative = normalize_specialists_folder(folder)
            if not relative:
                raise ValueError
            workspace = Path(workspace)
            directory = CatalogDirectories(self.root).root(str(workspace / relative))
            if directory == workspace or not directory.is_relative_to(workspace):
                raise ValueError
            return directory
        except (ValueError, RuntimeError, TypeError, OSError) as error:
            raise SpecialistError("invalid_specialist_root", "Escolha uma subpasta acessível do projeto, "
                                  "sem links ou junções.") from error

    def inspect_project(self, workspace: Path, folder: str) -> dict:
        """Verifica apenas os pacotes do formulário, mesmo se o controle geral estiver desligado."""
        directory = self.project_root(workspace, folder)
        packages, diagnostics = discover(self.root, [str(directory)])
        specialists = [{"name": package.card["name"], "specialist_id": identifier,
                        "category": package.card["category"] or "Sem categoria"}
                       for identifier, package in packages.items()]
        specialists.sort(key=lambda item: (item["category"].casefold(), item["name"].casefold(), item["specialist_id"]))
        return {"specialist_count": len(packages), "specialists": specialists,
                "work_count": sum(len(p.card["works"]) for p in packages.values()),
                "categories": sorted({item["category"] for item in specialists}, key=str.casefold),
                "diagnostics": diagnostics}

    def _project_packages(self, project: dict, target: str | None = None) -> dict[str, Package]:
        if not project.get("specialists_folder"):
            return {}
        directory = self.project_root(project["workspace"], project["specialists_folder"])
        return discover(self.root, [str(directory)], target)[0]

    def list(self, project: dict | None = None) -> dict:
        """Combina origens independentes. A mesma pasta física conserva a identidade global."""
        enabled, roots, _ = self._read()
        packages, _ = discover(self.root, roots) if enabled else ({}, [])
        cards = [p.card for p in packages.values()]
        if enabled and project:
            try:
                local = self._project_packages(project)
            except SpecialistError:
                # Uma pasta do projeto removida ou inacessível não afeta os pacotes globais.
                local = {}
            for identifier, package in local.items():
                other = packages.get(identifier)
                if other is None or other.directory != package.directory:
                    cards.append({**package.card, "specialist_project_id": project["id"]})
        cards.sort(key=lambda c: (c["name"].casefold(), c["specialist_id"]))
        return {"enabled": enabled, "specialists": cards}

    def refresh(self) -> dict:
        return self.list()

    def _package(self, specialist_id: str, project: dict | None, *, portrait=False) -> Package:
        enabled, roots, _ = self._read()
        if enabled and isinstance(specialist_id, str) and SLUG.fullmatch(specialist_id):
            target = specialist_id if portrait else None
            if project is None:
                packages, _ = discover(self.root, roots, target)
            else:
                packages = self._project_packages(project, target)
            if specialist_id in packages:
                return packages[specialist_id]
        raise SpecialistError("not_found", "Especialista indisponível.")

    def detail(self, specialist_id: str, project: dict | None = None) -> dict:
        card = self._package(specialist_id, project).card
        return card if project is None else {**card, "specialist_project_id": project["id"]}

    def profile(self, specialist_id: str, project: dict | None = None) -> bytes:
        return self._package(specialist_id, project, portrait=True).profile

    def resolve(self, specialist_id: str, work_id: str | None = None,
                project: dict | None = None) -> SpecialistInvocation:
        """Resolve somente a origem selecionada. Não há substituição por um homônimo de outro catálogo."""
        try:
            package = self._package(specialist_id, project)
        except SpecialistError as error:
            raise SpecialistError("specialist_unavailable", "Especialista indisponível. Confira o catálogo e tente novamente.") from error
        invocation = package.invocation(work_id)
        return invocation if project is None else replace(invocation, specialist_project_id=project["id"])

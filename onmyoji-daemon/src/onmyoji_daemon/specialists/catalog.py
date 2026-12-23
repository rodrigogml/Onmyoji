"""Preferências administrativas e catálogo público dos especialistas do Gateway."""
from __future__ import annotations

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
            if enabled and not roots:
                raise SpecialistError("invalid_specialist_root", "Adicione uma pasta antes de habilitar especialistas.")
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

    def list(self) -> dict:
        enabled, roots, _ = self._read()
        packages, _ = discover(self.root, roots) if enabled else ({}, [])
        cards = sorted((p.card for p in packages.values()), key=lambda c: (c["name"].casefold(), c["specialist_id"]))
        return {"enabled": enabled, "specialists": cards}

    def refresh(self) -> dict:
        return self.list()

    def _package(self, specialist_id: str, *, portrait=False) -> Package:
        enabled, roots, _ = self._read()
        if enabled and isinstance(specialist_id, str) and SLUG.fullmatch(specialist_id):
            packages, _ = discover(self.root, roots, specialist_id if portrait else None)
            if specialist_id in packages:
                return packages[specialist_id]
        raise SpecialistError("not_found", "Especialista indisponível.")

    def detail(self, specialist_id: str) -> dict:
        return self._package(specialist_id).card

    def profile(self, specialist_id: str) -> bytes:
        return self._package(specialist_id, portrait=True).profile

    def resolve(self, specialist_id: str, work_id: str | None = None) -> SpecialistInvocation:
        try:
            package = self._package(specialist_id)
        except SpecialistError as error:
            raise SpecialistError("specialist_unavailable", "Especialista indisponível. Confira o catálogo e tente novamente.") from error
        return package.invocation(work_id)

"""Configuração versionada e resolução de hosts por serviço e item."""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
import re
from urllib.parse import urlsplit

from ..config_publication import write_instance_text
from ..setup_initial import InitialSetupError, initial_installation_lock
from .cloudflare import read_tunnel_inventory, tunnel_route_name
from .exception import PublicHostError
from .origin import https_origin


SERVICE_LABELS = {"web-ui": "Interface web", "mini-apps": "Mini Apps", "callbacks": "Callbacks", "webhooks": "Webhooks"}
SERVICES = tuple(SERVICE_LABELS)
ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MAX_BYTES = 1024 * 1024


def _valid_alias(alias: object) -> bool:
    return isinstance(alias, str) and ALIAS.fullmatch(alias) is not None


def _check_alias(alias: object) -> None:
    if isinstance(alias, str) and not 1 <= len(alias) <= 64:
        raise PublicHostError("invalid_alias_length", f"Use de 1 a 64 caracteres no alias. Você digitou {len(alias)}.")
    if not _valid_alias(alias):
        raise PublicHostError(
            "invalid_alias",
            "Comece o alias com uma letra minúscula (a–z) ou um número (0–9). "
            "Use apenas esses caracteres, hífens (-) e sublinhados (_). Um exemplo válido é akuma-web.",
        )


def _uses_host(binding: dict, alias: str) -> bool:
    return (binding.get("preferred_host") == alias or alias in binding.get("hosts", [])
            or alias in binding.get("overrides", {}).values())


def check_other_tunnel_link(hosts: dict, tunnel: str) -> None:
    """Impede um novo vínculo quando o túnel ainda é usado por um alias legado."""
    for alias, host in hosts.items():
        if alias != tunnel and host["access"].get("tunnel_alias") == tunnel:
            raise PublicHostError("duplicate_tunnel", f"O túnel {tunnel} já está vinculado ao host {alias}.")


def _valid_item(item: object) -> bool:
    return isinstance(item, str) and 0 < len(item) <= 128 and item == item.strip() and item.isprintable()


def _check_service(service: str) -> None:
    if service not in SERVICES:
        raise PublicHostError("unknown_service", "Escolha um tipo de serviço cadastrado.")


def _check_host(host: object) -> str:
    if not isinstance(host, dict) or not {"origin", "access"} <= set(host) <= {"origin", "access", "mini_app"}:
        raise ValueError("Cadastro de host inválido.")
    origin = https_origin(host["origin"])
    if origin != host["origin"]:
        raise ValueError("Origem do host fora do formato canônico.")
    access = host["access"]
    if access == {"type": "direct"}:
        if "mini_app" in host and not _app_slug(host["mini_app"]):
            raise ValueError("Mini App vinculada inválida.")
        return origin
    if ("mini_app" in host or not isinstance(access, dict) or set(access) != {"type", "tunnel_alias", "route"}
            or access["type"] != "tunnel" or not _valid_alias(access["tunnel_alias"])
            or not isinstance(access["route"], str) or origin != "https://" + tunnel_route_name(access["route"])):
        raise ValueError("Referência de túnel inválida.")
    return origin


def _app_slug(value: object) -> bool:
    return isinstance(value, str) and len(value) <= 63 and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) is not None


def _check_catalog(state: object) -> None:
    if (not isinstance(state, dict) or set(state) != {"schema_version", "revision", "hosts", "bindings"}
            or type(state["schema_version"]) is not int or state["schema_version"] != 1
            or type(state["revision"]) is not int or state["revision"] < 0
            or not isinstance(state["hosts"], dict) or not isinstance(state["bindings"], dict)):
        raise ValueError("Formato do catálogo de hosts inválido.")
    hosts = state["hosts"]
    if not all(_valid_alias(alias) for alias in hosts):
        raise ValueError("Alias de host inválido.")
    if len({_check_host(host) for host in hosts.values()}) != len(hosts):
        raise ValueError("Origens HTTPS duplicadas.")
    for service, binding in state["bindings"].items():
        if service not in SERVICES or not isinstance(binding, dict) or set(binding) - {"preferred_host", "overrides", "hosts"}:
            raise ValueError("Vínculo de serviço inválido.")
        default = binding.get("preferred_host")
        if default is not None and (not _valid_alias(default) or default not in hosts):
            raise ValueError("O host padrão precisa existir no catálogo.")
        listed = binding.get("hosts", [])
        if (not isinstance(listed, list) or any(not _valid_alias(alias) or alias not in hosts for alias in listed)
                or len(set(listed)) != len(listed)):
            raise ValueError("A lista de hosts vinculados é inválida.")
        overrides = binding.get("overrides", {})
        if not isinstance(overrides, dict) or any(
            not _valid_item(item) or not _valid_alias(alias) or alias not in hosts for item, alias in overrides.items()
        ):
            raise ValueError("Uma exceção de host é inválida.")


class PublicHostCatalog:
    """Mantém aliases e vínculos declarativos. A fase atual resolve somente dados locais."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / "configs" / "public-hosts.json"

    def read(self) -> dict:
        """Lê uma revisão inteira ou lança invalid_catalog para dados ilegíveis ou inconsistentes."""
        try:
            with self.path.open("rb") as source:
                raw = source.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("Limite do catálogo excedido.")
            state = json.loads(raw)
            _check_catalog(state)
            return state
        except FileNotFoundError:
            return {"schema_version": 1, "revision": 0, "hosts": {}, "bindings": {}}
        except (OSError, ValueError, RecursionError) as error:
            raise PublicHostError("invalid_catalog", "O catálogo de hosts está ilegível ou inválido.") from error

    @contextmanager
    def transaction(self, revision: int | None = None):
        """Serializa alterações e grava atomicamente quando a revisão observada ainda é válida."""
        try:
            with initial_installation_lock(self.root, filename="public-hosts.lock"):
                state = self.read()
                if revision is not None and (type(revision) is not int or revision != state["revision"]):
                    raise PublicHostError("stale_revision", "O catálogo de hosts mudou. Consulte a revisão atual.")
                before = json.dumps(state, sort_keys=True)
                yield state
                if json.dumps(state, sort_keys=True) != before:
                    _check_catalog(state)
                    state["revision"] += 1
                    content = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                    if len(content.encode("utf-8")) > MAX_BYTES:
                        raise PublicHostError("catalog_size", "O catálogo de hosts atingiu o tamanho máximo.")
                    write_instance_text(self.root, self.path, content)
        except InitialSetupError as error:
            raise PublicHostError("operation_in_progress", "Outra alteração do catálogo de hosts está em andamento.") from error
        except OSError as error:
            raise PublicHostError("catalog_write_failed", "Não foi possível gravar o catálogo de hosts.") from error

    @staticmethod
    def _require_host(state: dict, alias: str) -> dict:
        if not _valid_alias(alias) or alias not in state["hosts"]:
            raise PublicHostError("host_not_found", "O host indicado não está cadastrado.")
        return state["hosts"][alias]

    def save(self, alias: str, revision: int, *, origin: str | None = None, tunnel: str | None = None,
             route: str | None = None, create_only: bool = False, mini_app: str | None = None) -> dict:
        """Cadastra um endereço direto ou derivado. A origem de um alias existente é estável.

        Um vínculo novo exige o alias do túnel. ``duplicate_origin`` protege a URL canônica.
        Na inclusão pelo portal, ``duplicate_alias`` protege um cadastro existente e
        ``invalid_tunnel_destination`` recusa rotas com destino diferente da Web UI.
        """
        _check_alias(alias)
        if (origin is None) == (tunnel is None) or (route is not None and tunnel is None):
            raise PublicHostError("invalid_access", "Informe uma origem direta ou um túnel com sua rota.")
        if tunnel is not None and alias != tunnel:
            raise PublicHostError("tunnel_alias_mismatch", f"Use o alias do próprio túnel ({tunnel}) para cadastrar este host.")
        if mini_app is not None and (tunnel is not None or not _app_slug(mini_app)):
            raise PublicHostError("invalid_mini_app", "Escolha uma Mini App publicada para o host direto.")
        with self.transaction(revision) as state:
            access = {"type": "direct"}
            if tunnel is not None:
                selected = read_tunnel_inventory(self.root).select(tunnel, route)
                if create_only and not selected.points_to_web_ui:
                    raise PublicHostError("invalid_tunnel_destination", "Escolha um túnel que aponte para a interface web desta instância.")
                origin = selected.origin
                access = {"type": "tunnel", "tunnel_alias": tunnel, "route": selected.hostname}
            else:
                try:
                    origin = https_origin(origin)
                except ValueError as error:
                    raise PublicHostError("invalid_origin", str(error)) from error
            hosts = state["hosts"]
            if tunnel is None:
                hostname = urlsplit(origin).hostname
                try:
                    routes = read_tunnel_inventory(self.root).routes
                except PublicHostError:
                    if mini_app is not None:
                        raise
                    routes = ()
                if any(route.hostname == hostname for route in routes):
                    raise PublicHostError("hostname_in_use", "Este hostname já pertence a um túnel. Gerencie-o em Túneis.")
            if create_only and alias in hosts:
                next_step = ("Para vincular um túnel, escolha uma rota cujo alias esteja livre."
                             if tunnel is not None else "Use outro alias para cadastrar este host.")
                raise PublicHostError("duplicate_alias", f"Já existe um host cadastrado com o alias {alias}. {next_step}")
            if alias in hosts and hosts[alias]["origin"] != origin:
                raise PublicHostError("origin_changed", "Cadastre um novo alias para usar outro endereço HTTPS.")
            for key, host in hosts.items():
                if key != alias and host["origin"] == origin:
                    raise PublicHostError("duplicate_origin", f"O endereço HTTPS {origin} já está cadastrado no host {key}.")
                if (key != alias and urlsplit(host["origin"]).hostname == urlsplit(origin).hostname
                        and host.get("mini_app") != mini_app):
                    raise PublicHostError("hostname_in_use", "Este hostname já atende outro destino nesta instância.")
            if tunnel is not None:
                check_other_tunnel_link(hosts, tunnel)
            hosts[alias] = {"origin": origin, "access": access}
            if mini_app is not None:
                hosts[alias]["mini_app"] = mini_app
        return {"alias": alias, **hosts[alias], "revision": state["revision"]}

    def rename(self, alias: str, new_alias: str, revision: int) -> dict:
        """Troca o alias e as referências de um host direto. Um host de túnel tem alias fixo."""
        from .validation import HostValidation

        _check_alias(new_alias)
        with self.transaction(revision) as state:
            host = self._require_host(state, alias)
            if host["access"]["type"] == "tunnel":
                raise PublicHostError("tunnel_alias_read_only", "O alias de um host vinculado é definido pelo túnel e não pode ser editado.")
            if new_alias != alias:
                hosts = state["hosts"]
                if new_alias in hosts:
                    raise PublicHostError("duplicate_alias", f"Já existe um host cadastrado com o alias {new_alias}. Use outro alias.")
                hosts[new_alias] = hosts.pop(alias)
                for binding in state["bindings"].values():
                    if binding.get("preferred_host") == alias:
                        binding["preferred_host"] = new_alias
                    if alias in binding.get("hosts", []):
                        binding["hosts"] = [new_alias if item == alias else item for item in binding["hosts"]]
                    for item, selected in binding.get("overrides", {}).items():
                        if selected == alias:
                            binding["overrides"][item] = new_alias
                HostValidation(self).copy_evidence(self._inspect(state, new_alias), alias)
        return {"alias": new_alias, **host, "revision": state["revision"]}

    def delete(self, alias: str, revision: int, *, direct_only: bool = False) -> dict:
        """Remove apenas o cadastro. ``host_in_use`` protege os vínculos de serviço."""
        with self.transaction(revision) as state:
            entry = self._require_host(state, alias)
            if direct_only and entry["access"]["type"] == "tunnel":
                raise PublicHostError("tunnel_managed_in_tools", "Gerencie este endereço em Configurações → Cloudflare → Túneis.")
            users = [SERVICE_LABELS[service] for service, binding in state["bindings"].items() if _uses_host(binding, alias)]
            if users:
                raise PublicHostError("host_in_use", f"Este host está em uso por {', '.join(users)}. Mude ou remova esses vínculos antes de excluir o host.")
            del state["hosts"][alias]
        return {"alias": alias, "revision": state["revision"]}

    def bind(self, service: str, revision: int, *, host: str | None, item: str | None = None) -> dict:
        """Define ou limpa o padrão do serviço ou a exceção de um item."""
        _check_service(service)
        if item is not None and not _valid_item(item):
            raise PublicHostError("invalid_item", "Informe um identificador de item válido.")
        with self.transaction(revision) as state:
            if host is not None:
                self._require_host(state, host)
            bindings = state["bindings"]
            binding = bindings.get(service, {})
            if item is None:
                if host is None:
                    binding.pop("preferred_host", None)
                else:
                    binding["preferred_host"] = host
            else:
                overrides = binding.get("overrides", {})
                if host is None:
                    overrides.pop(item, None)
                else:
                    overrides[item] = host
                if overrides:
                    binding["overrides"] = overrides
                else:
                    binding.pop("overrides", None)
            if binding:
                bindings[service] = binding
            else:
                bindings.pop(service, None)
        return {"service": service, "item": item, "host": host, "revision": state["revision"]}

    def _inspect(self, state: dict, alias: str) -> dict:
        host = self._require_host(state, alias)
        result = {"alias": alias, **host, "revision": state["revision"], "reachability": "unverified"}
        access = host["access"]
        if access["type"] == "direct":
            return {**result, "state": "configured"}
        try:
            inventory = read_tunnel_inventory(self.root)
            result["tunnel_revision"] = inventory.revision
            route = inventory.select(access["tunnel_alias"], access["route"])
            if not route.enabled:
                raise PublicHostError("tunnel_disabled", "O túnel vinculado está desativado no catálogo.")
            if not route.provisioned:
                raise PublicHostError("tunnel_not_provisioned", "A rota vinculada aguarda provisionamento.")
        except PublicHostError as error:
            return {**result, "state": "pending", "reason_code": error.code, "message": str(error)}
        return {**result, "state": "configured"}

    def inspect(self, alias: str) -> dict:
        """Consulta a configuração e as pendências observáveis localmente."""
        return self._inspect(self.read(), alias)

    def accepts_origin(self, origin: str) -> bool:
        """Reconhece origens cadastradas e túneis publicados com destino à Web UI."""
        state = self.read()
        if any(host["origin"] == origin and not host.get("mini_app") and self._inspect(state, alias)["state"] == "configured"
               for alias, host in state["hosts"].items()):
            return True
        return any(route.origin == origin and route.points_to_web_ui and route.enabled and route.provisioned
                   for route in read_tunnel_inventory(self.root).routes)

    def check_tunnel_host(self, hostname: str) -> None:
        """Recusa sobreposição entre um hostname direto e um destino de túnel."""
        for host in self.read()["hosts"].values():
            if host["access"]["type"] == "direct" and urlsplit(host["origin"]).hostname == hostname:
                raise PublicHostError("hostname_in_use", "Desvincule o cadastro atual em Hosts da aplicação antes de usar este destino.")

    def mini_app_host(self, origin: str) -> tuple[bool, str | None]:
        """Identifica uma entrada dedicada, inclusive quando está indisponível.

        Uma entrada dedicada sem app resolvido deve terminar sem encaminhar à Web UI.
        """
        hostname = urlsplit(origin).hostname
        routes = [route for route in read_tunnel_inventory(self.root).routes if route.hostname == hostname]
        hosts = [host for host in self.read()["hosts"].values()
                 if host.get("mini_app") and urlsplit(host["origin"]).hostname == hostname]
        targets = {host["mini_app"] for host in hosts if host["origin"] == origin}
        targets.update(route.mini_app for route in routes if route.mini_app and route.origin == origin
                       and route.enabled and route.provisioned)
        if (hosts and routes) or len(targets) != 1:
            return bool(hosts or any(route.mini_app is not None for route in routes)), None
        slug = targets.pop()
        return True, slug if _app_slug(slug) else None

    def mini_app_origins(self, slug: str) -> list[str]:
        """Lista os endereços configurados que atendem à publicação indicada."""
        direct = [host["origin"] for host in self.read()["hosts"].values() if host.get("mini_app") == slug]
        tunnels = [route.origin for route in read_tunnel_inventory(self.root).routes
                   if route.mini_app == slug and route.enabled and route.provisioned]
        return sorted(set(direct + tunnels))

    def resolve(self, service: str, item: str | None = None) -> dict:
        """Seleciona a exceção antes do padrão, mantendo a seleção mesmo quando pendente."""
        _check_service(service)
        if item is not None and not _valid_item(item):
            raise PublicHostError("invalid_item", "Informe um identificador de item válido.")
        state = self.read()
        binding = state["bindings"].get(service, {})
        override = binding.get("overrides", {}).get(item)
        alias = override or binding.get("preferred_host")
        result = {"service": service, "item": item}
        if alias is None:
            return {**result, "state": "unbound", "revision": state["revision"]}
        return {**result, "selection": "override" if override else "default", **self._inspect(state, alias)}

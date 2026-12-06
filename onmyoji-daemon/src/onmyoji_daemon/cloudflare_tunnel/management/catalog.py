"""Catálogo local de Cloudflare com referências ao cofre e revisão de escrita."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import re
import tomllib
from typing import Any
import unicodedata
from urllib.parse import urlsplit

from ...instance import identity
from ...registry import CALLBACKS_HTTPS_PORT
from ...setup_initial import InitialSetupError, initial_installation_lock
from ...web_panel_hosts import https_origin, panel_hosts_path
from ..configuration import TunnelConfiguration, TunnelDefinition, write_local_json
from ..exception import TunnelError
from .origin_service import validate_service_binding


GROUPS = {
    "account": "accounts", "zone": "zones", "hostname": "hostnames",
    "origin": "origins", "tunnel": "tunnels",
}
STATE_GROUPS = (*GROUPS.values(), "routes", "route_watermarks")
FIELDS = {
    "account": {"alias", "account_id", "credential_profile", "credential_entry_path"},
    "zone": {"alias", "account", "zone_id", "domain", "credential_profile", "credential_entry_path", "credential_source"},
    "hostname": {"hostname", "zone"},
    "origin": {"alias", "url"},
    "tunnel": {"alias", "account", "name", "tunnel_id"},
}
CF_ID = re.compile(r"[a-f0-9]{32}")
TUNNEL_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
NUMERIC_HOST_PART = re.compile(r"(?:0x[0-9a-f]+|[0-9]+)")
NO_CONTROL = re.compile(r"[^\x00-\x1f\x7f]+")
BLOCKED_ORIGIN_PORTS = {39390, 39391, 39392, CALLBACKS_HTTPS_PORT, 8200}
DEFAULT_REVALIDATION_MINUTES = 1.5
TUNNEL_REGISTRATION_FIELDS = ("hostname_label", "zone", "destination_type", "destination_url",
                              "origin_windows_service", "revalidation_interval_minutes", "revision", "confirm")
TUNNEL_UPDATE_FIELDS = ("alias", *TUNNEL_REGISTRATION_FIELDS)


def field(values: dict[str, Any], key: str, maximum: int = 256, *, optional: bool = False) -> str:
    value = values.get(key, "")
    if not isinstance(value, str) or len(value) > maximum or (value and not NO_CONTROL.fullmatch(value)):
        raise TunnelError("invalid_arguments", f"Campo {key} inválido.")
    text = value.strip()
    if not text and not optional:
        raise TunnelError("invalid_arguments", f"Campo {key} obrigatório.")
    return text


def alias(values: dict[str, Any], key: str) -> str:
    value = field(values, key, 64).lower()
    if not ALIAS.fullmatch(value):
        raise TunnelError("invalid_alias", f"Informe um alias válido para {key}.")
    return value


def revalidation_minutes(values: dict[str, Any]) -> int | float:
    """Valida a periodicidade de 0,5 a 1440 minutos, com uma casa decimal."""
    value = values.get("revalidation_interval_minutes", DEFAULT_REVALIDATION_MINUTES)
    if type(value) not in (int, float) or not 0.5 <= value <= 1440 or round(value, 1) != value:
        raise TunnelError("invalid_revalidation_interval", "Informe de 0,5 a 1440 minutos, com até uma casa decimal.")
    return value


def keepass_alias_slug(value: str) -> str:
    """Normaliza aliases Cloudflare para caminhos estáveis no KeePass."""
    decomposed = unicodedata.normalize("NFKD", value).lower()
    unaccented = "".join(char for char in decomposed if not unicodedata.category(char).startswith("M"))
    return re.sub(r"[^a-z0-9]+", "-", unaccented).strip("-")


def cloudflare_keepass_entry_path(root: Path, kind: str, name: str) -> str:
    return f"{identity(root)}/Serviço/Cloudflare:{kind}:{name}"


def legacy_zone_uses_standard_entry(root: Path, zone: dict[str, Any]) -> bool:
    """Identifica as duas convenções de caminho que o cadastro Web legado gerava."""
    if "credential_source" in zone or not isinstance(entry := zone.get("credential_entry_path"), str):
        return False
    names = (_saved_zone_domain(zone), keepass_alias_slug(str(zone.get("alias", ""))))
    prefix = cloudflare_keepass_entry_path(root, "Zona", "")
    return any(name and entry.removeprefix("/") == prefix + name for name in names)


def zone_credential_reference(zone: dict[str, Any], account: dict[str, Any]) -> dict[str, Any]:
    """Retorna a referência declarada. A disponibilidade no cofre é verificada na resolução."""
    return account if zone.get("credential_source") == "account" else zone


def dns_name(value: str) -> str:
    value = value.lower().removesuffix(".")
    TunnelDefinition("known", "known", value).validate()
    return value


def _hostname_key(value: Any) -> str:
    return value.strip().lower().rstrip(".") if isinstance(value, str) else ""


def _saved_zone_domain(zone: dict[str, Any]) -> str:
    return str(zone.get("domain", "")).strip().lower().removesuffix(".")


def within_zone(hostname: str, domain: str) -> bool:
    return hostname == domain or hostname.endswith("." + domain)


def origin_address_allowed(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not (address.is_link_local or address.is_multicast or address.is_unspecified
                or address.is_reserved and not address.is_loopback
                or address in ipaddress.ip_network("100.100.100.200/32") or address in ipaddress.ip_network("fd00:ec2::254/128"))


def _origin_url(value: str, *, for_connection: bool = True) -> str:
    """Normaliza o endereço HTTP(S) e aplica as restrições de uma origem operacional."""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        if (parsed.scheme not in {"http", "https"} or not host or not NO_CONTROL.fullmatch(value)
                or any(char in value for char in " \\%#?") or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.port == 0
                or (for_connection and parsed.port in BLOCKED_ORIGIN_PORTS)):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            host = host.rstrip(".")
            labels = host.split(".")
            if (len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in labels)
                    or all(NUMERIC_HOST_PART.fullmatch(label) for label in labels)
                    or (for_connection and host in {"metadata.google.internal", "metadata"})):
                raise ValueError
        else:
            if for_connection and not origin_address_allowed(address):
                raise ValueError
        return f"{parsed.scheme}://{parsed.netloc.lower()}"
    except (ValueError, TunnelError) as error:
        raise TunnelError("invalid_origin", "Informe a origem HTTP ou HTTPS autorizada, usando apenas host e porta.") from error


def _forward_destination(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if (not re.fullmatch(r"(?:\[[a-fA-F0-9:.]+\]|[a-zA-Z0-9.-]+)(?::[0-9]+)?", parsed.netloc)
                or (parsed.hostname or "").endswith("..")):
            raise ValueError
        return _origin_url(value, for_connection=False)
    except (ValueError, TunnelError) as error:
        raise TunnelError("invalid_destination_url", "Informe o endereço HTTP ou HTTPS do servidor de destino, com host e porta opcional.") from error


class CloudflareManagementCatalog:
    """Persiste o catálogo da instância sem assumir a publicação do Gateway."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.path = self.root / "configs" / "daemon" / "services" / "cloudflare-management" / "catalog.json"
        self.gateway_configuration = TunnelConfiguration(self.root)

    def read(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": 1, "revision": 0, **{group: {} for group in STATE_GROUPS}}
        except (OSError, ValueError) as error:
            raise TunnelError("invalid_catalog", "O catálogo Cloudflare está ilegível.") from error
        if (not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1
                or type(value.get("revision")) is not int or value["revision"] < 0
                or any(not isinstance(value.get(group), dict) or any(not isinstance(entry, dict) for entry in value[group].values())
                       for group in (*GROUPS.values(), "routes"))
                or not isinstance(value.get("route_watermarks"), dict)):
            raise TunnelError("invalid_catalog", "O formato do catálogo Cloudflare é inválido.")
        return value

    def migrate_panel_hosts(self) -> None:
        """Preserva uma vez os hosts da Web UI já publicados na configuração legada."""
        path = panel_hosts_path(self.root)
        if path.exists():
            return
        with initial_installation_lock(self.root, filename="web-panel-hosts.lock"):
            if path.exists():
                return
            tunnels = self.read()["tunnels"].values()
            origins = sorted({https_origin("https://" + entry["hostname"]) for entry in tunnels
                              if entry.get("destination_type") == "instance" and entry.get("enabled") is True
                              and entry.get("configuration_pending") is False and entry.get("tunnel_id") and entry.get("hostname")})
            write_local_json(self.root, path, {"origins": origins})

    def _gateway_settings(self) -> list[dict[str, Any]]:
        settings = self.gateway_configuration.settings()
        legacy = self.gateway_configuration.path.parent.parent / "mini-apps" / "tunnel.toml"
        try:
            old = tomllib.loads(legacy.read_text(encoding="utf-8"))
        except FileNotFoundError:
            old = {}
        except (OSError, ValueError) as error:
            raise TunnelError("gateway_unverified", "A reserva da publicação legada do Gateway não pôde ser verificada.") from error
        return [settings, old]

    def gateway(self) -> dict[str, Any]:
        """Expõe identidade de publicação integrada, sem entradas ou segredos do Vault."""
        return self._public_gateway(self.gateway_source())

    @staticmethod
    def _public_gateway(chosen: dict[str, Any]) -> dict[str, Any]:
        return {**{key: chosen[key] for key in ("account_id", "zone_id", "hostname", "tunnel_id", "tunnel_name")
                   if isinstance(chosen.get(key), str)}, "reserved": bool(chosen.get("hostname") or chosen.get("tunnel_id"))}

    def gateway_source(self, gateway_settings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Lê a publicação integrada e usa a configuração legada quando ainda ativa."""
        current, legacy = self._gateway_settings() if gateway_settings is None else gateway_settings
        return current if current.get("hostname") or current.get("tunnel_id") else legacy

    @staticmethod
    def _import_alias(entries: dict[str, Any], prefix: str, identifier: str) -> str:
        if prefix not in entries:
            return prefix
        for length in (8, 16, 32):
            candidate = f"{prefix}-{identifier[:length]}"
            if candidate not in entries:
                return candidate
        raise TunnelError("catalog_conflict", "Os aliases reservados para a importação já estão em uso.")

    def import_gateway(self, source: dict[str, Any], domain: str, account_reference: dict[str, str],
                       zone_reference: dict[str, str]) -> dict[str, Any]:
        """Registra a projeção confirmada, preservando v1 e sem habilitar uso externo por importação."""
        account_id, zone_id, hostname = source["account_id"], source["zone_id"], dns_name(source["hostname"])
        imported = False
        with self.transaction() as state:
            if self.gateway_source() != source:
                raise TunnelError("stale_config", "A publicação integrada mudou após a consulta de identidade.")
            self.assert_tunnel_hostname_available(state, hostname)
            account_key = next((key for key, item in state["accounts"].items() if item["account_id"] == account_id), None)
            if account_key is None:
                account_key = self._import_alias(state["accounts"], "gateway-account", account_id)
                state["accounts"][account_key] = {"alias": account_key, "account_id": account_id,
                                                  "gateway_only": True, **account_reference}
                imported = True
            zone_key = next((key for key, item in state["zones"].items() if item["zone_id"] == zone_id), None)
            if zone_key is None:
                zone_key = self._import_alias(state["zones"], "gateway-zone", zone_id)
                state["zones"][zone_key] = {"alias": zone_key, "account": account_key, "zone_id": zone_id,
                                            "domain": domain, "gateway_only": True, **zone_reference}
                imported = True
            zone = state["zones"][zone_key]
            previous = state["hostnames"].get(hostname)
            if (zone["account"] != account_key or zone["domain"] != domain or hostname in state["routes"]
                    or previous and previous["zone"] != zone_key):
                raise TunnelError("catalog_conflict", "O catálogo contém uma identidade incompatível com a publicação integrada.")
            reserved = {"hostname": hostname, "zone": zone_key, "reserved": True}
            if previous != reserved:
                imported = True
                state["hostnames"][hostname] = reserved
        return {"account": account_key, "zone": zone_key, "hostname": hostname,
                "tunnel_id": str(source.get("tunnel_id") or ""), "imported": imported}

    def assert_unreserved(self, *, hostname: str = "", account_id: str = "", tunnel_id: str = "", tunnel_name: str = "") -> None:
        hostname = _hostname_key(hostname)
        for entry in self._gateway_settings():
            gateway_host = _hostname_key(entry.get("hostname"))
            same_account = bool(account_id) and str(entry.get("account_id") or "").lower() == account_id.lower()
            if (hostname and hostname == gateway_host
                    or tunnel_id and tunnel_id.lower() == str(entry.get("tunnel_id") or "").lower()
                    or same_account and tunnel_name and tunnel_name.casefold() == str(entry.get("tunnel_name") or "onmyoji-gateway").casefold()):
                raise TunnelError("gateway_reserved", "A publicação integrada do Gateway usa este hostname ou Tunnel.")

    def status(self) -> dict[str, Any]:
        state = self.read()
        gateway_settings = self._gateway_settings()
        resources = {name: [state[name][key] for key in sorted(state[name])] for name in (*GROUPS.values(), "routes")}
        resources["accounts"] = [
            {**account, "can_delete": not self._account_removal_dependencies(state, key, gateway_settings)}
            for key, account in sorted(state["accounts"].items())
        ]
        resources["zones"] = []
        for key, zone in sorted(state["zones"].items()):
            projected = {**zone, "can_delete": self._zone_removal_blocker(state, key, zone, gateway_settings) is None}
            if legacy_zone_uses_standard_entry(self.root, zone):
                projected["legacy_standard_credential"] = True
            resources["zones"].append(projected)
        return {"revision": state["revision"], **resources, "gateway": self._public_gateway(self.gateway_source(gateway_settings))}

    def origin_ports(self) -> set[int]:
        """Reserva portas de origens autorizadas ao selecionar o transporte RPC."""
        ports = set()
        for origin in self.read()["origins"].values():
            parsed = urlsplit(_origin_url(origin["url"]))
            ports.add(parsed.port or (443 if parsed.scheme == "https" else 80))
        return ports

    @contextmanager
    def transaction(self, revision: int | None = None, *, after_commit: Callable[[], None] | None = None):
        """Grava uma revisão por vez e permite concluir efeitos posteriores sob o mesmo lock."""
        try:
            with initial_installation_lock(self.root, filename="cloudflare-management.lock"):
                state = self.read()
                if revision is not None and (type(revision) is not int or state["revision"] != revision):
                    raise TunnelError("stale_config", "O catálogo Cloudflare mudou. Atualize a consulta e revise os dados.")
                before = json.dumps(state, ensure_ascii=False, sort_keys=True)
                yield state
                if json.dumps(state, ensure_ascii=False, sort_keys=True) != before:
                    state["revision"] += 1
                    write_local_json(self.root, self.path, state)
                    if after_commit is not None:
                        after_commit()
        except InitialSetupError as error:
            raise TunnelError("operation_in_progress", "Outra alteração Cloudflare está em andamento.") from error
        except OSError as error:
            raise TunnelError("catalog_write_failed", "Não foi possível gravar a configuração Cloudflare.") from error

    @staticmethod
    def require(state: dict[str, Any], group: str, key: str) -> dict[str, Any]:
        item = state[group].get(key)
        if item is None:
            raise TunnelError("unknown_resource", "O recurso selecionado não existe no catálogo Cloudflare.")
        return item

    @staticmethod
    def require_operational_tunnel(state: dict[str, Any], key: str) -> dict[str, Any]:
        entry = CloudflareManagementCatalog.require(state, "tunnels", key)
        if entry.get("configuration_pending"):
            raise TunnelError("tunnel_configuration_pending", "Este túnel está apenas cadastrado. A publicação e o conector ainda não foram configurados.")
        if "destination_type" in entry:
            raise TunnelError("managed_tunnel", "Este túnel usa a configuração de hostname e destino. Gerencie sua publicação pelo cadastro de túneis.")
        return entry

    @staticmethod
    def require_registered_tunnel(state: dict[str, Any], key: str) -> dict[str, Any]:
        entry = CloudflareManagementCatalog.require(state, "tunnels", key)
        if entry.get("destination_type") not in ("instance", "forward"):
            raise TunnelError("legacy_tunnel", "Este túnel usa o cadastro legado e é gerenciado pelas ações de conector e rota.")
        return entry

    @staticmethod
    def assert_tunnel_hostname_available(state: dict[str, Any], hostname: str, *, allow_zone: str | None = None,
                                         except_tunnel: str | None = None) -> None:
        hostname = _hostname_key(hostname)
        if hostname and any(key != except_tunnel and _hostname_key(item.get("hostname")) == hostname
                            and (allow_zone is None or item.get("zone") != allow_zone)
                            for key, item in state["tunnels"].items()):
            raise TunnelError("hostname_in_use", "O hostname já está vinculado a outro cadastro de túnel Cloudflare.")

    @staticmethod
    def bound_zone(state: dict[str, Any], settings: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """Obtém a zona e a conta vinculadas à mesma identidade da publicação integrada."""
        zone = CloudflareManagementCatalog.require(state, "zones", settings["catalog_zone_alias"])
        account = CloudflareManagementCatalog.require(state, "accounts", zone["account"])
        if (settings["account_id"] != account["account_id"] or settings["zone_id"] != zone["zone_id"]
                or not within_zone(settings["hostname"], zone["domain"])):
            raise TunnelError("stale_catalog", "A conta ou zona do catálogo mudou. Revise o vínculo da publicação integrada.")
        return zone, account

    @staticmethod
    def credential_reference(params: dict[str, Any]) -> dict[str, str]:
        profile = field(params, "credential_profile", 100)
        entry = field(params, "credential_entry_path", 512)
        if (not re.fullmatch(r"[A-Za-z0-9_-]+", profile) or not entry
                or re.search(r"(?i)bearer\s|(?:^|/)eyJ[A-Za-z0-9_-]{20,}", entry)):
            raise TunnelError("invalid_credential_reference", "Selecione uma entrada KeePass que contenha a senha da API.")
        return {"credential_profile": profile, "credential_entry_path": entry}

    def save(self, kind: str, params: dict[str, Any]) -> dict[str, Any]:
        """Cadastra metadados declarativos. Exige confirmação e referências existentes no catálogo."""
        if kind not in FIELDS or not isinstance(params, dict) or set(params) - FIELDS[kind] - {"confirm", "revision"}:
            raise TunnelError("invalid_arguments", "Parâmetros de cadastro Cloudflare inválidos.")
        if params.get("confirm") is not True:
            raise TunnelError("confirmation_required", "Confirme o salvamento do cadastro Cloudflare.")
        revision = params.get("revision")
        if "revision" in params and type(revision) is not int:
            raise TunnelError("invalid_arguments", "Revisão do catálogo Cloudflare inválida.")
        with self.transaction(revision) as state:
            key, entry = getattr(self, f"_save_{kind}")(state, params)
            state[GROUPS[kind]][key] = entry
        return self.status()

    def register_tunnel(self, params: dict[str, Any]) -> dict[str, Any]:
        """Reserva o hostname e guarda a definição local sem criar DNS ou conector."""
        if not isinstance(params, dict) or set(params) - set(TUNNEL_REGISTRATION_FIELDS):
            raise TunnelError("invalid_arguments", "Parâmetros de cadastro de túnel inválidos.")
        if params.get("confirm") is not True:
            raise TunnelError("confirmation_required", "Confirme o cadastro do túnel Cloudflare.")
        if type(revision := params.get("revision")) is not int or revision < 0:
            raise TunnelError("invalid_arguments", "Atualize a aba antes de cadastrar o túnel.")

        with self.transaction(revision) as state:
            definition = self._registered_tunnel_definition(state, params)
            account_key = definition["account"]
            account = self.require(state, "accounts", account_key)
            key = self._new_tunnel_key(state, definition["hostname"], definition["zone"], account_key, account["account_id"])
            state["tunnels"][key] = {**definition, "alias": key, "name": key, "configuration_pending": True,
                                     "tunnel_id": "", "enabled": False}
        return {"registered": True, "alias": key, "hostname": definition["hostname"]}

    def prepare_registered_tunnel_update(self, state: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        """Valida a próxima definição sem alterar a definição ou os recursos em uso."""
        key = alias(params, "alias")
        previous = self.require_registered_tunnel(state, key)
        definition = self._registered_tunnel_definition(state, params, except_tunnel=key)
        account_key = definition["account"]
        if account_key != previous["account"]:
            if previous.get("tunnel_id"):
                raise TunnelError("tunnel_account_in_use", "O túnel remoto pertence à conta da zona atual. Escolha uma zona da mesma conta ou exclua este cadastro antes de usar outra conta.")
            account = self.require(state, "accounts", account_key)
            if any(item["account"] == account_key and item["name"].casefold() == previous["name"].casefold()
                   for item in state["tunnels"].values()):
                raise TunnelError("tunnel_name_conflict", "A conta da nova zona já tem um túnel com o mesmo nome.")
            self.assert_unreserved(account_id=account["account_id"], tunnel_name=previous["name"])
        entry = {**previous, **definition}
        if definition["destination_type"] == "instance":
            entry.pop("destination_url", None)
        if "origin_windows_service" not in definition and (
            "origin_windows_service" in params or previous.get("destination_url") != definition.get("destination_url")
        ):
            entry.pop("origin_windows_service", None)
        return entry

    def _registered_tunnel_definition(self, state: dict[str, Any], params: dict[str, Any], *,
                                       except_tunnel: str | None = None) -> dict[str, Any]:
        label = field(params, "hostname_label", optional=True)
        if not label.isascii() or not DNS_LABEL.fullmatch(label.lower()):
            raise TunnelError("invalid_hostname_label", "Informe um rótulo DNS com 1 a 63 letras ASCII, números ou hífens, sem hífen nas extremidades.")
        zone_key = alias(params, "zone")
        destination = params.get("destination_type")
        if destination not in ("instance", "forward"):
            raise TunnelError("invalid_destination_type", "Escolha a instância ou o redirecionamento como destino do túnel.")
        target = field(params, "destination_url", 2048, optional=True)
        service = field(params, "origin_windows_service", 128, optional=True)
        if destination == "forward":
            target = _forward_destination(target)
        elif target:
            raise TunnelError("invalid_destination_url", "O endereço de destino se aplica ao redirecionamento para outro servidor.")

        zone = self.require(state, "zones", zone_key)
        account_key = zone["account"]
        self.require(state, "accounts", account_key)
        hostname = dns_name(f"{label.lower()}.{_saved_zone_domain(zone)}")
        self.assert_tunnel_hostname_available(state, hostname, except_tunnel=except_tunnel)
        routes = state["routes"]
        conflicting_hosts = (host for key, host in state["hostnames"].items()
                             if hostname in (_hostname_key(key), _hostname_key(host.get("hostname"))))
        if (any(hostname in (_hostname_key(key), _hostname_key(route.get("hostname"))) for key, route in routes.items())
                or any(host.get("reserved") or host.get("zone") != zone_key for host in conflicting_hosts)):
            raise TunnelError("hostname_in_use", "O hostname já pertence a uma rota, a uma publicação ou a outra zona Cloudflare.")
        self.assert_unreserved(hostname=hostname)
        entry = {"account": account_key, "zone": zone_key, "hostname": hostname, "destination_type": destination}
        if target:
            entry["destination_url"] = target
        if service:
            validate_service_binding(target, service)
            entry["origin_windows_service"] = service
        if "revalidation_interval_minutes" in params:
            entry["revalidation_interval_minutes"] = revalidation_minutes(params)
        return entry

    def _new_tunnel_key(self, state: dict[str, Any], hostname: str, zone: str, account: str, account_id: str) -> str:
        reserved = {key.casefold() for key in state["tunnels"]}
        reserved.update(item["name"].casefold() for item in state["tunnels"].values() if item["account"] == account)
        reserved.update(str(item.get("tunnel_name") or "onmyoji-gateway").casefold() for item in self._gateway_settings()
                        if str(item.get("account_id") or "").lower() == account_id.lower())
        key = hostname.replace(".", "-")
        if len(key) <= 64 and key not in reserved:
            return key
        digest = sha256(f"{zone}/{hostname}".encode("ascii")).hexdigest()
        for length in (16, 32, 57):
            key = "tunnel-" + digest[:length]
            if key not in reserved:
                return key
        raise TunnelError("tunnel_key_conflict", "O hostname não pôde receber uma chave interna disponível no catálogo.")

    def prepare_new_account(self, state: dict[str, Any], params: dict[str, Any]) -> tuple[str, dict[str, str]]:
        """Valida a inclusão antes de verificar ou gravar a credencial no cofre."""
        key = self.assert_new_account_alias(state, params)
        return self._save_account(state, {**params, "alias": key})

    def save_existing_account(self, params: dict[str, Any], revision: int) -> str:
        """Edita a referência de uma conta registrada no catálogo."""
        with self.transaction(revision) as state:
            key = alias(params, "alias")
            previous = state["accounts"].get(key)
            if previous is None:
                raise TunnelError("keepass_validation_required", "Valide a entrada KeePass antes de incluir uma conta Cloudflare.")
            _, entry = self._save_account(state, {"account_id": previous["account_id"], **params})
            state["accounts"][key] = entry
        return key

    def _account_removal_dependencies(self, state: dict[str, Any], key: str,
                                      gateway_settings: list[dict[str, Any]] | None = None) -> list[str]:
        zones = {zone for zone, item in state["zones"].items() if item.get("account") == key}
        tunnels = any(item.get("account") == key for item in state["tunnels"].values())
        dependencies = []
        if zones:
            dependencies.append("zonas")
            settings = self._gateway_settings() if gateway_settings is None else gateway_settings
            if any(item.get("catalog_zone_alias") in zones for item in settings):
                dependencies.append("publicação integrada")
        if tunnels:
            dependencies.append("túneis")
        return dependencies

    def require_account_removable(self, state: dict[str, Any], key: str) -> dict[str, Any]:
        """Retorna uma conta local sem recursos que dependam dela no catálogo."""
        account = self.require(state, "accounts", key)
        dependencies = self._account_removal_dependencies(state, key)
        if dependencies:
            raise TunnelError("account_in_use", "A conta ainda está vinculada a " + ", ".join(dependencies) + ". Remova os vínculos antes de excluí-la.")
        return account

    def _zone_removal_blocker(self, state: dict[str, Any], key: str, zone: dict[str, Any],
                              gateway_settings: list[dict[str, Any]] | None = None) -> str | None:
        if any(item.get("zone") == key for group in ("hostnames", "routes") for item in state[group].values()):
            return "A zona está vinculada a hostnames ou rotas. Remova esses vínculos antes de excluí-la."
        if any(item.get("zone") == key for item in state["tunnels"].values()):
            return "A zona está vinculada a túneis. Remova esses vínculos antes de excluí-la."
        zone_id = str(zone.get("zone_id") or "").lower()
        settings = self._gateway_settings() if gateway_settings is None else gateway_settings
        if any(item.get("catalog_zone_alias") == key or (zone_id and str(item.get("zone_id") or "").lower() == zone_id)
               for item in settings):
            return "A zona está vinculada à publicação integrada. Desvincule a publicação antes de excluí-la."
        return None

    def delete_zone(self, key: str, revision: int) -> None:
        """Remove o cadastro local de uma zona sem dependências.

        Levanta ``zone_in_use`` quando há vínculo a hostnames, rotas ou à
        publicação integrada, inclusive legada. O cofre e o DNS são externos.
        """
        with self.transaction(revision) as state:
            zone = self.require(state, "zones", key)
            blocker = self._zone_removal_blocker(state, key, zone)
            if blocker is not None:
                raise TunnelError("zone_in_use", blocker)
            del state["zones"][key]

    def other_credential_references(self, state: dict[str, Any], key: str) -> Iterator[tuple[str, str]]:
        """Enumera referências de outras contas, zonas e publicações atuais ou legadas."""
        for group in ("accounts", "zones"):
            for entry_key, item in state[group].items():
                if group != "accounts" or entry_key != key:
                    yield item.get("credential_profile", ""), item.get("credential_entry_path", "")
        for item in self._gateway_settings():
            for prefix in ("", "dns_"):
                yield item.get(prefix + "credential_profile", ""), item.get(prefix + "credential_entry_path", "")

    @staticmethod
    def assert_new_account_alias(state: dict[str, Any], params: dict[str, Any]) -> str:
        """Valida a chave normalizada e detecta colisões com aliases legados."""
        key = keepass_alias_slug(field(params, "alias"))
        if not key or len(key) > 64:
            raise TunnelError("invalid_alias", "Informe um alias de conta com letras ou números e até 64 caracteres após a normalização.")
        if any(keepass_alias_slug(existing) == key for existing in state["accounts"]):
            raise TunnelError("duplicate_account_alias", "Já existe uma conta Cloudflare com esse alias.")
        return key

    def _save_account(self, state, params):
        key = alias(params, "alias")
        account_id = field(params, "account_id", 32).lower()
        if not CF_ID.fullmatch(account_id):
            raise TunnelError("invalid_account_id", "Account ID deve ter 32 caracteres hexadecimais.")
        if any(other != key and item["account_id"] == account_id for other, item in state["accounts"].items()):
            raise TunnelError("duplicate_account", "A conta Cloudflare já está cadastrada em outro alias.")
        previous = state["accounts"].get(key)
        if previous and previous["account_id"] != account_id and any(
                item["account"] == key for group in ("zones", "tunnels") for item in state[group].values()):
            raise TunnelError("account_in_use", "Use outro alias para cadastrar um Account ID diferente.")
        return key, {"alias": key, "account_id": account_id, **self.credential_reference(params)}

    def prepare_web_zone(self, state: dict[str, Any], params: dict[str, Any]) -> dict[str, str]:
        """Valida os dados da Web, preservando a chave na edição e derivando a chave na inclusão."""
        domain = dns_name(field(params, "domain", 254))
        zones = state["zones"]
        if "alias" in params:
            key = alias(params, "alias")
            self.require(state, "zones", key)
        else:
            if any(_saved_zone_domain(zone) == domain for zone in zones.values()):
                raise TunnelError("duplicate_zone_domain", "O domínio já está cadastrado no catálogo Cloudflare.")
            key = domain.replace(".", "-")
            if len(key) > 63 or key in zones:
                key = "zone-" + sha256(domain.encode("ascii")).hexdigest()[:58]
                if key in zones:
                    raise TunnelError("zone_key_conflict", "O domínio não pôde receber uma chave interna disponível no catálogo.")
        _, entry = self._save_zone(state, {**params, "alias": key, "domain": domain})
        return entry

    def zone_definition(self, state: dict[str, Any], params: dict[str, Any]) -> dict[str, str]:
        """Valida dados da zona e a fonte do token sem exigir exclusividade de cadastro."""
        account = alias(params, "account")
        self.require(state, "accounts", account)
        domain, zone_id = dns_name(field(params, "domain", 254)), field(params, "zone_id", 32).lower()
        if not CF_ID.fullmatch(zone_id):
            raise TunnelError("invalid_zone_id", "Zone ID deve ter 32 caracteres hexadecimais.")
        entry = {"account": account, "zone_id": zone_id, "domain": domain}
        if "credential_source" in params:
            source = params["credential_source"]
            if source not in ("account", "zone"):
                raise TunnelError("invalid_credential_source", "Escolha o API Token da conta ou uma entrada KeePass própria da zona.")
            entry["credential_source"] = source
            if source == "account":
                return entry
        return {**entry, **self.credential_reference(params)}

    def _save_zone(self, state, params):
        key = alias(params, "alias")
        previous = state["zones"].get(key, {})
        if "credential_source" in previous and "credential_source" not in params:
            # Um cliente legado sempre informa uma referência própria; mantenha a seleção explícita.
            params = {**params, "credential_source": "zone"}
        entry = {"alias": key, **self.zone_definition(state, params)}
        domain, zone_id = entry["domain"], entry["zone_id"]
        if any(other != key and item["zone_id"] == zone_id for other, item in state["zones"].items()):
            raise TunnelError("duplicate_zone", "O Zone ID já está cadastrado para outra zona Cloudflare.")
        previous_domain = _saved_zone_domain(previous) if previous else ""
        if previous_domain != domain and any(_saved_zone_domain(item) == domain for item in state["zones"].values()):
            raise TunnelError("duplicate_zone_domain", "O domínio já está cadastrado no catálogo Cloudflare.")
        if previous and (previous_domain != domain or any(previous[name] != entry[name] for name in ("account", "zone_id"))):
            if (any(item.get("zone") == key for group in ("hostnames", "routes", "tunnels") for item in state[group].values())
                    or any(settings.get("catalog_zone_alias") == key for settings in self._gateway_settings())):
                raise TunnelError("zone_in_use", "A zona está vinculada a hostnames, rotas, túneis ou à publicação integrada. Desvincule esses recursos antes de alterar o domínio, o Zone ID ou a conta.")
        return key, entry

    def _save_hostname(self, state, params):
        hostname, zone = dns_name(field(params, "hostname", 254)), alias(params, "zone")
        entry = self.require(state, "zones", zone)
        self.assert_unreserved(hostname=hostname)
        self.assert_tunnel_hostname_available(state, hostname, allow_zone=zone)
        if not within_zone(hostname, entry["domain"]):
            raise TunnelError("zone_mismatch", "O hostname informado está fora do domínio da zona cadastrada.")
        previous = state["hostnames"].get(hostname)
        if previous and previous["zone"] != zone and hostname in state["routes"]:
            raise TunnelError("hostname_in_use", "Retire a rota publicada antes de alterar sua zona.")
        return hostname, {"hostname": hostname, "zone": zone}

    def _save_origin(self, state, params):
        key = alias(params, "alias")
        url = _origin_url(field(params, "url", 2048))
        previous = state["origins"].get(key)
        if previous and previous["url"] != url and any(route["origin"] == key for route in state["routes"].values()):
            raise TunnelError("origin_in_use", "Cadastre outro alias de origem e altere o destino pela prévia da rota.")
        return key, {"alias": key, "url": url}

    def _save_tunnel(self, state, params):
        key, account = alias(params, "alias"), alias(params, "account")
        account_data = self.require(state, "accounts", account)
        name = field(params, "name", 100)
        previous = state["tunnels"].get(key, {})
        if "destination_type" in previous:
            code = "tunnel_configuration_pending" if previous.get("configuration_pending") else "managed_tunnel"
            raise TunnelError(code, "Este túnel pertence ao novo cadastro de túneis Cloudflare.")
        tunnel_id = field(params, "tunnel_id", 36, optional=True).lower() or previous.get("tunnel_id", "")
        if tunnel_id and not TUNNEL_ID.fullmatch(tunnel_id):
            raise TunnelError("invalid_tunnel_id", "Tunnel ID deve ser um UUID Cloudflare.")
        if previous.get("tunnel_id") and any(previous[field] != value for field, value in (("tunnel_id", tunnel_id), ("account", account), ("name", name))):
            raise TunnelError("tunnel_in_use", "Use outro alias para cadastrar um Tunnel com outra identidade.")
        if any(other != key and item["account"] == account and (item["name"].casefold() == name.casefold()
                or tunnel_id and item["tunnel_id"] == tunnel_id) for other, item in state["tunnels"].items()):
            raise TunnelError("duplicate_tunnel", "Já há um Tunnel com esse nome ou ID nesta conta.")
        self.assert_unreserved(account_id=account_data["account_id"], tunnel_id=tunnel_id, tunnel_name=name)
        return key, {"alias": key, "account": account, "name": name, "tunnel_id": tunnel_id, "enabled": previous.get("enabled", False)}

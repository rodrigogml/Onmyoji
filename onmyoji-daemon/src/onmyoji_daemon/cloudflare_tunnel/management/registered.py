"""Reconciliador dos túneis dedicados a um hostname cadastrado na Web UI."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from math import ceil
from pathlib import Path
import re
import threading
import time
from time import time as wall_time
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from ..client import CloudflareHTTPError, validated_ingress
from ..configuration import TunnelDefinition, write_local_json
from ..exception import TunnelError
from .catalog import (
    ALIAS, CF_ID, DEFAULT_REVALIDATION_MINUTES, TUNNEL_ID, CloudflareManagementCatalog, _origin_url,
    revalidation_minutes,
)
from .connectors import Connectors, executable_status
from .health import check_http, validate_origin_address
from .origin_service import start_stopped_service, validate_service_binding
from .remote import FALLBACK, change_route, confirm_configuration, confirm_dns, credential_client, dns_snapshot, route_rule, rule_matches, signature
from .routes import RouteOperations


DEFAULT_REVALIDATION_SECONDS = DEFAULT_REVALIDATION_MINUTES * 60
ORIGIN_START_GRACE = 10
ORIGIN_START_INTERVAL = 60
LOG = logging.getLogger(__name__)
REPAIR_LIFETIME = 300
MAX_REPAIRS = 256
PUBLIC_DNS_RECHECK_SECONDS = 300
TLS_GUIDANCE = {
    "tls_name_mismatch": "Confira se o certificado em uso cobre o nome TLS da origem. Para a Web UI, confira o certificado do lançador.",
    "tls_certificate_invalid": "Confira a validade do certificado e a cadeia de confiança da origem.",
    "tls_handshake_failed": "Confira se a porta da origem serve HTTPS e se a negociação TLS está disponível.",
}
OWNERSHIP_ERRORS = {"gateway_only", "tunnel_ownership_unknown", "unsupported_remote_tunnel",
                    "ingress_conflict", "dns_conflict", "zone_mismatch", "invalid_ingress", "invalid_origin", "origin_loop",
                    "panel_origin_unavailable", "panel_origin_ambiguous", "tunnel_name_conflict"}


@dataclass
class Observation:
    next_attempt: float = 0
    failures: int = 0
    error: TunnelError | None = None
    failed_step: str = ""
    origin_url: str = ""
    public_https_state: str = "pending"
    origin_health: dict[str, Any] | None = None
    origin_recovery: str | None = None
    binding: tuple[str, str] | None = None
    refused_since: float | None = None
    next_origin_start: float = 0


@dataclass(frozen=True)
class Repair:
    tunnel: str
    revision: int
    action: str
    expires_at: float
    evidence: Any = None


class RegisteredTunnels:
    """Conserva a identidade da publicação e executa correções aprovadas para aquele cadastro."""

    def __init__(self, catalog: CloudflareManagementCatalog, routes: RouteOperations, connectors: Connectors,
                 directory: Path, stopped: threading.Event, *, busy: Callable[[], bool]):
        self.catalog, self.routes, self.connectors = catalog, routes, connectors
        self.directory = directory / "registered-tunnels"
        self.stopped, self.busy = stopped, busy
        self.serial = threading.RLock()
        self.observation_lock = threading.Lock()
        self.observed: dict[str, Observation] = {}
        self.repairs: dict[str, Repair] = {}
        self.wake = threading.Event()
        self.worker = threading.Thread(target=self._monitor, daemon=True, name="onmyoji-registered-tunnels")
        self.worker.start()

    def _path(self, key: str) -> Path:
        if not ALIAS.fullmatch(key):
            raise TunnelError("invalid_alias", "O alias do túnel cadastrado é inválido.")
        return self.directory / f"{key}.json"

    def _read(self, key: str) -> dict[str, Any] | None:
        invalid = TunnelError("tunnel_ownership_unknown", "O histórico de propriedade deste túnel não pôde ser confirmado.")
        path = self._path(key)
        try:
            if path.resolve() != path:
                raise invalid
            with path.open("rb") as source:
                journal = json.loads(source.read(16_385))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as error:
            raise invalid from error
        if (not isinstance(journal, dict) or journal.get("schema_version") != 1 or journal.get("alias") != key
                or not CF_ID.fullmatch(str(journal.get("account_id", ""))) or type(journal.get("deleting")) is not bool
                or "publication" not in journal or type(journal.get("retired", False)) is not bool
                or not re.fullmatch(r"Onmyoji-route:[a-f0-9]{32}", str(journal.get("marker", "")))
                or not isinstance(journal.get("name"), str) or not isinstance(journal.get("tunnel_id"), str)
                or journal["tunnel_id"] and not TUNNEL_ID.fullmatch(journal["tunnel_id"])):
            raise invalid
        publication = journal.get("publication")
        if publication is not None and (not journal["tunnel_id"] or not isinstance(publication, dict)
                or not isinstance(publication.get("hostname"), str) or not ALIAS.fullmatch(str(publication.get("zone", "")))
                or not CF_ID.fullmatch(str(publication.get("zone_id", ""))) or not isinstance(publication.get("dns_id"), str)
                or publication["dns_id"] and not CF_ID.fullmatch(publication["dns_id"])
                or not isinstance(publication.get("rule"), dict)
                or publication["rule"].get("hostname") != publication["hostname"]):
            raise invalid
        return journal

    def _write(self, journal: dict[str, Any]) -> None:
        try:
            write_local_json(self.catalog.root, self._path(journal["alias"]), journal)
        except OSError as error:
            raise TunnelError("tunnel_state_write_failed", "Não foi possível gravar o histórico remoto do túnel.") from error

    def _identity(self, state, entry, journal):
        account = self.catalog.require(state, "accounts", entry["account"])
        identifier = entry.get("tunnel_id") or ""
        if (journal is None and identifier or journal is not None and
                (journal["account_id"] != account["account_id"] or journal["name"] != entry["name"]
                 or identifier and journal["tunnel_id"] != identifier)):
            raise TunnelError("tunnel_ownership_unknown", "A origem do Tunnel ID não pertence a este cadastro da instância.")
        if account.get("gateway_only"):
            raise TunnelError("gateway_only", "Confirme credenciais próprias de conta e zona para publicar este túnel.")
        return account

    def _definition(self, state, entry, account, journal, publication=None):
        host = entry["hostname"] if publication is None else publication["hostname"]
        zone = self.catalog.require(state, "zones", entry["zone"] if publication is None else publication["zone"])
        identifier = journal["tunnel_id"] if journal else ""
        if (zone["account"] != entry["account"] or publication is not None and zone["zone_id"] != publication["zone_id"]):
            raise TunnelError("zone_mismatch", "A zona da publicação possui outra identidade no catálogo.")
        if zone.get("gateway_only"):
            raise TunnelError("gateway_only", "Confirme credenciais próprias de conta e zona para publicar este túnel.")
        return TunnelDefinition(account["account_id"], zone["zone_id"], host, identifier, entry["name"]), zone

    def _origin(self, state, entry):
        if entry["destination_type"] == "forward":
            url = _origin_url(entry["destination_url"])
            self.routes.validate_origin(url)
            host = (urlsplit(url).hostname or "").rstrip(".")
            if (host in state["hostnames"] or host in state["routes"]
                    or any(tunnel.get("hostname") == host for tunnel in state["tunnels"].values())):
                raise TunnelError("origin_loop", "O destino não pode apontar para uma publicação Cloudflare desta instância.")
            return {"url": url}
        from ...web_panel_origin import PanelOriginError, read_panel_origin

        try:
            panel = read_panel_origin(self.catalog.root, verify_identity=True)
            return {**panel, "public_host": entry["hostname"]}
        except PanelOriginError as error:
            raise TunnelError(error.code, str(error)) from error

    @staticmethod
    def _rule(hostname, origin):
        rule = route_rule(hostname, origin["url"])
        for source, option in (("public_host", "httpHostHeader"), ("ca_file", "caPool"), ("server_name", "originServerName")):
            if origin.get(source):
                rule["originRequest"][option] = origin[source]
        return rule

    def _desired_rule(self, hostname, origin, publication):
        if publication and publication.get("adopted_origin") == self._fingerprint(origin):
            return publication["rule"]
        return self._rule(hostname, origin)

    def _record(self, key, *, error: TunnelError | None = None, origin: str = "", public_https_state: str = "pending",
                interval: float = DEFAULT_REVALIDATION_SECONDS, retry_limit: float = 300, origin_health: dict | None = None,
                failed_step: str = ""):
        with self.observation_lock:
            item = self.observed.setdefault(key, Observation())
            previous_origin = item.origin_health
            if origin_health and origin_health["state"] == "error" and (
                not previous_origin or previous_origin.get("detail") != origin_health.get("detail")
            ):
                LOG.warning("A sondagem da origem de %s falhou (%s).", key,
                            error.code if error else "origin_http_unhealthy")
            elif origin_health and origin_health["state"] == "ok" and previous_origin and previous_origin["state"] == "error":
                LOG.info("A origem HTTP(S) de %s voltou a responder.", key)
            item.failures = item.failures + 1 if error else 0
            item.next_attempt = time.monotonic() + (min(interval, retry_limit, 5 * 2 ** min(item.failures, 6)) if error else interval)
            item.error = error
            item.failed_step = failed_step
            item.public_https_state = public_https_state
            item.origin_health = origin_health
            if origin:
                item.origin_url = origin

    def status(self, entry, connector):
        key = entry["alias"]
        with self.observation_lock:
            item = self.observed.get(key, Observation())
            error, origin, https = item.error, item.origin_url, item.public_https_state
            origin_health, origin_recovery = item.origin_health, item.origin_recovery
            next_attempt = item.next_attempt
        try:
            journal = self._read(key)
        except TunnelError as failure:
            journal = None
            error = failure
        if journal and journal.get("retired") and not entry["tunnel_id"]:
            journal = None
        pending_delete = bool(journal and journal["deleting"])
        active = bool(entry["enabled"])
        if error is not None:
            state = "degraded" if active and connector["connected"] else "error"
        elif pending_delete or not active and journal and journal["publication"] is not None:
            state = "pending"
        elif not active:
            state = "inactive"
        elif connector["connected"] and https == "ok" and not entry["configuration_pending"]:
            state = "active"
        else:
            state = "pending"
        if not origin and journal and journal["publication"]:
            origin = journal["publication"]["rule"].get("service", "")
        return {"active": active, "operational_state": state, "operational_error_code": error.code if error else None,
                "operational_error": str(error) if error else None if connector["connected"] else connector.get("last_error"),
                "origin_url": origin, "delete_pending": pending_delete, "public_https_state": https,
                "revalidation_interval_minutes": entry.get("revalidation_interval_minutes", DEFAULT_REVALIDATION_MINUTES),
                "revalidation_in_seconds": ceil(max(0.0, next_attempt - time.monotonic())) if active and not pending_delete else None,
                "origin_health": origin_health if active else None, "origin_recovery": origin_recovery if active else None}

    @staticmethod
    def _probe_origin(entry, origin, *, timeout=3):
        server_name = origin.get("server_name") or ""
        check = check_http(origin["url"], "Origem HTTP(S)", ca_file=origin.get("ca_file", ""),
                           host_header=origin.get("public_host") or entry["hostname"],
                           server_name=server_name, timeout=timeout)
        if server_name:
            check["tls_server_name"] = server_name
        return check

    def _recover_origin(self, entry, origin: str, refused: bool, *, automatic: bool):
        key = entry["alias"]
        name = entry.get("origin_windows_service")
        binding = (origin, name) if name else None
        now = time.monotonic()
        with self.observation_lock:
            observation = self.observed.setdefault(key, Observation())
            if observation.binding != binding:
                observation.binding = binding
                observation.refused_since = None
                observation.next_origin_start = 0
                observation.origin_recovery = None
            if not refused or binding is None:
                observation.refused_since = None
                observation.origin_recovery = None
                return
            if observation.refused_since is None:
                observation.refused_since = now
            if (not automatic or self.stopped.is_set() or now < observation.next_origin_start
                    or now - observation.refused_since < ORIGIN_START_GRACE):
                return
            observation.next_origin_start = now + ORIGIN_START_INTERVAL
        try:
            validate_service_binding(origin, name)
            action = start_stopped_service(name)
        except TunnelError:
            action = "invalid_binding"
        with self.observation_lock:
            if observation.origin_recovery != action or action == "start_requested":
                LOG.info("Recuperação da origem de %s: %s.", key, action)
            observation.origin_recovery = action

    def _public_health(self, entry, origin, *, automatic: bool, interval: float):
        key = entry["alias"]
        if not entry["enabled"]:
            self._recover_origin(entry, "", False, automatic=False)
            self._record(key)
            return
        url = origin["url"]
        local = self._probe_origin(entry, origin, timeout=2)
        refused = local.get("error_code") == "tcp_connection_refused"
        self._recover_origin(entry, url, refused, automatic=automatic)
        public = (check_http("https://" + entry["hostname"], "HTTPS público", public=True, timeout=2, max_addresses=1)
                  if self.connectors.status(key)["connected"] else {"state": "pending"})
        if local["state"] == "error":
            code = "origin_connection_refused" if refused else local.get("error_code", "origin_http_unhealthy")
            message = "A origem recusou a conexão TCP." if refused else f"Falha na origem HTTP(S). {local['detail']}"
            self._record(key, origin=url, error=TunnelError(code, message), public_https_state=public["state"],
                         interval=interval, retry_limit=15, origin_health=local)
            return
        error = TunnelError("public_https_unhealthy", public["detail"]) if public["state"] == "error" else None
        self._record(key, origin=url, error=error, public_https_state=public["state"],
                     interval=10 if public["state"] == "pending" else interval,
                     origin_health=local)

    def _owned_dns(self, client, definition, journal, publication):
        record = client.inspect_dns(definition, definition.tunnel_id)
        current = dns_snapshot(record)
        if current is not None and publication.get("adopted_dns") == self._dns_fingerprint(record):
            return current
        if current is not None and (current["managed_marker"] != journal["marker"] or
                                   publication["dns_id"] and current["id"] != publication["dns_id"]):
            raise TunnelError("dns_conflict", "O CNAME existente não pertence à publicação registrada deste túnel.")
        return current

    @staticmethod
    def _owned_ingress(client, definition, rule, pending=None):
        configuration = client.get_configuration(definition)["config"]
        current = RegisteredTunnels._dedicated_rule(configuration, definition.hostname)
        if current is not None and not any(expected is not None and rule_matches(expected, current) for expected in (rule, pending)):
            raise TunnelError("ingress_conflict", "O ingress contém regras que não correspondem à publicação registrada deste túnel.")
        return configuration, current

    @staticmethod
    def _dedicated_rule(configuration, hostname):
        ingress = validated_ingress(configuration)
        named = ingress[:-1]
        if (not ingress or not rule_matches(FALLBACK, ingress[-1]) or len(named) > 1
                or named and (named[0].get("hostname") != hostname or named[0].get("path"))
                or not RegisteredTunnels._empty_configuration({**configuration, "ingress": [FALLBACK]})):
            raise TunnelError("ingress_conflict", "O ingress possui regras ou opções fora da publicação dedicada a este hostname.")
        return named[0] if named else None

    @staticmethod
    def _empty_configuration(configuration):
        return signature(configuration) in {
            signature({"ingress": [FALLBACK]}), signature({"ingress": [FALLBACK], "warp-routing": {"enabled": False}}),
        }

    @staticmethod
    def _fingerprint(value):
        return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @classmethod
    def _dns_fingerprint(cls, record):
        return cls._fingerprint({key: record.get(key) for key in ("id", "type", "name", "content", "proxied", "comment")})

    @staticmethod
    def _stale_repair():
        return TunnelError("stale_repair", "A correção expirou ou o estado mudou após o diagnóstico. Execute o diagnóstico novamente.")

    def _replaceable_cname(self, state, entry, definition, client, dns, journal, publication):
        record = dns.exact_cname(definition)
        if record is None or record.get("proxiable") is False:
            return None
        saved = dns_snapshot(record)
        if (publication and publication["dns_id"] == saved["id"] and saved["managed_marker"] == journal["marker"]):
            return record
        # Um marcador diferente protege publicações gerenciadas por outro cadastro ou instância.
        if saved["managed_marker"] or any(route.get("hostname") == definition.hostname for route in state["routes"].values()):
            return None
        content = record["content"].lower().rstrip(".")
        target, valid_suffix, extra = content.partition(".cfargotunnel.com")
        if not valid_suffix or extra or not TUNNEL_ID.fullmatch(target):
            return None
        if any(other["tunnel_id"] == target and other["alias"] != entry["alias"] for other in state["tunnels"].values()):
            return None
        try:
            return record if client.managed_tunnel_available(definition.account_id, target) else None
        except TunnelError:
            return None

    def _withdraw(self, state, entry, account, journal, progress):
        publication = journal["publication"]
        if publication is None:
            return
        definition, zone = self._definition(state, entry, account, journal, publication)
        tunnel_client, dns_client = self.routes._clients(account, zone)
        exists = tunnel_client.tunnel_exists(definition.account_id, definition.tunnel_id, definition.tunnel_name)
        current = self._owned_dns(dns_client, definition, journal, publication)
        if exists:
            config, observed = self._owned_ingress(tunnel_client, definition, publication["rule"], publication.get("pending_rule"))
            desired = change_route(config, definition.hostname, observed, None)
        if current is not None:
            progress("retirando o CNAME criado pela instância")
            dns_client.delete_route_dns(definition, current)
            confirm_dns(dns_client, definition, None)
        if exists and signature(config) != signature(desired):
            progress("retirando o ingress criado pela instância")
            tunnel_client.set_configuration(definition, {"config": desired}, True)
            confirm_configuration(tunnel_client, definition, desired)
        journal["publication"] = None
        self._write(journal)

    def _publish(self, state, entry, account, journal, origin, progress, dns_repair=None):
        definition, zone = self._definition(state, entry, account, journal)
        publication = journal["publication"]
        rule = self._desired_rule(definition.hostname, origin, publication)
        if entry["destination_type"] != "forward" and (publication is None or rule != publication["rule"]):
            progress("origin", "validando HTTPS da Web UI antes de aplicar o ingress")
            check = self._probe_origin(entry, origin)
            if check["state"] == "error":
                raise TunnelError(check.get("error_code", "origin_http_unhealthy"), check["detail"])
        progress("zone")
        tunnel_client, dns_client = self.routes._clients(account, zone)
        if dns_repair is not None:
            progress("dns")
            candidate = self._replaceable_cname(state, entry, definition, tunnel_client, dns_client, journal, publication)
            if candidate is None or self._fingerprint(candidate) != dns_repair:
                try:
                    already_restored = publication and self._owned_dns(dns_client, definition, journal, publication)
                except TunnelError as error:
                    if error.code != "dns_conflict":
                        raise
                    already_restored = False
                if not already_restored:
                    raise self._stale_repair()
                dns_repair = None  # Outra operação já restaurou o registro gerenciado.
        if not definition.tunnel_id:
            progress("dns")
            if dns_repair is None and dns_client.dns_records(definition):
                raise TunnelError("dns_conflict", "O hostname já possui DNS e nenhum registro será adotado automaticamente.")
            progress("ingress")
            if tunnel_client.tunnels(definition.account_id, name=definition.tunnel_name):
                raise TunnelError("tunnel_name_conflict", "Já existe um túnel com esse nome na conta. Nenhum túnel foi adotado.")
            progress("ingress", "criando o túnel Cloudflare dedicado")
            journal["tunnel_id"] = tunnel_client.create(definition.account_id, definition.tunnel_name)
            self._write(journal)
            definition, _zone = self._definition(state, entry, account, journal)
        else:
            progress("ingress")
            tunnel_client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
        new = publication is None
        if new:
            publication = {"zone": entry["zone"], "zone_id": zone["zone_id"], "hostname": definition.hostname,
                           "rule": rule, "dns_id": ""}
        progress("dns")
        current = self._owned_dns(dns_client, definition, journal, publication) if dns_repair is None else None
        progress("ingress")
        configuration, observed = self._owned_ingress(tunnel_client, definition, None if new else publication["rule"],
                                                      publication.get("pending_rule"))
        if new and current is not None:
            progress("dns")
            raise TunnelError("dns_conflict", "Já existe um CNAME para o hostname e ele não será adotado.")
        desired = change_route(configuration, definition.hostname, observed, rule)
        if new:
            journal["publication"] = publication
            self._write(journal)
        if signature(configuration) != signature(desired):
            publication["pending_rule"] = rule
            self._write(journal)
            progress("ingress", "aplicando o ingress do túnel")
            tunnel_client.set_configuration(definition, {"config": desired}, True)
            confirm_configuration(tunnel_client, definition, desired)
        if publication["rule"] != rule or "pending_rule" in publication:
            publication["rule"] = rule
            publication.pop("pending_rule", None)
            publication.pop("adopted_origin", None)
            self._write(journal)
        dns_changed = dns_repair is not None or current is None
        if dns_repair is not None:
            progress("dns", "redirecionando somente o CNAME confirmado")
            publication["dns_id"] = candidate["id"]
            self._write(journal)
            current = dns_client.replace_route_cname(definition, candidate, journal["marker"])
        elif current is None:
            if publication["dns_id"]:
                publication["dns_id"] = ""
                self._write(journal)
            progress("dns", "publicando o CNAME gerenciado")
            current = dns_client.create_route_dns(definition, journal["marker"])
            confirm_dns(dns_client, definition, current)
        if dns_changed:
            publication["dns_changed_at"] = wall_time()
        if dns_changed or publication["dns_id"] != current["id"]:
            publication["dns_id"] = current["id"]
            self._write(journal)
        entry.update(tunnel_id=definition.tunnel_id, configuration_pending=False)
        if publication.get("adopted_origin"):
            options = rule.get("originRequest") or {}
            return {"url": rule["service"], "ca_file": options.get("caPool"),
                    "server_name": options.get("originServerName"), "public_host": options.get("httpHostHeader")}
        return origin

    def adopt(self, params: dict[str, Any], progress) -> dict[str, Any]:
        """Inscreve um túnel dedicado já publicado após conferir suas identidades.

        Conflitos de catálogo, ingress ou DNS interrompem a adoção antes de
        gravar o vínculo. A adoção preserva o Tunnel ID e os recursos remotos.
        """
        identifier = params.get("tunnel_id", "")
        if not isinstance(identifier, str) or not TUNNEL_ID.fullmatch(identifier):
            raise TunnelError("invalid_tunnel_id", "Informe o Tunnel ID existente na Cloudflare.")
        with self.serial, self.catalog.transaction(params.get("revision")) as state:
            entry = self.catalog._registered_tunnel_definition(state, params)
            account = self.catalog.require(state, "accounts", entry["account"])
            zone = self.catalog.require(state, "zones", entry["zone"])
            if account.get("gateway_only") or zone.get("gateway_only"):
                raise TunnelError("unverified_credentials", "Confirme as credenciais da conta e da zona em Cloudflare antes de adotar.")
            client, dns = self.routes._clients(account, zone)
            progress("conferindo a identidade remota do túnel e seu CNAME")
            remote = client.inspect_inventory_tunnel(account["account_id"], identifier)
            name = remote["name"]
            if any(other.get("tunnel_id") == identifier or (
                other["account"] == entry["account"] and other["name"].casefold() == name.casefold()
            ) for other in state["tunnels"].values()):
                raise TunnelError("tunnel_in_use", "O túnel já pertence a outro cadastro local.")
            client.check_tunnel(account["account_id"], identifier, name)
            definition = TunnelDefinition(account["account_id"], zone["zone_id"], entry["hostname"], identifier, name)
            record = dns.inspect_dns(definition, identifier)
            snapshot = dns_snapshot(record)
            if snapshot is None or snapshot["managed_marker"] or record.get("proxied") is not True:
                raise TunnelError("dns_conflict", "A adoção exige o CNAME proxied deste túnel sem vínculo com outro cadastro.")
            rule = self._dedicated_rule(client.get_configuration(definition)["config"], definition.hostname)
            origin = self._origin(state, entry)
            target = urlsplit((rule or {}).get("service", ""))
            local = urlsplit(origin["url"])
            same_origin = target == local
            if entry["destination_type"] == "instance":
                same_origin = (target.scheme == "https" and target.hostname in {"localhost", "127.0.0.1", "::1"}
                               and target.port == local.port and not target.username and not target.password
                               and target.path in ("", "/") and not target.query and not target.fragment)
            if not same_origin:
                raise TunnelError("ingress_conflict", "A rota publicada precisa apontar para o destino escolhido no formulário.")
            options = rule.get("originRequest") or {}
            if not isinstance(options, dict) or (target.scheme == "https" and options.get("noTLSVerify") is True):
                raise TunnelError("invalid_ingress", "Habilite a verificação TLS da origem atual para adotar o túnel.")
            key = self.catalog._new_tunnel_key(state, entry["hostname"], entry["zone"], entry["account"])
            publication = {"hostname": definition.hostname, "zone": entry["zone"], "zone_id": definition.zone_id,
                           "rule": rule, "dns_id": snapshot["id"], "adopted_dns": self._dns_fingerprint(record),
                           "adopted_origin": self._fingerprint(origin)}
            journal = {"schema_version": 1, "alias": key, "account_id": definition.account_id, "name": name,
                       "tunnel_id": identifier, "marker": f"Onmyoji-route:{uuid4().hex}", "publication": publication,
                       "deleting": False}
            previous = self._read(key)
            if previous is not None and {**journal, "marker": previous["marker"]} != previous:
                raise TunnelError("tunnel_ownership_unknown", "Outro histórico local usa a chave deste hostname.")
            if previous is None:
                self._write(journal)
            state["tunnels"][key] = {**entry, "alias": key, "name": name, "tunnel_id": identifier,
                                     "enabled": True, "configuration_pending": False}
        self.connectors.set_registered_ready(key, identifier)
        self.wake.set()
        return {"registered": True, "alias": key, "hostname": definition.hostname}

    def reconcile(self, key, progress=lambda _message: None, *, revision=None, dns_repair=None, automatic=False):
        """Atualiza o estado remoto e agenda novamente em caso de falha."""
        with self.serial:
            origin = {}
            interval = DEFAULT_REVALIDATION_SECONDS
            failed_step = ""

            def report(step, message=None):
                nonlocal failed_step
                failed_step = step
                if message:
                    progress(message)

            try:
                if self.stopped.is_set():
                    raise TunnelError("service_stopping", "O serviço Cloudflare está encerrando.")
                with self.catalog.transaction(revision) as state:
                    entry = self.catalog.require_registered_tunnel(state, key)
                    journal = self._read(key)
                    if journal and journal.get("retired") and not entry["tunnel_id"]:
                        journal = None
                    if journal and journal["deleting"]:
                        return entry
                    if not entry["enabled"]:
                        if journal and journal["publication"]:
                            self._withdraw(state, entry, self._identity(state, entry, journal), journal, progress)
                    else:
                        interval = revalidation_minutes(entry) * 60
                        report("zone")
                        account = self._identity(state, entry, journal)
                        report("connector")
                        if not executable_status(self.catalog)["cloudflared_available"]:
                            raise TunnelError("executable_missing", "Selecione ou instale cloudflared para conectar o túnel.")
                        report("origin")
                        origin = self._origin(state, entry)
                        if entry["destination_type"] == "forward":
                            validate_origin_address(origin["url"])
                        if journal is None:
                            journal = {"schema_version": 1, "alias": key, "account_id": account["account_id"], "name": entry["name"],
                                       "tunnel_id": "", "marker": f"Onmyoji-route:{uuid4().hex}", "publication": None, "deleting": False}
                            self._write(journal)
                        publication = journal["publication"]
                        if publication is not None and (publication["hostname"], publication["zone"]) != (entry["hostname"], entry["zone"]):
                            if dns_repair is not None:
                                raise self._stale_repair()
                            self._withdraw(state, entry, account, journal, progress)
                        origin = self._publish(state, entry, account, journal, origin, report, dns_repair=dns_repair)
                self.connectors.set_registered_ready(key, entry["tunnel_id"] if entry["enabled"] else "")
                self._public_health(entry, origin, automatic=automatic, interval=interval)
                return entry
            except (TunnelError, OSError) as failure:
                error = failure if isinstance(failure, TunnelError) else TunnelError("tunnel_reconcile_failed", "Não foi possível reconciliar o túnel Cloudflare.")
                if error.code not in {"stale_config", "stale_repair"}:
                    self._record(key, error=error, origin=origin.get("url", ""), interval=interval,
                                 retry_limit=10 if error.code == "panel_origin_unavailable" else 300,
                                 failed_step=failed_step)
                if error.code in OWNERSHIP_ERRORS:
                    self.connectors.set_registered_ready(key)
                raise error

    def change(self, action, key, params, progress):
        with self.serial:
            journal = self._read(key)
            if journal and journal.get("retired") and not self.catalog.require_registered_tunnel(self.catalog.read(), key)["tunnel_id"]:
                journal = None
            if journal and journal["deleting"] and action != "delete-registered-tunnel":
                raise TunnelError("tunnel_delete_pending", "Conclua a exclusão já iniciada deste túnel.")
            if action == "delete-registered-tunnel":
                try:
                    return self._delete(key, params["revision"], journal, progress)
                except TunnelError as error:
                    if error.code != "stale_config":
                        self._record(key, error=error)
                    raise
            with self.catalog.transaction(params["revision"]) as state:
                entry = self.catalog.require_registered_tunnel(state, key)
                changed = True
                if action == "update-registered-tunnel":
                    replacement = self.catalog.prepare_registered_tunnel_update(state, params)
                    if replacement == entry:
                        return {"alias": key, "hostname": entry["hostname"], "active": entry["enabled"]}
                    if all(entry.get(field) == replacement.get(field) for field in
                           ("account", "zone", "hostname", "destination_type", "destination_url", "mini_app")):
                        state["tunnels"][key] = replacement
                        self._advance_monitor(key)
                        return {"alias": key, "hostname": entry["hostname"], "active": entry["enabled"]}
                    if replacement["destination_type"] == "forward":
                        self._origin(state, replacement)
                    if journal and journal["tunnel_id"] and replacement["account"] != entry["account"]:
                        raise TunnelError("tunnel_account_in_use", "O túnel remoto pertence à conta atual. Escolha uma zona da mesma conta.")
                    publication = journal["publication"] if journal else None
                    if publication is not None and (publication["hostname"], publication["zone"]) != (
                        replacement["hostname"], replacement["zone"]
                    ):
                        self._withdraw(state, entry, self._identity(state, entry, journal), journal, progress)
                    if journal and not journal["tunnel_id"] and replacement["account"] != entry["account"]:
                        self._path(key).unlink(missing_ok=True)
                    entry = replacement
                    state["tunnels"][key] = entry
                else:
                    changed = entry["enabled"] != params["active"]
                    entry["enabled"] = params["active"]
                if changed:
                    entry["configuration_pending"] = True
            if changed:
                self.connectors.set_registered_ready(key)
            self.reconcile(key, progress)
            return {"alias": key, "hostname": entry["hostname"], "active": entry["enabled"]}

    def _delete(self, key, revision, journal, progress):
        with self.catalog.transaction(revision) as state:
            entry = self.catalog.require_registered_tunnel(state, key)
            if journal is None and entry["tunnel_id"]:
                raise TunnelError("tunnel_ownership_unknown", "Não foi possível comprovar a propriedade do Tunnel ID.")
            entry.update(enabled=False, configuration_pending=True)
        self.connectors.set_registered_ready(key)
        with self.catalog.transaction() as state:
            entry = self.catalog.require_registered_tunnel(state, key)
            if journal is not None and journal["tunnel_id"]:
                account = self._identity(state, entry, journal)
                journal["deleting"] = True
                self._write(journal)
                self._withdraw(state, entry, account, journal, progress)
                definition, _zone = self._definition(state, entry, account, journal)
                client = credential_client(self.routes.credentials, account)
                if client.tunnel_exists(definition.account_id, definition.tunnel_id, definition.tunnel_name):
                    configuration, _observed = self._owned_ingress(client, definition, None)
                    if not self._empty_configuration(configuration):
                        raise TunnelError("ingress_conflict", "O túnel mantém configurações remotas que a instância não controla.")
                    progress("excluindo o túnel remoto sem forçar conexões")
                    client.delete_managed_tunnel(definition.account_id, definition.tunnel_id)
                    if client.tunnel_exists(definition.account_id, definition.tunnel_id, definition.tunnel_name):
                        raise TunnelError("remote_verification_failed", "A Cloudflare ainda não confirmou a exclusão do túnel.")
                progress("concluindo a exclusão no catálogo local")
                journal["retired"] = True
                self._write(journal)
            state["tunnels"].pop(key)
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError:
            pass
        with self.observation_lock:
            self.observed.pop(key, None)
        return {"alias": key, "deleted": True}

    def _offer(self, check, state, entry, action, label, detail, evidence=None):
        now = time.monotonic()
        self.repairs = {key: repair for key, repair in self.repairs.items() if repair.expires_at > now}
        if len(self.repairs) >= MAX_REPAIRS:
            self.repairs.pop(next(iter(self.repairs)))
        identifier = uuid4().hex
        self.repairs[identifier] = Repair(entry["alias"], state["revision"], action, now + REPAIR_LIFETIME, evidence)
        check.setdefault("repairs", []).append({"repair_id": identifier, "label": label, "detail": detail})

    def repair(self, key, revision, identifier, progress):
        """Executa uma correção confirmada de uso único após verificar sua evidência atual."""
        with self.serial:
            plan = self.repairs.get(identifier)
            if (plan is None or plan.tunnel != key or plan.revision != revision or plan.expires_at <= time.monotonic()
                    or self.stopped.is_set()):
                raise self._stale_repair()
            self.repairs.pop(identifier)
            if plan.action in {"publish", "replace_dns"}:
                self.reconcile(key, progress, revision=revision, dns_repair=plan.evidence)
            else:
                self._apply_targeted_repair(key, revision, plan, progress)
                if plan.action != "restart_connector":
                    expected_revision = revision + 1 if plan.action == "new_tunnel_name" else revision
                    try:
                        self.reconcile(key, progress, revision=expected_revision)
                    except TunnelError as error:
                        # Uma segunda pendência pode continuar impedindo a publicação.
                        result = self.test(key, None, progress)
                        result["followup_error"] = str(error)
                        return result
            if self.connectors.repair_snapshot(key, self.catalog.require_registered_tunnel(self.catalog.read(), key)["tunnel_id"]) is not None:
                progress("verificando se o conector retomou a conexão")
                deadline = time.monotonic() + 3
                while not self.connectors.status(key)["connected"] and time.monotonic() < deadline:
                    if self.stopped.wait(0.2):
                        break
            return self.test(key, None, progress)

    def _apply_targeted_repair(self, key, revision, plan, progress):
        with self.catalog.transaction(revision) as state:
            entry = self.catalog.require_registered_tunnel(state, key)
            journal = self._read(key)
            if not entry["enabled"] or journal and journal["deleting"]:
                raise self._stale_repair()
            publication = journal["publication"] if journal else None
            account = self._identity(state, entry, journal)
            definition, zone = self._definition(state, entry, account, journal, publication)
            client, dns = self.routes._clients(account, zone)
            if plan.action == "new_tunnel_name":
                if (definition.tunnel_id or self._fingerprint(client.tunnels(definition.account_id, name=definition.tunnel_name))
                        != plan.evidence):
                    raise self._stale_repair()
                name = entry["alias"][:48].rstrip("-") + "-" + uuid4().hex[:12]
                self._path(key).unlink(missing_ok=True)  # O journal ainda não contém recurso remoto.
                entry["name"] = name
                return
            if publication is None or not definition.tunnel_id:
                raise self._stale_repair()
            client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
            if plan.action == "restore_ingress":
                configuration = client.get_configuration(definition)["config"]
                observed = self._dedicated_rule(configuration, definition.hostname)
                expected = publication["rule"]
                if self._rule(entry["hostname"], self._origin(state, entry)) != expected:
                    raise self._stale_repair()
                if observed is not None and rule_matches(expected, observed):
                    return  # A reconciliação já restaurou a regra, sem precisar gravar novamente.
                if self._fingerprint(configuration) != plan.evidence:
                    raise self._stale_repair()
                if entry["destination_type"] == "forward":
                    validate_origin_address(expected["service"])
                desired = change_route(configuration, definition.hostname, observed, expected)
                progress("restaurando somente a regra de ingresso confirmada")
                client.set_configuration(definition, {"config": desired}, True)
                confirm_configuration(client, definition, desired)
            elif plan.action == "restart_connector":
                if self._owned_ingress(client, definition, publication["rule"])[1] is None or self._owned_dns(dns, definition, journal, publication) is None:
                    raise self._stale_repair()
                progress("reiniciando somente o conector supervisionado do túnel")
                self.connectors.restart_registered(key, definition.tunnel_id, plan.evidence)
                return
            else:
                raise self._stale_repair()

    def _advance_monitor(self, key):
        with self.observation_lock:
            observation = self.observed.setdefault(key, Observation())
            observation.next_attempt = min(observation.next_attempt, time.monotonic() + 5)
        self.wake.set()

    @staticmethod
    def _remote_next_step(error):
        if (error.code == "remote_verification_failed"
                or isinstance(error, CloudflareHTTPError) and (error.http_status == 429 or error.http_status >= 500)):
            return "external"
        return "local" if error.code == "cloudflare_unavailable" else "action"

    def _guide_publication(self, remote, observation, *, active, deleting, monitoring, binary_available, origin_ready):
        zone, ingress, cname = remote
        if zone["state"] != "ok":
            for check in (ingress, cname):
                check.update(next_step=zone.get("next_step", "action"), guidance="Siga a orientação da etapa Zona Cloudflare.")
            return
        for step, check in (("ingress", ingress), ("dns", cname)):
            if check["state"] != "pending":
                continue
            if deleting:
                check.update(next_step="action", guidance="Na tabela de túneis, use Concluir exclusão.")
            elif not active:
                check.update(next_step="action", guidance="Ative o túnel na tabela para iniciar a publicação.")
            elif not binary_available:
                check.update(next_step="action", guidance="Siga a orientação da etapa Conector local para selecionar o executável.")
            elif not origin_ready:
                check.update(next_step="action", guidance="Siga a orientação da etapa Origem HTTP(S) para liberar a publicação.")
            elif observation.failed_step == step and observation.error:
                error = observation.error
                next_step = self._remote_next_step(error)
                check.update(detail=str(error), error_code=error.code, next_step=next_step)
                if next_step == "action":
                    guidance = "Revise a causa indicada e, se necessário, encaminhe esta mensagem à administração do túnel."
                    if isinstance(error, CloudflareHTTPError) and error.http_status in {401, 403}:
                        permission = "editar túneis" if step == "ingress" else "editar DNS na zona"
                        guidance = f"Confira o API Token no KeePass e a permissão para {permission} na Cloudflare."
                    check.update(state="error", guidance=guidance)
                if next_step != "local":
                    check.pop("repairs", None)
            elif step == "ingress" and cname["state"] == "error":
                check.update(next_step=cname.get("next_step", "action"),
                             guidance="Siga a orientação da etapa CNAME Cloudflare para liberar a publicação.")
            elif step == "dns" and ingress["state"] != "ok":
                check.update(next_step=ingress.get("next_step", "action"),
                             guidance="A publicação do CNAME depende da etapa Ingress Cloudflare.")
                if check["next_step"] != "local":
                    check.pop("repairs", None)
            elif monitoring:
                check.update(next_step="local", guidance="O Onmyōji vai aplicar a configuração na próxima tentativa. Você pode fechar esta janela.")
            else:
                check.update(next_step="action", guidance="Use a opção de correção exibida ou confira se a gestão Cloudflare está habilitada no Daemon.")

    @staticmethod
    def _guide_public_probe(check, prior, publication, *, protocol, monitoring):
        if check["state"] == "ok":
            return
        blocked = next((item for item in prior if item["state"] != "ok"), None)
        if blocked is not None:
            check.update(next_step=blocked.get("next_step", "action"),
                         guidance=f"Siga primeiro a orientação da etapa {blocked['label']}.")
            return
        code = check.get("error_code")
        changed_at = (publication or {}).get("dns_changed_at")
        dns_age = wall_time() - changed_at if type(changed_at) in {int, float} else None
        if code == "dns_name_missing" and dns_age is not None and 0 <= dns_age < PUBLIC_DNS_RECHECK_SECONDS:
            check.update(state="pending", next_step="external",
                         recheck_in_seconds=ceil(PUBLIC_DNS_RECHECK_SECONDS - dns_age),
                         guidance="O CNAME foi confirmado na Cloudflare. O DNS público ainda pode estar usando uma resposta em cache.")
        elif code in {"dns_name_missing", "dns_lookup_failed"}:
            check["guidance"] = "Confira a resolução do hostname e se os servidores DNS do domínio apontam para a zona configurada."
        elif protocol == "https" and code in TLS_GUIDANCE:
            check["guidance"] = ("Confira o certificado de borda deste hostname no painel da Cloudflare. "
                                 "Se estiver em emissão, volte a conferir em cerca de 15 minutos.")
        elif protocol == "https" and publication and not check.get("http_status") and monitoring:
            check.update(next_step="local", guidance="O Onmyōji vai consultar o endereço novamente. Se persistir, confira o acesso público na Cloudflare.")
        else:
            check["guidance"] = "Verifique o endereço público no navegador e encaminhe a resposta à administração do túnel se a falha persistir."

    def test(self, key, revision, progress):
        with self.serial:
            state = self.catalog.read()
            if revision is not None and state["revision"] != revision:
                raise TunnelError("stale_config", "O catálogo Cloudflare mudou. Atualize a consulta e revise os dados.")
            entry = self.catalog.require_registered_tunnel(state, key)
            hostname = entry["hostname"]
            checks = []
            origin = None
            try:
                origin = self._origin(state, entry)
            except TunnelError as error:
                guidance = ("Confira se o certificado em uso cobre o nome do painel ou um endereço local da escuta."
                            if error.code == "panel_origin_certificate"
                            else "Revise o destino no cadastro ou inicie o painel web HTTPS da instância.")
                checks.append({"state": "error", "label": "Origem HTTP(S)", "detail": str(error), "error_code": error.code,
                               "guidance": guidance})
            else:
                progress("sondando o endereço da origem")
                local = self._probe_origin(entry, origin)
                if local["state"] == "error":
                    local["guidance"] = TLS_GUIDANCE.get(local.get("error_code"), "Confira a escuta e a porta do serviço de destino.")
                checks.append(local)
            journal = self._read(key)
            publication = journal["publication"] if journal else None
            deleting = bool(journal and journal["deleting"])
            active = entry["enabled"] and not deleting
            monitoring = active and self.connectors.activated.is_set()
            binary_available = not deleting and executable_status(self.catalog)["cloudflared_available"]
            origin_ready = bool(origin and (entry["destination_type"] == "forward" or checks[0]["state"] == "ok"))
            can_publish = active and binary_available and origin_ready
            remote = self._remote_checks(state, entry, journal, publication, progress, origin=origin if can_publish else None)
            with self.observation_lock:
                observation = self.observed.get(key, Observation())
                origin_recovery = observation.origin_recovery
            if (monitoring and entry.get("origin_windows_service") and checks[0].get("error_code") == "tcp_connection_refused"):
                if origin_recovery in {None, "pending", "start_requested"}:
                    checks[0].update(next_step="local", guidance="O Onmyōji verifica a partida do serviço Windows vinculado.")
                else:
                    checks[0]["guidance"] = "Confira o estado e as permissões do serviço Windows vinculado e se ele está escutando na porta."
            self._guide_publication(remote, observation, active=active, deleting=deleting, monitoring=monitoring,
                                    binary_available=binary_available, origin_ready=origin_ready)
            checks.extend(remote)
            connector = self.connectors.status(key)
            connected = connector["connected"]
            check = {"state": "ok" if connected else "pending", "label": "Conector local",
                     "detail": "Conector conectado." if connected else "O conector iniciou e aguarda confirmação da Cloudflare."
                     if connector["running"] else "O conector ainda não iniciou."}
            if deleting:
                check.update(state="pending", detail="Túnel em exclusão.",
                             guidance="Na tabela de túneis, use Concluir exclusão.")
            elif not binary_available:
                check.update(state="error", error_code="executable_missing",
                             detail="O daemon não encontrou o executável cloudflared.",
                             guidance="Selecione ou instale o cloudflared em Configurações > Cloudflare > Executável para conectar o túnel.")
            elif not active:
                check.update(state="pending", detail="Túnel inativo.",
                             guidance="Ative o túnel na tabela para autorizar a publicação e iniciar o conector.")
            elif not connected or connector["restart_pending"]:
                if not connected and connector["last_error"]:
                    check.update(state="error", detail=connector["last_error"], error_code=connector.get("error_code"))
                elif connected and connector["restart_pending"]:
                    check.update(state="pending", detail="O conector ainda usa o executável selecionado anteriormente.")
                snapshot = self.connectors.repair_snapshot(key, entry["tunnel_id"])
                if can_publish and checks[0]["state"] == "ok" and snapshot is not None and all(item["state"] == "ok" for item in remote):
                    self._offer(check, state, entry, "restart_connector", "Reiniciar conector" if snapshot[1] else "Iniciar conector",
                                "Reinicia somente o conector deste túnel supervisionado pela instância.", snapshot)
                blocker = next((item for item in remote if item["state"] != "ok"), None)
                retry = (connector.get("recovery") or {}).get("retry_in_seconds")
                remote_status = connector.get("cloudflare_http_status", 0)
                if connected:
                    check["guidance"] = "Reinicie o conector para usar o executável selecionado."
                elif (check.get("error_code") in {"credential_unavailable", "credential_missing", "cloudflare_token_inactive"}
                      or remote_status in {401, 403}):
                    check["guidance"] = "Confira o API Token no KeePass e teste a conta em Configurações > Cloudflare > Contas e Zonas."
                elif remote_status == 429 or remote_status >= 500:
                    check["next_step"] = "external"
                    if retry is not None:
                        check["retry_in_seconds"] = retry
                elif not connector["running"] and blocker is not None:
                    check.update(next_step=blocker.get("next_step", "action"),
                                 guidance=f"Siga primeiro a orientação da etapa {blocker['label']}.")
                elif monitoring:
                    check.update(next_step="local",
                                 guidance="O Onmyōji supervisiona a ligação com a Cloudflare. Você pode fechar esta janela.")
                    if retry is not None:
                        check["retry_in_seconds"] = retry
                    else:
                        check["recheck_in_seconds"] = 30
                else:
                    check["guidance"] = "Confira o erro do conector. Se ele roda em outra máquina, verifique o processo nessa máquina."
            checks.append(check)
            published_here = publication and publication["hostname"] == hostname
            if published_here:
                progress("sondando HTTP e HTTPS públicos")
            for protocol, label in (("http", "HTTP público"), ("https", "HTTPS público")):
                check = check_http(f"{protocol}://{hostname}", label, public=True) if published_here else {
                    "state": "pending", "label": label, "detail": "O hostname ainda não foi publicado neste túnel."}
                self._guide_public_probe(check, checks[:5], publication, protocol=protocol, monitoring=monitoring)
                checks.append(check)
            if active and any(check["state"] == "error" for check in checks):
                self._advance_monitor(key)
            with self.observation_lock:
                retry = ceil(max(0, self.observed.get(key, Observation()).next_attempt - time.monotonic()))
            for check in checks:
                if check["state"] == "ok":
                    continue
                next_step = check.setdefault("next_step", "action")
                if next_step == "local" and not monitoring:
                    next_step = check["next_step"] = "action"
                    check.setdefault("guidance", "Confira a comunicação com a Cloudflare e atualize o diagnóstico.")
                if next_step == "external" and "guidance" not in check:
                    check["guidance"] = "Aguarde uma resposta da Cloudflare. Se a demora persistir, confira o estado do serviço."
                    if not monitoring:
                        check["recheck_in_seconds"] = PUBLIC_DNS_RECHECK_SECONDS
                if next_step == "local":
                    check.setdefault("guidance", "O Onmyōji vai repetir a etapa. Você pode fechar esta janela.")
                if monitoring and next_step in {"local", "external"} and "recheck_in_seconds" not in check:
                    check.setdefault("retry_in_seconds", retry)
            return {"alias": key, "hostname": hostname, "revision": state["revision"], "checks": checks}

    def _remote_checks(self, state, entry, journal, publication, progress, *, origin):
        progress("confirmando identidade da zona e leitura DNS")
        try:
            account = self._identity(state, entry, journal)
            definition, zone = self._definition(state, entry, account, journal, publication)
            client, dns = self.routes._clients(account, zone)
            dns.check_zone_dns(definition.zone_id)
        except TunnelError as error:
            detail = str(error)
            guidance = "Revise o domínio, o Zone ID e a permissão DNS da conta cadastrada em Contas e Zonas."
            next_step = self._remote_next_step(error)
            if isinstance(error, CloudflareHTTPError) and error.http_status == 401:
                detail = "A Cloudflare recusou a autenticação usada para consultar a zona."
                guidance = "Confira o API Token no KeePass e teste o acesso em Configurações > Cloudflare > Contas e Zonas."
            elif isinstance(error, CloudflareHTTPError) and error.http_status == 403:
                detail = "A Cloudflare negou acesso à zona ou aos registros DNS."
                guidance = "Confira o API Token no KeePass e as permissões de leitura da zona e do DNS."
            zone_check = {"state": "error", "label": "Zona Cloudflare", "detail": detail, "error_code": error.code,
                          "next_step": next_step}
            if next_step == "action":
                zone_check["guidance"] = guidance
            return [zone_check,
                    *({"state": "pending", "label": label, "detail": "Confirme primeiro a zona Cloudflare."}
                      for label in ("Ingress Cloudflare", "CNAME Cloudflare"))]
        progress("confirmando propriedade do ingress e do CNAME")
        ingress = self._check_remote_ingress(state, entry, definition, client, publication, origin,
                                             deleting=bool(journal and journal["deleting"]))
        cname = self._check_remote_dns(state, entry, definition, client, dns, journal, publication,
                                       can_repair=origin is not None and ingress["state"] != "error")
        if origin is not None and all(item["state"] != "error" for item in (ingress, cname)):
            for check, name in ((ingress, "Aplicar ingress"), (cname, "Restaurar CNAME")):
                if check["state"] == "pending":
                    self._offer(check, state, entry, "publish", name, "Reconcilia o ingress e o CNAME que pertencem à publicação deste túnel.")
        return [{"state": "ok", "label": "Zona Cloudflare", "detail": "A identidade da zona e a leitura DNS foram confirmadas."}, ingress, cname]

    def _check_remote_ingress(self, state, entry, definition, client, publication, origin, *, deleting=False):
        result = {"state": "pending", "label": "Ingress Cloudflare", "detail": "O ingress deste túnel ainda não foi publicado."}
        try:
            if not definition.tunnel_id:
                matches = client.tunnels(definition.account_id, name=definition.tunnel_name) if entry["enabled"] else []
                if matches:
                    result.update(state="error", error_code="tunnel_name_conflict",
                                  detail="Já existe um túnel com o mesmo nome na conta.")
                    if origin is not None:
                        self._offer(result, state, entry, "new_tunnel_name", "Usar novo nome",
                                    "Muda o nome reservado para criar outro túnel. Preserva o túnel existente e suas conexões.",
                                    self._fingerprint(matches))
                return result
            if deleting:
                if not client.tunnel_exists(definition.account_id, definition.tunnel_id, definition.tunnel_name):
                    return {**result, "state": "ok", "detail": "A Cloudflare confirmou a exclusão do túnel.",
                            "guidance": "Use Concluir exclusão para encerrar a pendência no catálogo local."}
            else:
                client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
            configuration = client.get_configuration(definition)["config"]
            observed = self._dedicated_rule(configuration, definition.hostname)
            if observed is None:
                return result
            expected = publication["rule"] if publication else None
            if expected and rule_matches(expected, observed):
                if (origin is not None and entry["destination_type"] != "forward"
                        and definition.hostname == entry["hostname"] and publication["zone"] == entry["zone"]
                        and not rule_matches(self._desired_rule(definition.hostname, origin, publication), observed)):
                    return {**result, "detail": "A regra gerenciada ainda usa os parâmetros anteriores da Web UI.",
                            "guidance": "A revalidação do túnel atualizará o ingress com a origem HTTPS confirmada."}
                return {**result, "state": "ok", "detail": "O ingress corresponde à publicação confirmada."}
            pending = publication.get("pending_rule") if publication else None
            if pending and rule_matches(pending, observed):
                return {**result, "detail": "A Cloudflare já apresenta a nova regra. Falta confirmar a publicação no Onmyōji."}
            result.update(state="error", error_code="ingress_conflict", detail="A regra deste hostname mudou na Cloudflare.",
                          guidance="Confirme o destino do cadastro e revise o ingress no túnel indicado na Cloudflare.")
            if origin is not None and expected == self._rule(entry["hostname"], origin):
                self._offer(result, state, entry, "restore_ingress", "Restaurar regra de ingress",
                            "Substitui somente a regra deste hostname pelo destino cadastrado no túnel dedicado.",
                            self._fingerprint(configuration))
        except TunnelError as error:
            next_step = self._remote_next_step(error)
            result.update(state="error", detail=str(error), error_code=error.code, next_step=next_step)
            if next_step == "action":
                result["guidance"] = "Revise o túnel indicado na Cloudflare antes de tentar publicar novamente."
        return result

    def _check_remote_dns(self, state, entry, definition, client, dns, journal, publication, *, can_repair):
        result = {"state": "pending", "label": "CNAME Cloudflare", "detail": "O CNAME deste túnel ainda não foi publicado."}
        try:
            if journal and definition.tunnel_id:
                if self._owned_dns(dns, definition, journal, publication or {"dns_id": ""}):
                    return {**result, "state": "ok", "detail": "O CNAME corresponde à publicação confirmada."}
            elif dns.dns_records(definition):
                raise TunnelError("dns_conflict", "O hostname já possui registros DNS na zona selecionada.")
        except TunnelError as error:
            next_step = self._remote_next_step(error)
            result.update(state="error", detail=str(error), error_code=error.code, next_step=next_step)
            if next_step == "action":
                result["guidance"] = "Confira o registro DNS deste hostname ou escolha outro hostname na tabela."
            if can_repair and error.code == "dns_conflict":
                try:
                    candidate = self._replaceable_cname(state, entry, definition, client, dns, journal, publication)
                except TunnelError:
                    candidate = None
                if candidate is not None:
                    target = candidate["content"].lower().rstrip(".")
                    current = f" (destino atual {target})" if re.fullmatch(r"[a-z0-9.-]{1,253}", target) else ""
                    self._offer(result, state, entry, "replace_dns", "Redirecionar CNAME existente",
                                f"Muda o destino do CNAME de {definition.hostname}{current} para este túnel e registra o gerenciamento. "
                                "O túnel anterior fica com suas conexões e regras intactas.",
                                self._fingerprint(candidate))
        return result

    def _monitor(self):
        while not self.stopped.is_set():
            self.wake.wait(1)
            self.wake.clear()
            if not self.connectors.activated.is_set() or self.stopped.is_set() or self.busy():
                continue
            try:
                entries = self.catalog.read()["tunnels"]
                for key, entry in entries.items():
                    if self.stopped.is_set() or self.busy():
                        break
                    if not entry.get("destination_type") or not (entry["enabled"] or self._path(key).is_file()):
                        continue
                    with self.observation_lock:
                        due = self.observed.get(key, Observation()).next_attempt <= time.monotonic()
                    if due and self.serial.acquire(blocking=False):
                        try:
                            self.reconcile(key, automatic=True)
                        except TunnelError:
                            pass
                        finally:
                            self.serial.release()
            except (TunnelError, OSError):
                continue

    def close(self):
        self.wake.set()
        self.worker.join(timeout=1)

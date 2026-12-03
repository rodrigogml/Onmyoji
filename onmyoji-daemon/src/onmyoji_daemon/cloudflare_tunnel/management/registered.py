"""Reconciliador dos túneis dedicados a um hostname cadastrado na Web UI."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from ..client import validated_ingress
from ..configuration import TunnelDefinition, write_local_json
from ..exception import TunnelError
from .catalog import ALIAS, CF_ID, TUNNEL_ID, CloudflareManagementCatalog, _origin_url
from .connectors import Connectors, executable_status
from .health import check_http, validate_origin_address
from .remote import FALLBACK, change_route, confirm_configuration, confirm_dns, credential_client, dns_snapshot, route_rule, rule_matches, signature
from .routes import RouteOperations


RECONCILE_INTERVAL = 90
OWNERSHIP_ERRORS = {"gateway_reserved", "gateway_only", "tunnel_ownership_unknown", "unsupported_remote_tunnel",
                    "ingress_conflict", "dns_conflict", "zone_mismatch", "invalid_ingress", "invalid_origin", "origin_loop",
                    "panel_origin_unavailable", "panel_origin_ambiguous", "tunnel_name_conflict"}


@dataclass
class Observation:
    next_attempt: float = 0
    failures: int = 0
    error: TunnelError | None = None
    origin_url: str = ""
    public_https_state: str = "pending"


class RegisteredTunnels:
    """Conserva provas da identidade remota e aplica só recursos criados pela instância."""

    def __init__(self, catalog: CloudflareManagementCatalog, routes: RouteOperations, connectors: Connectors,
                 directory: Path, stopped: threading.Event, *, busy: Callable[[], bool]):
        self.catalog, self.routes, self.connectors = catalog, routes, connectors
        self.directory = directory / "registered-tunnels"
        self.stopped, self.busy = stopped, busy
        self.serial = threading.RLock()
        self.observation_lock = threading.Lock()
        self.observed: dict[str, Observation] = {}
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
        self.catalog.assert_unreserved(hostname=entry["hostname"], account_id=account["account_id"],
                                       tunnel_id=journal["tunnel_id"] if journal else identifier, tunnel_name=entry["name"])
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
        self.catalog.assert_unreserved(hostname=host, account_id=account["account_id"], tunnel_id=identifier, tunnel_name=entry["name"])
        return TunnelDefinition(account["account_id"], zone["zone_id"], host, identifier, entry["name"]), zone

    def _origin(self, state, entry):
        if entry["destination_type"] == "forward":
            url = _origin_url(entry["destination_url"])
            self.routes.validate_origin(url)
            host = (urlsplit(url).hostname or "").rstrip(".")
            if (host == self.catalog.gateway().get("hostname") or host in state["hostnames"] or host in state["routes"]
                    or any(tunnel.get("hostname") == host for tunnel in state["tunnels"].values())):
                raise TunnelError("origin_loop", "O destino não pode apontar para uma publicação Cloudflare desta instância.")
            return {"url": url}
        from .panel_origin import read_panel_origin

        return {**read_panel_origin(self.catalog.root), "public_host": entry["hostname"]}

    @staticmethod
    def _rule(hostname, origin):
        rule = route_rule(hostname, origin["url"])
        for source, option in (("public_host", "httpHostHeader"), ("ca_file", "caPool"), ("server_name", "originServerName")):
            if origin.get(source):
                rule["originRequest"][option] = origin[source]
        return rule

    def _record(self, key, *, error: TunnelError | None = None, origin: str = "", public_https_state: str = "pending",
                interval: float = RECONCILE_INTERVAL):
        with self.observation_lock:
            item = self.observed.setdefault(key, Observation())
            item.failures = item.failures + 1 if error else 0
            item.next_attempt = time.monotonic() + (min(300, 5 * 2 ** min(item.failures, 6)) if error else interval)
            item.error = error
            item.public_https_state = public_https_state
            if origin:
                item.origin_url = origin

    def status(self, entry, connector):
        key = entry["alias"]
        with self.observation_lock:
            item = self.observed.get(key, Observation())
            error, origin, https = item.error, item.origin_url, item.public_https_state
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
                "operational_error": str(error) if error else connector.get("last_error"),
                "origin_url": origin, "delete_pending": pending_delete, "public_https_state": https}

    def _public_health(self, entry, origin):
        key = entry["alias"]
        if not entry["enabled"]:
            self._record(key)
            return
        if not self.connectors.status(key)["connected"]:
            self._record(key, origin=origin, interval=10)
            return
        result = check_http("https://" + entry["hostname"], "HTTPS público", public=True, timeout=2, max_addresses=1)
        error = TunnelError("public_https_unhealthy", result["detail"]) if result["state"] == "error" else None
        self._record(key, origin=origin, error=error, public_https_state=result["state"])

    def _owned_dns(self, client, definition, journal, publication):
        current = dns_snapshot(client.inspect_dns(definition, definition.tunnel_id))
        if current is not None and (current["managed_marker"] != journal["marker"] or
                                   publication["dns_id"] and current["id"] != publication["dns_id"]):
            raise TunnelError("dns_conflict", "O CNAME existente não pertence à publicação registrada deste túnel.")
        return current

    @staticmethod
    def _owned_ingress(client, definition, rule):
        configuration = client.get_configuration(definition)["config"]
        ingress = validated_ingress(configuration)
        named = ingress[:-1]
        if (not ingress or not rule_matches(FALLBACK, ingress[-1]) or len(named) > 1
                or named and (rule is None or not rule_matches(rule, named[0]))
                or not RegisteredTunnels._empty_configuration({**configuration, "ingress": [FALLBACK]})):
            raise TunnelError("ingress_conflict", "O ingress contém regras que não correspondem à publicação registrada deste túnel.")
        return configuration, named[0] if named else None

    @staticmethod
    def _empty_configuration(configuration):
        return signature(configuration) in {
            signature({"ingress": [FALLBACK]}), signature({"ingress": [FALLBACK], "warp-routing": {"enabled": False}}),
        }

    def _withdraw(self, state, entry, account, journal, progress):
        publication = journal["publication"]
        if publication is None:
            return
        definition, zone = self._definition(state, entry, account, journal, publication)
        tunnel_client, dns_client = self.routes._clients(account, zone)
        exists = tunnel_client.tunnel_exists(definition.account_id, definition.tunnel_id, definition.tunnel_name)
        current = self._owned_dns(dns_client, definition, journal, publication)
        if exists:
            config, observed = self._owned_ingress(tunnel_client, definition, publication["rule"])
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

    def _publish(self, state, entry, account, journal, origin, progress):
        definition, zone = self._definition(state, entry, account, journal)
        tunnel_client, dns_client = self.routes._clients(account, zone)
        rule = self._rule(definition.hostname, origin)
        if not definition.tunnel_id:
            if dns_client.dns_records(definition):
                raise TunnelError("dns_conflict", "O hostname já possui DNS e nenhum registro será adotado automaticamente.")
            if tunnel_client.tunnels(definition.account_id, name=definition.tunnel_name):
                raise TunnelError("tunnel_name_conflict", "Já existe um túnel com esse nome na conta. Nenhum túnel foi adotado.")
            progress("criando o túnel Cloudflare dedicado")
            journal["tunnel_id"] = tunnel_client.create(definition.account_id, definition.tunnel_name)
            self._write(journal)
            definition, _zone = self._definition(state, entry, account, journal)
        else:
            tunnel_client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
        publication = journal["publication"]
        new = publication is None
        if new:
            publication = {"zone": entry["zone"], "zone_id": zone["zone_id"], "hostname": definition.hostname,
                           "rule": rule, "dns_id": ""}
        current = self._owned_dns(dns_client, definition, journal, publication)
        configuration, observed = self._owned_ingress(tunnel_client, definition, None if new else publication["rule"])
        if new and current is not None:
            raise TunnelError("dns_conflict", "Já existe um CNAME para o hostname e ele não será adotado.")
        desired = change_route(configuration, definition.hostname, observed, rule)
        if new:
            journal["publication"] = publication
            self._write(journal)
        if signature(configuration) != signature(desired):
            progress("aplicando o ingress do túnel")
            tunnel_client.set_configuration(definition, {"config": desired}, True)
            confirm_configuration(tunnel_client, definition, desired)
        if current is None:
            if publication["dns_id"]:
                publication["dns_id"] = ""
                self._write(journal)
            progress("publicando o CNAME gerenciado")
            current = dns_client.create_route_dns(definition, journal["marker"])
            confirm_dns(dns_client, definition, current)
        if publication["dns_id"] != current["id"]:
            publication["dns_id"] = current["id"]
            self._write(journal)
        entry.update(tunnel_id=definition.tunnel_id, configuration_pending=False)

    def reconcile(self, key, progress=lambda _message: None):
        """Atualiza o estado remoto e agenda novamente em caso de falha."""
        with self.serial:
            origin = {}
            try:
                if self.stopped.is_set():
                    raise TunnelError("service_stopping", "O serviço Cloudflare está encerrando.")
                with self.catalog.transaction() as state:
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
                        account = self._identity(state, entry, journal)
                        if not executable_status(self.catalog)["cloudflared_available"]:
                            raise TunnelError("executable_missing", "Selecione ou instale cloudflared para conectar o túnel.")
                        origin = self._origin(state, entry)
                        if entry["destination_type"] == "forward":
                            validate_origin_address(origin["url"])
                        if journal is None:
                            journal = {"schema_version": 1, "alias": key, "account_id": account["account_id"], "name": entry["name"],
                                       "tunnel_id": "", "marker": f"Onmyoji-route:{uuid4().hex}", "publication": None, "deleting": False}
                            self._write(journal)
                        if journal["publication"] is not None and journal["publication"]["rule"] != self._rule(entry["hostname"], origin):
                            self._withdraw(state, entry, account, journal, progress)
                        self._publish(state, entry, account, journal, origin, progress)
                self.connectors.set_registered_ready(key, entry["tunnel_id"] if entry["enabled"] else "")
                self._public_health(entry, origin.get("url", ""))
                return entry
            except (TunnelError, OSError) as failure:
                error = failure if isinstance(failure, TunnelError) else TunnelError("tunnel_reconcile_failed", "Não foi possível reconciliar o túnel Cloudflare.")
                self._record(key, error=error, origin=origin.get("url", ""))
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
                    if replacement["destination_type"] == "forward":
                        self._origin(state, replacement)
                    if journal and journal["tunnel_id"] and replacement["account"] != entry["account"]:
                        raise TunnelError("tunnel_account_in_use", "O túnel remoto pertence à conta atual. Escolha uma zona da mesma conta.")
                    if journal and journal["publication"] is not None:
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

    def test(self, key, revision, progress):
        with self.serial:
            state = self.catalog.read()
            if revision is not None and state["revision"] != revision:
                raise TunnelError("stale_config", "O catálogo Cloudflare mudou. Atualize a consulta e revise os dados.")
            entry = self.catalog.require_registered_tunnel(state, key)
            hostname = entry["hostname"]
            checks = []
            try:
                origin = self._origin(state, entry)
            except TunnelError as error:
                checks.append({"state": "error", "label": "Origem HTTP(S)", "detail": str(error), "error_code": error.code})
            else:
                progress("sondando o endereço da origem")
                checks.append(check_http(origin["url"], "Origem HTTP(S)", ca_file=origin.get("ca_file", ""),
                                         host_header=origin.get("host_header", ""), server_name=origin.get("server_name", "")))
            journal = self._read(key)
            publication = journal["publication"] if journal else None
            checks.extend(self._remote_checks(state, entry, journal, publication, progress))
            connected = self.connectors.status(key)["connected"]
            checks.append({"state": "ok" if connected else "pending", "label": "Conector local",
                           "detail": "Conector conectado." if connected else "Conexão do conector ainda não confirmada."})
            if publication:
                progress("sondando HTTP e HTTPS públicos")
            for protocol, label in (("http", "HTTP público"), ("https", "HTTPS público")):
                checks.append(check_http(f"{protocol}://{hostname}", label, public=True) if publication else
                              {"state": "pending", "label": label, "detail": "O hostname ainda não foi publicado neste túnel."})
            if entry["enabled"] and any(check["state"] == "error" for check in checks):
                with self.observation_lock:
                    observation = self.observed.setdefault(key, Observation())
                    observation.next_attempt = min(observation.next_attempt, time.monotonic() + 5)
                self.wake.set()
            return {"alias": key, "hostname": hostname, "checks": checks}

    def _remote_checks(self, state, entry, journal, publication, progress):
        checks = []
        progress("confirmando identidade da zona e leitura DNS")
        try:
            account = self._identity(state, entry, journal)
            definition, zone = self._definition(state, entry, account, journal, publication)
            client, dns = self.routes._clients(account, zone)
            dns.check_zone_dns(definition.zone_id)
            checks.append({"state": "ok", "label": "Zona Cloudflare", "detail": "A identidade da zona e a leitura DNS foram confirmadas."})
        except TunnelError as error:
            checks.append({"state": "error", "label": "Zona Cloudflare", "detail": str(error), "error_code": error.code})
            publication = None
        if not publication:
            checks.extend({"state": "pending", "label": label, "detail": "A validação requer uma publicação confirmada neste túnel."}
                          for label in ("Ingress Cloudflare", "CNAME Cloudflare"))
            return checks

        def ingress_ready():
            client.check_tunnel(definition.account_id, definition.tunnel_id, definition.tunnel_name)
            return self._owned_ingress(client, definition, publication["rule"])[1] is not None

        progress("confirmando propriedade do ingress e do CNAME")
        for label, check in (("Ingress Cloudflare", ingress_ready),
                             ("CNAME Cloudflare", lambda: self._owned_dns(dns, definition, journal, publication) is not None)):
            try:
                present = check()
                checks.append({"state": "ok" if present else "pending", "label": label,
                               "detail": "O recurso corresponde à publicação confirmada." if present else "O recurso não está confirmado."})
            except TunnelError as error:
                checks.append({"state": "error", "label": label, "detail": str(error), "error_code": error.code})
        return checks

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
                            self.reconcile(key)
                        except TunnelError:
                            pass
                        finally:
                            self.serial.release()
            except (TunnelError, OSError):
                continue

    def close(self):
        self.wake.set()
        self.worker.join(timeout=1)

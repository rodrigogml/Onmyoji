"""Inicia o painel Onmyōji em loopback ou em um endereço explícito com HTTPS."""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __package__:
    from .start_setup import available_port, find_php, stop_server
else:
    from start_setup import available_port, find_php, stop_server


ROOT = Path(__file__).resolve().parent.parent
DAEMON_SOURCE = str(ROOT / "onmyoji-daemon" / "src")
if DAEMON_SOURCE not in sys.path:
    sys.path.insert(0, DAEMON_SOURCE)

from onmyoji_daemon.mcp.oauth_broker import OAUTH_CALLBACKS
from onmyoji_daemon.registry import CALLBACKS_HTTPS_PORT


BACKEND_HOST = "127.0.0.1"
READY_PATH = "/.onmyoji-panel-ready"
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_SKILL_BODY_BYTES = 8 * 1024 * 1024
CLIENT_HEADERS = ("Host", "Content-Type", "Cookie", "Origin", "Referer", "User-Agent", "Accept",
                  "Accept-Language", "If-None-Match", "If-Modified-Since", "Range", "X-CSRF-Token")
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailer", "transfer-encoding", "upgrade"}
HOST_PATTERN = re.compile(r"(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:.]+\])(?::[0-9]{1,5})?")
ASSET_PATTERN = re.compile(r"/assets/[a-z0-9][a-z0-9_-]*\.(?:css|js)")
PWA_PATHS = {
    "/manifest.webmanifest", "/service-worker.js", "/offline.html",
    "/assets/pwa-icon-180.png", "/assets/pwa-icon-192.png", "/assets/pwa-icon-512.png",
    "/assets/pwa-icon-maskable-512.png",
}
CODEX_API_PATTERN = re.compile(r"/api/codex/[a-z0-9]+(?:-[a-z0-9]+)*")
CONVERSATION_ID = r"[A-Za-z0-9_-]{16,64}"
CONVERSATION_PATTERN = re.compile(
    rf"/api/conversations(?:/options|/{CONVERSATION_ID}"
    rf"(?:/(?:messages|attachments)(?:/{CONVERSATION_ID})?|/fork/{CONVERSATION_ID})?)?"
)
OAUTH_RESULT_PATTERN = re.compile(r"/oauth/result/[a-f0-9]{32}")
UPLOAD_PATTERN = re.compile(rf"/api/conversations/{CONVERSATION_ID}/attachments")
LAN_NETWORKS = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


class PanelLaunchError(RuntimeError):
    """Indica que o painel não conseguiu iniciar ou perdeu seu servidor PHP."""


def _lan_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in LAN_NETWORKS)


def _gateway_file_limit() -> int:
    endpoint = ROOT / "tmp/web-ui/conversations-endpoint.json"
    try:
        if endpoint.resolve() == endpoint:
            with endpoint.open("rb") as source:
                raw = source.read(4097)
            limit = json.loads(raw).get("max_attachment_bytes") if len(raw) <= 4096 else None
            if type(limit) is int and limit > 0:
                return limit
    except (OSError, ValueError, AttributeError):
        pass
    raise PanelLaunchError("Gateway de anexos indisponível.")


def _callbacks_connection() -> http.client.HTTPSConnection:
    ca_file = ROOT / "configs" / "daemon" / "services" / "callbacks" / "tls" / "ca.pem"
    context = ssl.create_default_context(cafile=ca_file)
    return http.client.HTTPSConnection(BACKEND_HOST, CALLBACKS_HTTPS_PORT, context=context, timeout=200)


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Onmyoji"
    sys_version = ""
    timeout = 15

    def log_message(self, _format, *_args):
        # Caminhos, cookies e cabeçalhos privados não aparecem no terminal.
        pass

    def _request_headers(self) -> dict[str, str]:
        headers = {}
        for name in CLIENT_HEADERS:
            values = self.headers.get_all(name, [])
            if len(values) > 1 or any(re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value) for value in values):
                raise ValueError("Cabeçalhos inválidos.")
            if values:
                headers[name] = values[0]
        if not HOST_PATTERN.fullmatch(headers.get("Host", "")):
            raise ValueError("Host inválido.")
        authority = urlsplit("//" + headers["Host"])
        hostname = authority.hostname.rstrip(".")
        try:
            hostname = str(ipaddress.ip_address(hostname))
        except ValueError:
            pass
        client = ipaddress.ip_address(self.client_address[0].split("%", 1)[0])
        if not self.server.accepts_host(hostname, authority.port, client):
            raise ValueError("Host não habilitado para o painel.")
        headers["X-Onmyoji-Proxy-Token"] = self.server.proxy_token
        headers["X-Onmyoji-Client"] = str(client)
        headers["Connection"] = "close"
        return headers

    def _request_body_length(self, upload: bool, skills_api: bool = False) -> int | None:
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get_all("Transfer-Encoding") or len(lengths) > 1:
            raise ValueError("Enquadramento HTTP inválido.")
        if lengths and not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            raise ValueError("Tamanho HTTP inválido.")
        length = int(lengths[0]) if lengths else 0
        limit = _gateway_file_limit() if upload else MAX_SKILL_BODY_BYTES if skills_api else MAX_BODY_BYTES
        if length > limit:
            raise OverflowError
        allows_body = self.command in {"POST", "PATCH", "DELETE"}
        if length and not allows_body:
            raise ValueError("Método sem corpo HTTP.")
        return length if allows_body else None

    def _body_chunks(self, remaining: int):
        while remaining:
            chunk = self.rfile.read(min(remaining, 64 * 1024))
            if not chunk:
                raise ValueError("Corpo HTTP incompleto.")
            remaining -= len(chunk)
            yield chunk

    def _upload_error(self, status: int, code: str):
        body = json.dumps({"error": {"code": code}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _forward(self):
        self.close_connection = True
        path, _, query = self.path.partition("?")
        panel_path = path in {"/", "/index.php"}
        gateway_path = CODEX_API_PATTERN.fullmatch(path) or CONVERSATION_PATTERN.fullmatch(path)
        oauth_path = path in OAUTH_CALLBACKS or OAUTH_RESULT_PATTERN.fullmatch(path)
        if not (panel_path or gateway_path or oauth_path or path in PWA_PATHS or ASSET_PATTERN.fullmatch(path)):
            self.send_error(404)
            return
        upload = self.command == "POST" and UPLOAD_PATTERN.fullmatch(path) is not None
        try:
            headers = self._request_headers()
            params = parse_qs(query, max_num_fields=64) if panel_path and self.command == "POST" else {}
            skills_api = params.get("section") == ["skills"] and len(params.get("api", [])) == 1
            length = self._request_body_length(upload, skills_api)
        except PanelLaunchError:
            self._upload_error(503, "service_unavailable")
            return
        except OverflowError:
            if upload:
                self._upload_error(413, "attachment_too_large")
            else:
                self.send_error(413)
            return
        except ValueError:
            self.send_error(400)
            return
        except OSError:
            return
        if oauth_path and self.command != "GET":
            self.send_response(405)
            self.send_header("Allow", "GET")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.command in {"PATCH", "DELETE"} and not gateway_path:
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD, POST" if panel_path else "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if oauth_path:
            try:
                upstream = _callbacks_connection()
            except (OSError, ValueError):
                self.send_error(503)
                return
            # A requisição OAuth usa o host validado e dispensa qualquer sessão administrativa.
            headers = {"Host": headers["Host"], "Connection": "close"}
        else:
            upstream = http.client.HTTPConnection(BACKEND_HOST, self.server.backend_port, timeout=510)
        try:
            body = None
            if length is not None:
                headers["Content-Length"] = str(length)
                body = self._body_chunks(length)
            upstream.request(self.command, self.path, body=body, headers=headers)
            response = upstream.getresponse()
        except ValueError:
            upstream.close()
            self.send_error(400)
            return
        except (http.client.HTTPException, OSError):
            upstream.close()
            self.send_error(503 if oauth_path else 502)
            return
        try:
            self.send_response_only(response.status)
            for name, value in response.getheaders():
                if name.lower() not in HOP_HEADERS and (not oauth_path or name.lower() != "set-cookie"):
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(response, self.wfile, length=64 * 1024)
        except (http.client.HTTPException, OSError):
            pass
        finally:
            upstream.close()

    do_GET = _forward
    do_HEAD = _forward
    do_POST = _forward
    do_PATCH = _forward
    do_DELETE = _forward


class _TlsProxy(ThreadingHTTPServer):
    daemon_threads = True
    timeout = 0.5

    def __init__(self, address: tuple[str, int], context: ssl.SSLContext, backend_port: int, proxy_token: str, hostname: str | None = None):
        self.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        self.backend_port = backend_port
        self.proxy_token = proxy_token
        self.allowed_hosts = {address[0], hostname}
        self.tunnel_origin = None
        self._slots = threading.BoundedSemaphore(16)
        super().__init__(address, _ProxyHandler)
        try:
            self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        except BaseException:
            self.server_close()
            raise

    def accepts_host(self, hostname: str, port: int | None, client: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        if hostname in self.allowed_hosts:
            return port in {None, self.server_port}
        return (self.tunnel_origin is not None and (client.is_loopback or str(client) == self.server_address[0])
                and port in {None, 443} and self.tunnel_origin.allows_public_hostname(hostname))

    def process_request(self, request, client_address):
        client = ipaddress.ip_address(client_address[0].split("%", 1)[0])
        if (not client.is_loopback and not _lan_ip(client)) or not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, _request, _client_address):
        # Falhas de handshake e desconexões não imprimem dados do cliente.
        pass


def _authority(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _readiness(process: subprocess.Popen, host: str, port: int, token: str) -> bool:
    deadline = time.monotonic() + 5
    expected = token.encode("ascii")
    while process.poll() is None and time.monotonic() < deadline:
        connection = http.client.HTTPConnection(host, port, timeout=0.25)
        try:
            connection.request("GET", READY_PATH)
            response = connection.getresponse()
            if response.status == 200 and response.read(len(expected) + 1) == expected:
                return process.poll() is None
        except (http.client.HTTPException, OSError):
            pass
        finally:
            connection.close()
        time.sleep(0.1)
    return False


def _start_php(php: Path, host: str, port: int, ready: str, proxy_token: str = "") -> subprocess.Popen:
    removed = {"PHP_CLI_SERVER_WORKERS", "ONMYOJI_WEBUI_PASSWORD", "ONMYOJI_WEBUI_PROXY_TOKEN"}
    environment = {key: value for key, value in os.environ.items() if key not in removed and not key.startswith("ONMYOJI_SETUP_")}
    if proxy_token:
        environment["ONMYOJI_WEBUI_PROXY_TOKEN"] = proxy_token
    environment["ONMYOJI_WEBUI_READY_TOKEN"] = ready
    php_tmp = ROOT / "tmp/web-ui/php"
    if php_tmp.resolve() != php_tmp:
        raise PanelLaunchError("Diretório temporário do PHP inválido.")
    php_tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
    return subprocess.Popen(
        [str(php), "-d", "display_errors=0", "-d", f"sys_temp_dir={php_tmp}", "-S", _authority(host, port), "-t",
         str(ROOT / "webui" / "public"), str(ROOT / "webui" / "panel_router.php")],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _tls_context(certificate: Path, key: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(certificate, key, password=lambda: "")
    except (OSError, ssl.SSLError) as error:
        raise PanelLaunchError("Não foi possível carregar o certificado e a chave privada PEM do painel.") from error
    return context


def _register_tunnel_origin(host: str, port: int, certificate: Path, hostname: str | None):
    try:
        from onmyoji_daemon.cloudflare_tunnel.management.panel_origin import PanelOriginRegistration

        return PanelOriginRegistration(ROOT, host, port, certificate, hostname)
    except (ImportError, OSError, ValueError):
        print("A origem HTTPS do painel não pôde ser registrada para o Cloudflare Tunnel.", file=sys.stderr, flush=True)
        return None


def _serve(php: Path, listen: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, context: ssl.SSLContext | None,
           hostname: str | None, certificate: Path | None = None) -> None:
    host = str(listen)
    ready = secrets.token_urlsafe(32)
    process = None
    try:
        if context is None:
            process = _start_php(php, host, port, ready)
            if not _readiness(process, host, port, ready):
                raise PanelLaunchError("Não foi possível iniciar o PHP no endereço local informado.")
            print(f"Painel Onmyōji em http://{_authority(host, port)}/", flush=True)
            print("Ctrl+C encerra o painel.", flush=True)
            process.wait()
        else:
            for _ in range(3):
                backend_port = available_port()
                proxy_token = secrets.token_urlsafe(32)
                process = _start_php(php, BACKEND_HOST, backend_port, ready, proxy_token)
                if _readiness(process, BACKEND_HOST, backend_port, ready):
                    break
                stop_server(process)
            else:
                raise PanelLaunchError("Não foi possível iniciar o PHP em uma porta local para o proxy HTTPS.")
            try:
                with _TlsProxy((host, port), context, backend_port, proxy_token, hostname) as proxy:
                    registration = _register_tunnel_origin(host, port, certificate, hostname) if certificate else None
                    proxy.tunnel_origin = registration
                    print(f"Painel Onmyōji em https://{_authority(hostname or host, port)}/", flush=True)
                    print("Ctrl+C encerra o painel.", flush=True)
                    try:
                        while process.poll() is None:
                            if registration is not None:
                                try:
                                    registration.refresh()
                                except OSError:
                                    pass  # Mantém o painel acessível e repete no próximo heartbeat.
                            proxy.handle_request()
                    finally:
                        if registration is not None:
                            try:
                                registration.close()
                            except OSError:
                                pass  # O daemon descarta registros que deixarem de receber heartbeats.
            except OSError as error:
                raise PanelLaunchError("Não foi possível abrir o endereço informado para o painel HTTPS.") from error
        raise PanelLaunchError("O servidor PHP encerrou durante a execução do painel.")
    finally:
        if process is not None:
            stop_server(process)


def main() -> int:
    parser = argparse.ArgumentParser(description="Painel Onmyōji com acesso local ou HTTPS em endereço explícito.")
    parser.add_argument("--listen", default="127.0.0.1", help="IP de escuta. Use certificado e chave para rede.")
    parser.add_argument("--port", type=int, help="Porta de escuta. Padrão 8080 local ou 8443 com HTTPS.")
    parser.add_argument("--cert", type=Path, help="Certificado ou cadeia PEM para HTTPS.")
    parser.add_argument("--key", type=Path, help="Chave privada PEM para HTTPS.")
    parser.add_argument("--lan-hostname", help="Nome DNS local adicional coberto pelo certificado.")
    arguments = parser.parse_args()
    try:
        listen = ipaddress.ip_address(arguments.listen)
    except ValueError:
        parser.error("informe um endereço IPv4 ou IPv6 válido em --listen")
    if getattr(listen, "scope_id", None):
        parser.error("informe o endereço IPv6 sem sufixo de interface")
    local = listen.is_loopback
    if local and str(listen) not in {"127.0.0.1", "::1"}:
        parser.error("use 127.0.0.1 ou ::1 para acesso local")
    if not local and not _lan_ip(listen):
        parser.error("o acesso de rede exige um endereço privado RFC 1918 ou IPv6 ULA explícito")
    port = arguments.port if arguments.port is not None else (8080 if local else 8443)
    if not 1 <= port <= 65535:
        parser.error("--port deve estar entre 1 e 65535")
    if local and (arguments.cert or arguments.key or arguments.lan_hostname):
        parser.error("as opções TLS exigem um endereço explícito de rede")
    if not local and (not arguments.cert or not arguments.key):
        parser.error("o acesso de rede exige --cert e --key para HTTPS")
    hostname = arguments.lan_hostname.rstrip(".").lower() if arguments.lan_hostname else None
    if hostname is not None and (
        len(hostname) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in hostname.split("."))
    ):
        parser.error("informe um nome DNS válido em --lan-hostname")

    try:
        context = None if local else _tls_context(arguments.cert, arguments.key)
        php = find_php(ROOT)
        if php is None:
            raise PanelLaunchError("PHP CLI compatível não encontrado. Use PHP 8.1 ou superior com sessões, proc_open e hash de senhas.")
        _serve(php, listen, port, context, hostname, arguments.cert)
    except KeyboardInterrupt:
        return 0
    except (PanelLaunchError, OSError) as error:
        message = str(error) if isinstance(error, PanelLaunchError) else "Não foi possível iniciar o painel Onmyōji."
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

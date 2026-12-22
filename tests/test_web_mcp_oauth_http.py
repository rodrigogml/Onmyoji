"""Da tela de perfis ao cofre via RPC de Callbacks, sem contatar Google ou Spotify."""
from __future__ import annotations

from contextlib import contextmanager
from http.client import HTTPSConnection
import json
import secrets
import ssl
import threading
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from onmyoji_daemon.callbacks.service import CallbacksService
from onmyoji_daemon.mcp import oauth_broker
from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.rpc import RpcError, RpcServer
from onmyoji_daemon.state_layout import daemon_runtime_path
from tests.test_web_mcp_profile_catalog_http import HEADERS, PASSWORD, profile_panel, revision
from tests.web_admin_http import csrf_from, new_browser, open_panel
from tests.web_chromium import run_browser_check


ORIGIN = "https://painel.example.test"


@contextmanager
def callback_rpc(root, handler):
    token = secrets.token_urlsafe(32)
    rpc = RpcServer("127.0.0.1", 0, token, handler)
    runtime = daemon_runtime_path(root)
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "endpoint.json").write_text(json.dumps({"host": rpc.host, "port": rpc.port, "token": token}), encoding="utf-8")
    stop = threading.Event()
    worker = threading.Thread(target=rpc.serve_forever, args=(stop,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        rpc.close()
        worker.join(timeout=3)


@pytest.fixture
def published_callbacks(tmp_path, profile_panel, monkeypatch):
    """Usa o adaptador em subprocesso com a troca de código simulada na cópia temporária."""
    source = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/mcp"
    monkeypatch.setattr(oauth_broker, "__file__", str(source / "oauth_broker.py"))
    with (source / "profile_oauth.py").open("a", encoding="utf-8") as script:
        script.write("""
def _exchange(endpoint, fields, timeout):
    assert fields['code'] == 'fixture-authorization'
    assert fields['client_id'] == 'fixture-public-id' and fields['code_verifier']
    assert fields.get('client_secret') == ('fixture-private' if 'googleapis' in endpoint else None)
    return 'fixture-refresh'
""")
    for provider in ("google", "spotify"):
        with (source / provider / "service.py").open("a", encoding="utf-8") as script:
            script.write(f"""
def fixture_account(self, profile, defaults, operation, arguments):
    values = self._secrets(profile)
    assert values[0] == 'fixture-public-id' and values[-1] == 'fixture-refresh'
    return {{'emailAddress': 'private@example.test', 'id': 'private-account'}}

{provider.title()}Service._request = fixture_account
""")
    service = CallbacksService(tmp_path, tmp_path / "configs/daemon/services/callbacks", 0)
    service.start_http()
    try:
        service.rpc("callbacks.publication.update", {"web_origin": ORIGIN})
        with callback_rpc(tmp_path, service.rpc):
            yield service
    finally:
        service.stop_http()


@pytest.mark.parametrize("provider", ["google", "spotify"])
def test_web_profiles_authorize_and_activate_with_a_real_callback(profile_panel, published_callbacks, tmp_path, provider):
    from pykeepass import PyKeePass

    base, browser, _, vault = profile_panel
    path = f"/?menu=settings&section=mcp-{provider}"
    uri = f"{ORIGIN}/oauth/mcp/{provider}/callback"
    assert open_panel(new_browser()[0], base, path, headers=HEADERS)[0] == 401
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and "Perfis " + provider.title() in page and uri in page
    assert 'name="client_id_field"' in page and ('name="client_secret"' in page) == (provider == "google")
    csrf, initial = csrf_from(page), revision(page)

    def post(action, version, **extra):
        body = {"csrf": csrf, "name": "conta", "revision": version, "action": f"mcp-{provider}:{action}", **extra}
        code, headers, raw = open_panel(browser, base, path, body, headers=HEADERS)
        assert "no-store" in headers["Cache-Control"]
        assert not any(text in raw for text in ("fixture-private", "fixture-refresh", "private@example.test", "private-account"))
        return code, json.loads(raw)

    inputs = {"description": "Conta de trabalho", "credential_profile": "operacional", "client_id_field": "username"}
    if provider == "google":
        inputs.update(oauth_profile="pessoal", user_id="me", client_secret_field="password",
                      readable_roots="leitura\nsegundo", writable_roots="gravacao")
    else:
        inputs.update(callback_port="8900", refresh_token_field="password")
    status, inspect = post("inspect", initial, editor_action="create", **inputs)
    assert status == 200 and inspect["profileEntry"]["state"] == "missing"
    secret = {"client_secret": "fixture-private"} if provider == "google" else {}
    status, result = post("create", initial, **inputs, credential_ticket=inspect["profileEntry"]["ticket"],
                          client_id="fixture-public-id", **secret)
    assert status == 200, result["message"]
    assert "fixture-public-id" not in result["markup"] and f'mcp-{provider}-authorize-conta' in result["markup"]
    config = McpConfiguration(tmp_path)
    document = getattr(config, provider)()
    profile = document["profiles"]["conta"]
    assert not profile["enabled"]
    if provider == "google":
        assert profile["readable_roots"] == ["leitura", "segundo"] and profile["writable_roots"] == ["gravacao"]
    else:
        assert profile["callback_port"] == 8900
    current = revision(result["markup"])
    assert post("enable", current)[0] == 422
    assert post("oauth_active", current)[1]["oauth"] == {"status": "idle"}
    assert post("oauth_start", current, confirm="1", callback_url=uri, csrf="invalid")[0] == 403
    assert post("oauth_start", initial, confirm="1", callback_url=uri)[0] == 409
    assert post("oauth_start", current, confirm="1", callback_url=uri + "/")[1]["errorCode"] == "callback_changed"
    assert post("oauth_start", current, confirm="0", callback_url=uri)[1]["errorCode"] == "confirmation_required"
    code, start = post("oauth_start", current, confirm="1", callback_url=uri)
    assert code == 200, start
    session = start["oauth"]["sessionId"]
    consent = urlsplit(start["oauth"]["authorizationUrl"])
    params = parse_qs(consent.query)
    assert consent.hostname == f"accounts.{provider}.com"
    assert params["redirect_uri"] == [uri] and params["code_challenge_method"] == ["S256"]
    assert post("oauth_active", current)[1]["oauth"] == {"sessionId": session, "status": "awaiting"}
    assert post("oauth_status", current, session_id=session, name="outro")[0] == 422

    service = published_callbacks
    connection = HTTPSConnection("127.0.0.1", service.http_port, timeout=30,
                                 context=ssl.create_default_context(cafile=str(service.tls_dir / "ca.pem")))
    try:
        target = urlsplit(uri).path + "?" + urlencode({"code": "fixture-authorization", "state": params["state"][0]})
        connection.request("GET", target, headers={"Host": urlsplit(uri).netloc})
        response = connection.getresponse()
        response.read()
        assert response.status == 303 and response.getheader("Location") == "/oauth/result/" + session
    finally:
        connection.close()
    assert post("oauth_status", current, session_id=session)[1]["oauth"] == {"sessionId": session, "status": "completed"}
    assert post("test", current)[0] == 200
    status, enabled = post("enable", current)
    assert status == 200 and getattr(config, provider)()["profiles"]["conta"]["enabled"]
    status, disabled = post("disable", revision(enabled["markup"]))
    assert status == 200
    assert post("remove", revision(disabled["markup"]), confirm="1")[0] == 200
    assert not getattr(config, provider)()["profiles"]
    keepass = PyKeePass(vault, password=PASSWORD)
    entry = keepass.find_entries(username="fixture-public-id", first=True)
    if provider == "google":
        assert json.loads(entry.notes)["profiles"]["pessoal"]["refresh_token"] == "fixture-refresh"
    else:
        assert entry.password == "fixture-refresh"


def test_settings_navigation_consent_and_cancellation_on_phone_tablet_and_desktop(profile_panel, tmp_path):
    base, _, cookies, _ = profile_panel
    config = McpConfiguration(tmp_path)
    profile = {"credential_profile": "operacional", "description": "Conta de trabalho",
               "client_id_field": "username", "enabled": False}
    google = config.google()
    google["profiles"]["conta"] = dict(profile, credential_entry_path="Google", client_secret_field="password",
                                       user_id="me", oauth_profile="trabalho", readable_roots=[], writable_roots=[])
    config.save_google(google)
    spotify = config.spotify()
    spotify["profiles"]["conta"] = dict(profile, credential_entry_path="Spotify", refresh_token_field="password",
                                        callback_port=8888)
    config.save_spotify(spotify)
    operations = []
    session = "5" * 32

    def simulate(method, args):
        if method == "callbacks.status":
            return {"http_ready": True, "publication": {"web_ready": True, "web_origin": ORIGIN}}
        assert args["profile"] == "conta"
        integration = args["integration"]
        operations.append((integration, method))
        if method == "callbacks.oauth.active":
            return None
        if method == "callbacks.oauth.start":
            assert args["confirm"] is True
            callback = args["expected_callback"]
            assert callback == ORIGIN + f"/oauth/mcp/{integration}/callback"
            link = ("https://accounts.google.com/o/oauth2/v2/auth" if integration == "google"
                    else "https://accounts.spotify.com/authorize")
            query = urlencode({"state": "state-for-test", "redirect_uri": callback, "response_type": "code",
                               "client_id": "public-id", "scope": "example", "code_challenge_method": "S256",
                               "code_challenge": "fixture-challenge"})
            return {"sessionId": session, "callbackUrl": callback, "authorizationUrl": link + "?" + query,
                    "status": "awaiting"}
        assert args["session_id"] == session
        if method == "callbacks.oauth.cancel":
            assert args["confirm"] is True
        else:
            assert method == "callbacks.oauth.status"
            if integration == "google" and operations.count((integration, method)) == 1:
                raise RpcError("Consulta indisponível", "service_unavailable")
        return {"id": session, "profile": "conta", "integration": integration,
                "status": "cancelled" if method == "callbacks.oauth.cancel" else "completed"}

    with callback_rpc(tmp_path, simulate):
        run_browser_check(tmp_path, base, cookies, r"""
        const click = sel => evaluate('document.querySelector(' + JSON.stringify(sel) + ').click()');
        const resize = width => command('Emulation.setDeviceMetricsOverride',
            { width, height: 760, deviceScaleFactor: 1, mobile: width < 900 });
        await resize(1366);
        await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-todoist'});
        await waitFor("document.readyState === 'complete' && document.querySelector('.section-link[href*=\"mcp-google\"]')", 'Menu ausente.');
        for (const provider of ['google', 'spotify']) {
            const section = '#mcp-' + provider;
            const dialog = section + '-oauth-conta';
            await resize(1366);
            await click('.section-link[href*="mcp-' + provider + '"]');
            await waitFor(`document.querySelector('${section}-authorize-conta')`, 'Perfil não carregado.');
            await click(section + '-edit-conta');
            const form = section + '-editor-conta';
            await waitFor(`document.querySelector('${form}').open`, 'O editor não abriu.');
            if (!await evaluate(`(() => {
                const editor = document.querySelector('${form}');
                const secret = editor.querySelector('[name=refresh_token_field], [name=client_secret_field]');
                secret.value = editor.querySelector('[name=client_id_field]').value;
                secret.dispatchEvent(new Event('input', {bubbles:true}));
                secret.checkValidity();
                return !secret.validity.valid && (editor.querySelector('[name=readable_roots]')?.closest('details') !== undefined) === ('${provider}' === 'google');
            })()`)) throw Error('Os campos OAuth do editor são inválidos.');
            await evaluate(`document.querySelector('${form}').close()`);
            await click(section + '-authorize-conta');
            await waitFor(`document.querySelector('${dialog}').open && !document.querySelector('${dialog} [data-oauth-action=start]').disabled`,
                          'O diálogo não conseguiu consultar a sessão.');
            for (const width of [1366, 768, 320]) {
                await resize(width);
                await waitFor(`(() => {
                    const dialog = document.querySelector('${dialog}');
                    const row = document.querySelector('${section}-profile-conta');
                    const actions = [...row.querySelectorAll('button')];
                    return dialog.scrollWidth <= dialog.clientWidth && actions.length === 5
                        && row.scrollWidth <= row.clientWidth && actions.every(item => {
                            const box = item.getBoundingClientRect();
                            return box.left >= 0 && box.right <= innerWidth && box.width > 0;
                        });
                })()`, 'Conteúdo fora da largura ' + width);
            }
            await click(dialog + ' [data-oauth-action=start]');
            const consent = `document.querySelector('${dialog} [data-oauth-consent]')`;
            await waitFor(`!${consent}.hidden && ${consent}.hostname === 'accounts.${provider}.com'`, 'Link ausente.');
            if (provider === 'spotify') {
                await click(dialog + ' [data-oauth-action=cancel]');
            } else {
                const retry = dialog + ' [data-oauth-action=active]';
                await waitFor(`!document.querySelector('${retry}').hidden`, 'Não foi possível repetir a consulta.');
                await click(retry);
            }
            const text = provider === 'spotify' ? 'cancelada' : 'autorizada';
            await waitFor(`document.querySelector('${dialog} [data-oauth-status]').textContent.includes('${text}') &&
                ${consent}.hidden && !${consent}.hasAttribute('href')`, 'O resultado não encerrou o consentimento.');
            await click(dialog + ' [data-portal-close-dialog]');
        }
        """)
    assert operations.count(("google", "callbacks.oauth.status")) == 2
    assert ("spotify", "callbacks.oauth.cancel") in operations

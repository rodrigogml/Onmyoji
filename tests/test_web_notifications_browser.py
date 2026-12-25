"""Portal, inscrição e clique em avisos com o Gateway real e perfis locais descartáveis."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import ssl
import urllib.request

import pytest

from onmyoji_daemon.telegram import Gateway
from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import ADMIN, PASSWORD, create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


PATH = "/api/conversations/notifications"
DEVICE = "a" * 32


@pytest.fixture
def lab(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    owner = json.loads((tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8"))["id"]
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled=true", encoding="utf-8")
    monkeypatch.setattr(Gateway, "web_planning_available", lambda *_: False)
    gateway = gateway_for(tmp_path)
    monkeypatch.setattr(gateway.store.web, "next_automatic_title", lambda: None)
    with closing(gateway.database), closing(start_web_conversations(gateway)) as api:
        monkeypatch.setattr(api.notifications.push, "send", lambda *args: pytest.fail("Nenhum push externo no teste"))
        yield php, owner, gateway, api


def publish(gateway, owner):
    target = "email-event:avisos"
    gateway._ensure_conversation(target)
    inbox = gateway.store.enqueue(target, 0, "Mensagem privada da caixa", [], {}, origin="event")
    event = {"response_channel": {"type": "web_new", "value": owner}, "thread_policy": "reuse",
             "event_type": "email.received", "event_source": "mcp.email",
             "execution": {"model": "", "reasoning_effort": "", "service_tier": ""}}
    with gateway.database_lock, gateway.database:
        assert gateway.store.web.publish_event(inbox, event, "Confira o contrato recebido.", None) == "confirmed"
        return gateway.database.execute("SELECT conversation_id FROM web_messages WHERE inbox_id=?", (inbox,)).fetchone()[0]


def test_notice_api_protected_by_login_origin_csrf_and_device_logout(lab, tmp_path, monkeypatch):
    php, owner, gateway, api = lab
    certificate, key = tls_certificate(tmp_path)
    browser, _ = new_browser(urllib.request.HTTPSHandler(
        context=ssl.create_default_context(cafile=str(certificate))))
    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(certificate, key)) as (url, server):
        assert request(browser, url, PATH)[0] == 401
        old = publish(gateway, owner)
        link = "/?section=conversas&conversation=" + old
        status, _, login = open_panel(browser, url, link)
        assert status == 401 and "auth=entrar&amp;section=conversas&amp;conversation=" + old in login
        status, _, html = open_panel(browser, url, "/?auth=entrar&section=conversas&conversation=" + old, {
            "csrf": csrf_from(login), "username": ADMIN, "password": PASSWORD,
        })
        assert status == 200 and 'data-portal-chat="live"' in html
        csrf = csrf_from(html)
        body = {"action": "register", "device": DEVICE, "label": "Computador", "subscription": None}
        assert request(browser, url, PATH, body)[0] == 403
        assert request(browser, url, PATH, body, csrf=csrf, headers={"Origin": "https://example.org"})[0] == 403
        assert request(browser, url, PATH, dict(body, owner=owner), csrf=csrf)[0] == 400
        assert request(browser, url, PATH, method="DELETE", data={}, csrf=csrf)[0] == 405
        assert request(browser, url, PATH + "?owner=x")[0] == 400
        assert request(browser, url, PATH) == (200, {"devices": []})
        assert request(browser, url, PATH, body, csrf=csrf)[0] == 200
        assert request(browser, url, PATH, body, csrf=csrf)[0] == 200
        status, devices = request(browser, url, PATH)
        assert status == 200 and len(devices["devices"]) == 1
        assert DEVICE not in json.dumps(devices) and owner not in json.dumps(devices)
        claim = {"action": "claim", "device": DEVICE}
        assert request(browser, url, PATH, claim, csrf=csrf)[1]["items"] == []
        chat = publish(gateway, owner)
        status, delivery = request(browser, url, PATH, claim, csrf=csrf)
        assert status == 200 and len(delivery["items"]) == 1 and delivery["items"][0]["conversation"] == chat
        assert "contrato" not in json.dumps(delivery)
        assert request(browser, url, PATH, dict(claim, action="ack", ticket=delivery["ticket"]), csrf=csrf)[0] == 200
        assert request(browser, url, PATH, claim, csrf=csrf)[1]["items"] == []
        assert not gateway.store.web_history(owner, chat)["conversation"]["read_state"]["last_read_sequence"]
        open_panel(browser, url, "/?auth=sair", {"csrf": csrf, "notice_device": DEVICE})
        assert request(browser, url, PATH)[0] == 401
        assert api.notifications.store.devices(owner) == []


def test_mobile_link_survives_login_and_never_opens_an_unrelated_chat(lab, tmp_path, monkeypatch):
    php, owner, gateway, api = lab
    target = publish(gateway, owner)
    gateway.store.web_create(owner, "Outra conversa mais recente")
    script = "const target = " + json.dumps(target) + ";\n" + r"""
        await command('Page.enable');
        await command('Emulation.setFocusEmulationEnabled', {enabled:true});
        await command('Emulation.setDeviceMetricsOverride', {width:390,height:844,mobile:true,deviceScaleFactor:1});
        const link = base + '/?section=conversas&conversation=';
        await command('Page.navigate', {url:link + target});
        await waitFor("document.querySelector('#admin-username')", 'A sessão expirada deveria exigir login.');
        await evaluate(`(() => {
            const [user, password] = __CREDENTIALS__;
            const form = document.querySelector('.admin-login form');
            form.elements.username.value = user;
            form.elements.password.value = password;
            form.requestSubmit();
        })()`);
        await waitFor("document.querySelector('[data-chat-panel=messages] [data-chat-message-text]')?.textContent.includes('Confira o contrato recebido.')",
            'O login no celular não abriu as mensagens da conversa vinculada.');
        await command('Page.navigate', {url:link + 'X'.repeat(24)});
        await waitFor("document.querySelector('#portal-notifications')?.textContent.includes('não está mais disponível')",
            'A conversa excluída deveria gerar um aviso.');
        if (await evaluate("!!document.querySelector('[data-chat-has-conversation], [data-chat-thread][aria-current]')"))
            throw Error('Um vínculo inválido abriu outra conversa.');
    """
    with panel(php, tmp_path, monkeypatch, proxied=True) as (url, server):
        run_browser_check(tmp_path, url, [], script.replace("__CREDENTIALS__", json.dumps([ADMIN, PASSWORD])))


def test_portal_notice_opens_exact_chat_and_keeps_the_draft(lab, tmp_path, monkeypatch):
    php, owner, gateway, api = lab
    draft = gateway.store.web_create(owner, "Rascunho de origem")["id"]
    original = api.notifications.store.test
    chats = []

    def publish_when_testing(who, device):
        result = original(who, device)
        chats.append(publish(gateway, owner))
        return result

    monkeypatch.setattr(api.notifications.store, "test", publish_when_testing)
    browser, cookies = new_browser()
    script = "const draft = " + json.dumps(draft) + ";\n" + r"""
        await command('Page.enable');
        await command('Emulation.setFocusEmulationEnabled', {enabled:true});
        await command('Browser.setPermission', {permission:{name:'notifications'}, setting:'denied', origin:base});
        await command('Emulation.setDeviceMetricsOverride', {width:1100,height:850,mobile:false,deviceScaleFactor:1});
        await command('Page.navigate', {url: base + '/?section=conversas&conversation=' + draft});
        await waitFor("document.querySelector('[data-chat-has-conversation] [data-chat-input]:enabled')", 'Chat de origem indisponível.');
        const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
        const menu = 'a.section-link[href="?section=notificacoes"]';
        await evaluate(`(() => {
            const input = document.querySelector('[data-chat-input]');
            input.value = 'rascunho que precisa ficar';
            input.dispatchEvent(new Event('input', {bubbles:true}));
        })()`);
        await click(menu);
        const ready = "document.querySelector('[data-notice-portal]:enabled:not([hidden])')";
        await waitFor(ready, 'Configuração de notificações indisponível.');
        if (!await evaluate("document.querySelector('[data-notice-push]').hidden && document.querySelector('[data-notice-permission]').textContent.includes('bloqueada')"))
            throw Error('O estado da permissão bloqueada deveria permitir usar só o portal.');
        await click('[data-notice-portal]');
        await waitFor("document.querySelector('[data-notice-email]:enabled:checked') && document.querySelector('[data-notice-devices] li')",
            'Ativação no portal não confirmada.');
        await click('[data-notice-email]');
        await waitFor("document.querySelector('[data-notice-email]:enabled:not(:checked)') && document.querySelector('[data-notice-devices]').textContent.includes('desativados')",
            'Preferência não foi salva.');
        await click('[data-notice-email]');
        await waitFor("document.querySelector('[data-notice-email]:enabled:checked')", 'Preferência não foi restaurada.');
        await click('[data-notice-test]');
        await waitFor("document.querySelector('#portal-notifications a.portal-notification-link') && document.querySelector('#portal-notifications').textContent.includes('funcionando')",
            'Não chegaram os avisos do teste e do evento.');
        const before = await evaluate(`(async () => {
            const links = [...document.querySelectorAll('.portal-notification-link')];
            const chat = new URL(links[0].href).searchParams.get('conversation');
            const history = await fetch('/api/conversations/' + chat + '/messages').then(r => r.json());
            return [links.length, history.conversation.read_state.last_read_sequence, document.querySelector('#portal-notifications').textContent];
        })()`);
        if (before[0] !== 1 || before[1] || before[2].includes('contrato')) throw Error('Leitura prematura, vazamento ou aviso duplicado.');
        await click('.portal-notification-link');
        await waitFor("document.querySelector('[data-chat-message-text]')?.textContent.includes('Confira o contrato recebido.')",
            'O clique não abriu a conversa criada pelo monitor.');
        await waitFor(`document.querySelector('[data-chat-thread="${draft}"]')`, 'Conversa anterior ausente.');
        await click('[data-chat-thread="' + draft + '"]');
        await waitFor("document.querySelector('[data-chat-input]').value === 'rascunho que precisa ficar'", 'A notificação apagou o rascunho.');
        await click(menu);
        await waitFor("document.querySelector('[data-notice-devices] button:enabled')", 'Dispositivo ausente ao retornar.');
        await command('Emulation.setDeviceMetricsOverride', {width:320,height:780,mobile:false,deviceScaleFactor:1});
        await waitFor("innerWidth === 320 && document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('.notice-settings .content-panel')].every(p=>p.scrollWidth <= p.clientWidth+1)",
            'A tela de notificações transbordou no celular.');
        await click('[data-notice-devices] button');
        await waitFor("document.querySelector('dialog[data-notice-confirm][open]')", 'Remoção sem confirmação.');
        await click('[data-notice-confirm] button[value=remove]');
        await waitFor("!document.querySelector('[data-notice-empty]').hidden && document.querySelector('[data-notice-email]:disabled')",
            'O dispositivo não foi removido.');
    """
    with panel(php, tmp_path, monkeypatch, proxied=True) as (url, server):
        sign_in(browser, url, server=server)
        run_browser_check(tmp_path, url, cookies, script)
    assert len(chats) == 1
    assert gateway.store.web_history(owner, chats[0])["conversation"]["read_state"]["last_read_sequence"] == 1
    assert not api.notifications.store.devices(owner)


def test_web_push_registration_worker_and_system_test(lab, tmp_path, monkeypatch):
    """Exercita o SW real no Chromium, com credenciais e servidor de push sintéticos."""
    pytest.importorskip("pywebpush")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import base64

    php, owner, gateway, api = lab
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    subscription = {"endpoint": "https://fcm.googleapis.com/fcm/send/local-wn-test", "keys": {
        "p256dh": base64.urlsafe_b64encode(pub).decode().rstrip("="),
        "auth": base64.urlsafe_b64encode(b"1" * 16).decode().rstrip("=")}}
    sent = []

    def send(data, subject, payload, ttl):
        sent.append((data, subject, payload, ttl))
        return 201, 0

    monkeypatch.setattr(api.notifications.push, "send", send)
    # Chromium sem interface pode resolver showNotification e devolver [] em getNotifications.
    # Na cópia descartável, observe a chamada nativa e simule apenas o clique e a abertura da janela.
    worker = tmp_path / "webui/public/service-worker.js"
    with worker.open("a", encoding="utf-8") as source:
        source.write(r"""
const show = self.registration.showNotification.bind(self.registration);
const report = async data => (await self.clients.matchAll({type:'window'})).forEach(c => c.postMessage(data));
self.registration.showNotification = async (title, options) => {
    await show(title, options);
    await report({shown: {title, ...options}});
};
self.clients.openWindow = async url => report({opened: url});
self.addEventListener('message', event => {
    if (!event.data?.click) return;
    const click = new Event('notificationclick');
    click.notification = {data: event.data.click, close() {}};
    click.waitUntil = value => event.waitUntil(value);
    self.dispatchEvent(click);
});
""")
    browser, cookies = new_browser()
    script = "const sample = " + json.dumps(subscription) + ";\n" + r"""
        await command('Page.enable');
        await command('Emulation.setFocusEmulationEnabled', {enabled:true});
        await command('Browser.setPermission', {permission:{name:'notifications'},setting:'granted',origin:base});
        let serviceId;
        socket.addEventListener('message', ({data}) => {
            const msg = JSON.parse(data);
            if (msg.method !== 'ServiceWorker.workerRegistrationUpdated') return;
            for (const reg of msg.params.registrations) if (reg.scopeURL === base + '/') serviceId = reg.registrationId;
        });
        await command('ServiceWorker.enable');
        const mock = (sub => {
            let subscription;
            PushManager.prototype.getSubscription = async () => subscription;
            PushManager.prototype.subscribe = async options => {
                if (!options.userVisibleOnly || options.applicationServerKey?.length !== 65) throw Error('Invalid subscription options.');
                window.subscribed = true;
                return subscription = { toJSON: () => sub, unsubscribe: async () => { subscription = null; } };
            };
        }).toString();
        await command('Page.addScriptToEvaluateOnNewDocument', {source:'(' + mock + ')(' + JSON.stringify(sample) + ')'});
        await command('Page.navigate', {url:base + '/?section=notificacoes'});
        const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
        await waitFor("document.querySelector('[data-notice-push]:not([hidden]):enabled') && navigator.serviceWorker?.controller",
            'O navegador não pôde ativar o Web Push.');
        if (await evaluate('!!window.subscribed')) throw Error('Inscrição sem consentimento.');
        await click('[data-notice-push]');
        await waitFor("window.subscribed && document.querySelector('[data-notice-state]').textContent === 'Portal e sistema'",
            'A inscrição não foi ativada.');
        await click('[data-notice-test]');
        await waitFor("document.querySelector('[data-notice-status]').textContent.includes('aceitou o teste')",
            'O teste não seguiu o transporte do sistema.');
        if (!serviceId) throw Error('Não foi registrado o service worker.');
        const payload = { id:'z'.repeat(24), kind:'email.received', title:'Portal de teste', conversation:'x'.repeat(24) };
        await evaluate("navigator.serviceWorker.addEventListener('message', e => Object.assign(window, e.data))");
        await command('ServiceWorker.deliverPushMessage', {origin:base,registrationId:serviceId,data:JSON.stringify(payload)});
        await waitFor("window.shown?.title === 'Portal de teste' && shown.body.includes('e-mail') && shown.data.conversation === 'x'.repeat(24) && shown.tag === 'onmyoji-' + 'z'.repeat(24)",
            'O service worker não apresentou o push recebido.');
        await evaluate("navigator.serviceWorker.controller.postMessage({click:shown.data})");
        await waitFor("window.opened === location.origin + '/?section=conversas&conversation=' + 'x'.repeat(24)",
            'O clique não apontou para a conversa correta.');
        await evaluate("navigator.serviceWorker.controller.postMessage({click:{...shown.data,conversation:'//example.org'}})");
        await waitFor("window.opened === location.origin + '/'", 'O worker aceitou um destino externo.');
        await evaluate("navigator.serviceWorker.ready.then(r => r.getNotifications()).then(list=>list.forEach(n=>n.close()))");
        await evaluate("document.querySelector('.admin-logout').requestSubmit()");
        await waitFor("document.querySelector('#admin-username')", 'O logout não encerrou a sessão.');
    """
    with panel(php, tmp_path, monkeypatch, proxied=True) as (url, server):
        sign_in(browser, url, server=server)
        run_browser_check(tmp_path, url, cookies, script)
    assert len(sent) == 1
    data, subject, payload, ttl = sent[0]
    assert data == subscription and subject == "https://127.0.0.1"
    assert payload["kind"] == "test" and payload["conversation"] is None and 0 < ttl <= 60
    assert api.notifications.store.devices(owner) == []

"""Exercita a autenticação do painel em sessões de navegadores independentes."""

from contextlib import contextmanager
from copy import copy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess

import pytest

from tests.web_chromium import run_browser_check
from tests.web_admin_http import ADMIN, PASSWORD, create_admin, csrf_from, new_browser, open_panel, sign_in, wait_for_panel


@pytest.fixture
def panel(tmp_path):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = {key: value for key, value in os.environ.items() if key not in {
        "ONMYOJI_WEBUI_PROXY_TOKEN", "PHP_CLI_SERVER_WORKERS", "ONMYOJI_SETUP_PASSWORD",
    }}

    @contextmanager
    def start(*, route_panel=False, **overrides):
        command = [php, "-d", "display_errors=0", "-S", address, "-t", "webui/public"]
        if route_panel:
            command.append("webui/panel_router.php")
        server = subprocess.Popen(
            command, cwd=tmp_path,
            env=environment | overrides, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            yield server
        finally:
            server.terminate()
            server.wait(timeout=10)

    return php, tmp_path, f"http://{address}", start


def test_panel_requires_installer_provisioning_and_protects_requests(panel):
    php, root, url, start = panel
    browser, _ = new_browser()
    with start() as server:
        status, _, page = wait_for_panel(browser, url, server)
        assert status == 503
        assert "Crie a conta de administrador" in page
        assert open_panel(browser, url, "/?auth=entrar", {"username": ADMIN, "password": PASSWORD})[0] == 503
        account = root / "configs/web-ui/admin-auth.json"
        account.parent.mkdir(parents=True, exist_ok=True)
        account.write_text("inválido", encoding="utf-8")
        status, _, unavailable = open_panel(browser, url, "/?auth=entrar")
        assert status == 503 and 'data-portal-message="error"' in unavailable
        assert 'href="/?auth=entrar">Verificar novamente' in unavailable
        account.unlink()
        create_admin(php, root)
        status, headers, page = open_panel(browser, url, "/?section=git")
        assert status == 401
        assert "Manter conectado neste dispositivo" in page
        assert "Atualização do sistema" not in page
        assert headers.get("WWW-Authenticate") is None
        token = csrf_from(page)
        status, _, expired = open_panel(browser, url, "/?auth=entrar", {"csrf": "invalid", "username": ADMIN, "password": PASSWORD})
        assert status == 403 and 'data-portal-message="error"' in expired
        assert "Sessão inválida" in expired and "Manter conectado neste dispositivo" in expired
        status, _, page = open_panel(browser, url, "/?auth=entrar", {"csrf": token, "username": ADMIN, "password": "incorrect"})
        assert status == 401
        assert "Usuário ou senha inválidos" in page
        assert 'data-portal-message="error"' in page and 'data-portal-standalone' in page
        assert "admin-login-error" not in page
        headers = {"Accept": "application/json"}
        status, response_headers, body = open_panel(browser, url, "/?section=git", {"action": "update:apply"}, headers=headers)
        assert status == 401 and "application/json" in response_headers["Content-Type"] and '"ok":false' in body


def test_authenticated_form_rejections_keep_the_page_and_error_status(panel):
    php, root, url, start = panel
    create_admin(php, root)
    browser, _ = new_browser()
    with start() as server:
        csrf = csrf_from(sign_in(browser, url, server=server))
        for fields, expected_status in [
            ({"csrf": "invalido", "action": "update:apply"}, 403),
            ({"csrf": csrf}, 400),
            ({"csrf": csrf, "revision": "", "action": "inexistente"}, 400),
        ]:
            status, _, page = open_panel(browser, url, "/?section=git", fields)
            assert status == expected_status
            assert 'data-portal-message="error"' in page and 'data-portal-view="git"' in page
            assert 'id="form-update:refresh-controls"' in page


def test_panel_opens_conversations_at_root_after_login_and_on_browser_back(panel):
    php, root, url, start = panel
    create_admin(php, root)
    script = r"""
    const conversations = `location.pathname === '/' && !location.search
        && document.querySelector('#portal-view[data-portal-view=conversas][data-portal-chat-started]:not([hidden])')
        && document.querySelector('.conversations-link[aria-current=page]')
        && document.querySelectorAll('[data-chat-thread]').length > 0
        && !document.querySelector('[data-chat-has-conversation], [data-chat-thread][aria-current], [data-chat-history]:not([hidden])')
        && document.querySelector('[data-chat-conversation-menu]:disabled')`;
    const overview = `location.search === '?section=visao-geral'
        && document.querySelector('#portal-view[data-portal-view=visao-geral]:not([hidden])')
        && document.querySelector('.section-link[href="?section=visao-geral"][aria-current=page]')`;
    await command('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/'});
    await waitFor("document.querySelector('#admin-username') && !document.getElementById('portal-view')",
        'A raiz deve mostrar o login antes de abrir o painel.');
    await evaluate(`(() => {
        const [username, password] = __CREDENTIALS__;
        const form = document.querySelector('.admin-login form');
        form.elements.username.value = username;
        form.elements.password.value = password;
        form.requestSubmit();
    })()`);
    await waitFor(conversations, 'O login deve abrir a lista de Conversas sem selecionar uma conversa.');
    await evaluate(`window.conversationsAtRoot = document.getElementById('portal-view');
        document.querySelector('.section-link[href="?section=visao-geral"]').click();`);
    await waitFor(overview, 'O link explícito deve abrir Visão geral.');
    await evaluate('history.back()');
    await waitFor(conversations + " && document.getElementById('portal-view') === window.conversationsAtRoot",
        'Voltar para a raiz deve restaurar Conversas na mesma página.');
    await evaluate('history.forward()');
    await waitFor(overview, 'Avançar deve reabrir Visão geral.');
    await evaluate('history.back()');
    await waitFor(conversations, 'A raiz deve continuar abrindo Conversas.');
    await evaluate("document.querySelector('[data-chat-thread]').click()");
    await waitFor("!location.search && document.querySelector('[data-chat-has-conversation] [data-chat-history]:not([hidden])')",
        'Selecionar uma conversa na raiz deve mostrar seu histórico.');
    await evaluate(`(() => {
        const input = document.querySelector('[data-chat-input]');
        input.value = 'Rascunho da conversa';
        input.dispatchEvent(new Event('input', {bubbles: true}));
        document.querySelector('.section-link[href="?section=visao-geral"]').click();
    })()`);
    await waitFor(overview, 'O link deve abrir Visão geral com uma conversa selecionada.');
    await evaluate('history.back()');
    await waitFor(conversations + " && document.getElementById('portal-view') === window.conversationsAtRoot",
        'Voltar à raiz deve limpar a seleção no painel reaproveitado.');
    await evaluate("document.querySelector('[data-chat-thread]').click()");
    await waitFor("document.querySelector('[data-chat-input]').value === 'Rascunho da conversa'",
        'Reabrir a conversa deve recuperar o rascunho.');
    await command('Page.reload');
    await waitFor(conversations, 'Recarregar a raiz deve abrir a lista sem selecionar a conversa anterior.');

    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 740, deviceScaleFactor: 1, mobile: false});
    const drawer = "document.getElementById('settings-drawer')";
    await waitFor(`innerWidth === 360 && (${conversations}) && document.querySelector('[data-chat]').dataset.chatPanel === 'threads'
        && document.querySelector('[data-settings-toggle]:enabled')`,
        'No celular, a raiz deve mostrar a lista de conversas.');
    await evaluate(`if (${drawer}.inert) document.querySelector('[data-settings-toggle]').click();`);
    await waitFor(`!${drawer}.inert`, 'O menu principal não abriu no celular.');
    await evaluate(`${drawer}.querySelector('a[href="?section=conversas"]').click()`);
    const explicitPanel = panel => `location.search === '?section=conversas' && ${drawer}.inert
        && document.querySelector('[data-chat]').dataset.chatPanel === ${JSON.stringify(panel)}`;
    await waitFor(explicitPanel('threads'), 'O link de Conversas deve abrir a lista móvel pela rota explícita.');
    await evaluate("document.querySelector('[data-chat-thread]').click()");
    await waitFor(explicitPanel('messages'), 'Escolher uma conversa deve abrir as mensagens.');
    await evaluate('history.back()');
    await waitFor(explicitPanel('threads'), 'Voltar no celular deve restaurar a lista sem sair da rota explícita.');
    await evaluate('history.forward()');
    await waitFor(explicitPanel('messages'), 'Avançar no celular deve reabrir as mensagens da conversa.');
"""
    with start(route_panel=True) as server:
        browser, _ = new_browser()
        wait_for_panel(browser, url, server)
        run_browser_check(root, url, [], script.replace("__CREDENTIALS__", json.dumps([ADMIN, PASSWORD])))


def test_standalone_login_error_can_be_dismissed_without_moving_the_form(panel):
    php, root, url, start = panel
    create_admin(php, root)
    browser, cookies = new_browser()
    with start() as server:
        wait_for_panel(browser, url, server)
        run_browser_check(root, url, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 620, deviceScaleFactor: 1, mobile: true});
    await command('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
    await command('Page.navigate', {url: base + '/?auth=entrar'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#admin-username')", 'O login não abriu.');
    await evaluate("document.querySelector('.admin-login form').requestSubmit()");
    await waitFor("document.querySelector('[role=alert]')?.textContent.includes('Preencha') && document.activeElement.id === 'admin-username'",
        'O campo obrigatório não recebeu foco e notificação.');
    const accessible = await evaluate(`(() => {
        const item = document.querySelector('#portal-notifications [data-portal-notification]');
        item.querySelector('button[data-portal-notification-close]').focus();
        const box = item.getBoundingClientRect();
        return box.left >= 0 && box.right <= innerWidth && getComputedStyle(item).animationName === 'none';
    })()`);
    if (!accessible) throw new Error('A notificação não respeitou a largura móvel ou a preferência de movimento.');
    await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r'});
    await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13});
    await waitFor("!document.querySelector('#portal-notifications [role=alert]') && document.activeElement.id === 'admin-username'",
        'O fechamento pelo teclado não devolveu o foco ao campo obrigatório.');
    await evaluate(`document.querySelector('#admin-username').value='teste';
        document.querySelector('#admin-password').value='incorreta';
        document.querySelector('.admin-login form').requestSubmit();`);
    await waitFor("document.querySelector('#portal-notifications [role=alert]')", 'A falha de login não abriu a notificação.');
    const stable = await evaluate(`(() => {
        const form = document.querySelector('.admin-login form');
        const y = form.getBoundingClientRect().y;
        document.querySelector('#portal-notifications [role=alert] p').click();
        return !document.querySelector('#portal-notifications [role=alert]') && form.getBoundingClientRect().y === y;
    })()`);
    if (!stable) throw new Error('Dispensar a notificação alterou o formulário de login.');
""")


def test_remembered_logins_survive_restart_independently_and_logout_revokes_only_one(panel):
    php, root, url, start = panel
    create_admin(php, root)
    phone, phone_cookies = new_browser()
    desktop, desktop_cookies = new_browser()
    guest, guest_cookies = new_browser()

    with start() as server:
        sign_in(phone, url, remember=True, server=server)
        sign_in(desktop, url, remember=True)
        sign_in(guest, url)
        assert not any(cookie.expires for cookie in guest_cookies)
        tokens = [next(cookie for cookie in cookies if cookie.expires) for cookies in (phone_cookies, desktop_cookies)]
        assert tokens[0].value != tokens[1].value
        assert all(cookie.has_nonstandard_attr("HttpOnly") and cookie.get_nonstandard_attr("SameSite") == "Lax"
                   for cookie in tokens)
        assert all(cookie.get_nonstandard_attr("SameSite") == "Strict"
                   for cookie in phone_cookies if not cookie.expires)
        persisted = (root / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8")
        assert PASSWORD not in persisted and all(cookie.value not in persisted for cookie in tokens)

    for cookies in (phone_cookies, desktop_cookies, guest_cookies):
        cookies.clear_session_cookies()

    with start() as server:
        status, _, page = wait_for_panel(phone, url, server)
        assert status == 200
        assert "Sair deste dispositivo" in page
        assert open_panel(desktop, url)[0] == 200
        assert open_panel(guest, url)[0] == 401

        assert open_panel(phone, url, "/?auth=sair", {"csrf": "invalid"})[0] == 403
        assert open_panel(phone, url)[0] == 200
        assert open_panel(phone, url, "/?auth=sair", {"csrf": csrf_from(page)})[0] == 401
        assert open_panel(desktop, url)[0] == 200

        replay, replay_cookies = new_browser()
        replay_cookies.set_cookie(copy(tokens[0]))
        assert open_panel(replay, url)[0] == 401


def test_remembered_login_can_reopen_from_outside_the_panel(panel):
    php, root, url, start = panel
    create_admin(php, root)
    script = r"""
    await command('Page.navigate', {url: base + '/?auth=entrar'});
    await waitFor("document.querySelector('#admin-username')", 'O login não abriu.');
    await evaluate(`(() => {
        const [username, password] = __CREDENTIALS__;
        const form = document.querySelector('.admin-login form');
        form.elements.username.value = username;
        form.elements.password.value = password;
        form.elements.remember.checked = true;
        form.requestSubmit();
    })()`);
    await waitFor(`document.querySelector('.admin-logout') && navigator.serviceWorker?.controller`,
        'O painel autenticado não foi aberto sob o service worker.');
    const {cookies: panelCookies} = await command('Network.getCookies', {urls: [base]});
    const session = panelCookies.find(cookie => cookie.name.startsWith('ONMYOJI_ADMIN_SESSION_'));
    if (!session?.session || session.sameSite !== 'Strict') throw Error('O cookie da sessão deve ser temporário e restrito ao site.');
    const remember = panelCookies.find(cookie => cookie.name.startsWith('ONMYOJI_ADMIN_REMEMBER_'));
    if (!remember?.httpOnly || remember.session || remember.sameSite !== 'Lax') {
        throw Error('A lembrança deve ser persistente, HttpOnly e utilizável na abertura do painel.');
    }
    const {name, value, expires} = remember;
    await command('Network.setCookie', {name, value, expires, httpOnly: true, sameSite: 'Strict', url: base});
    await command('Network.deleteCookies', {name: session.name, url: base});
    await evaluate("location.href = '/?section=visao-geral'");
    await waitFor("location.search === '?section=visao-geral' && document.querySelector('.admin-logout')",
        'O cookie emitido antes da atualização não recuperou a sessão.');
    const refreshed = (await command('Network.getCookies', {urls: [base]})).cookies.find(cookie => cookie.name === name);
    if (refreshed?.sameSite !== 'Lax' || refreshed.value !== value || Math.abs(refreshed.expires - expires) > 1) {
        throw Error('A atualização da lembrança deve manter seu valor e sua validade original.');
    }
    await command('Network.deleteCookies', {name: session.name, url: base});

    await command('Page.navigate', {url: base.replace('127.0.0.1', 'localhost') + '/?auth=entrar'});
    await waitFor("location.hostname === 'localhost' && document.querySelector('#admin-username')",
        'A origem externa não abriu.');
    await evaluate(`(() => {
        const link = document.createElement('a');
        link.href = '${base}/';
        document.body.append(link);
        link.click();
    })()`);
    await waitFor(`location.origin === '${base}' && document.querySelector('.admin-logout')`,
        'A abertura por uma navegação externa perdeu a autenticação lembrada.');
"""
    with start(route_panel=True) as server:
        browser, _ = new_browser()
        wait_for_panel(browser, url, server)
        run_browser_check(root, url, [], script.replace("__CREDENTIALS__", json.dumps([ADMIN, PASSWORD])))


def test_backend_rejects_forwarded_and_direct_network_requests(panel):
    php, root, url, start = panel
    create_admin(php, root)
    browser, _ = new_browser()
    with start(ONMYOJI_WEBUI_PROXY_TOKEN="integration-test-proxy-token") as server:
        assert wait_for_panel(browser, url, server)[0] == 403
        assert open_panel(browser, url, headers={"X-Onmyoji-Proxy-Token": "invalid"})[0] == 403
        assert open_panel(browser, url, headers={"X-Onmyoji-Proxy-Token": "integration-test-proxy-token", "Forwarded": "proto=https"})[0] == 403

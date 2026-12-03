"""Exercita a autorização por dispositivo no painel Codex CLI."""

from pathlib import Path
import shutil

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, sign_in
from tests.web_chromium import run_browser_check


LOGIN_CHECK = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const authDialog = '#codex-account-login';
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        const verification = 'https://auth.openai.com/codex/device';
        let phase = 'idle';
        let job;
        let account;
        window.loginPosts = [];
        window.loginReads = 0;
        window.loginFault = 'route';
        Object.defineProperty(navigator, 'clipboard', {value:{
            writeText: async value => { window.copiedCode = value; },
        }});
        window.finishLogin = () => {
            account = 'outra@example.test';
            phase = 'connected';
        };
        window.finishLogout = () => {
            account = null;
            phase = 'signed_out';
        };
        window.fetch = async (resource, options) => {
            const {pathname, search} = new URL(resource, location.href);
            if (pathname === '/api/codex/usage') {
                return Response.json({
                    status:account ? 'available' : 'signed_out',
                    account_status:account ? 'connected' : 'signed_out',
                    account_email:search && account || null,
                    buckets:account ? [{name:'Codex', plan:'Pro', windows:[
                        {kind:'primary', used_percent:17, duration_minutes:300, resets_at:1800000000},
                    ]}] : [],
                    available_reset_credits:0,
                });
            }
            if (pathname !== '/api/codex/login') return portalFetch(resource, options);
            if (search) throw Error('Consulta de autorização não deve conter dados na URL.');
            if (options?.method === 'POST') {
                if (!options.headers['X-CSRF-Token']) throw Error('Ação do Codex sem CSRF.');
                const payload = JSON.parse(options.body);
                loginPosts.push(payload);
                if (payload.action === 'cancel' && payload.job === job) {
                    phase = 'cancelled';
                    return Response.json({status:'cancelling', job}, {status:202});
                }
                if (payload.action === 'logout' && payload.confirm === true && account) {
                    job = 'logout-job';
                    phase = 'signing_out';
                    return Response.json({status:phase, job}, {status:202});
                }
                if (payload.action === 'replace' && window.failReplace) {
                    window.failReplace = false;
                    return Response.json({error:{message:'A troca não pôde ser confirmada.'}}, {status:503});
                }
                if (payload.action === 'start' && !account || payload.action === 'replace' && account) {
                    job = payload.action === 'start' ? 'login-first' : 'login-replace';
                    phase = 'awaiting_authorization';
                    return Response.json({status:'starting', job}, {status:202});
                }
                throw Error('Ação de login inesperada.');
            }
            loginReads++;
            if (window.loginFault === 'route') {
                return new Response('<!doctype html><title>Not found</title>', {status:404, headers:{'Content-Type':'text/html'}});
            }
            if (window.loginFault === 'gateway') {
                return Response.json({error:{code:'not_found'}}, {status:404});
            }
            if (window.loginFault === 'unavailable') {
                return Response.json({error:{code:'service_unavailable'}}, {status:503});
            }
            if (window.loginFault === 'invalid') return Response.json({status:'unexpected'});
            if (window.failPoll) {
                window.failPoll = false;
                return Response.json({error:{message:'A consulta do login está temporariamente indisponível.'}}, {status:503});
            }
            if (phase === 'awaiting_authorization') {
                return Response.json({status:phase, job, url:verification, code:account ? 'REPL-5678' : 'CODE-1234', expires_at:1900000000});
            }
            return Response.json({status:phase, job});
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor(`document.readyState === 'complete' && document.querySelector('[data-codex-account-action]:not([hidden]):enabled')?.textContent === 'Fazer login'
        && document.querySelector('[data-codex-account-email]').textContent === 'Não conectada'`, 'A conta desconectada não ofereceu login.');
    await click('[data-codex-account-action]');
    await waitFor("document.querySelector('[data-codex-login-error]').textContent.includes('painel em execução')"
        + " && document.querySelector('[data-codex-login-retry]:not([hidden])')?.textContent === 'Consultar andamento'"
        + " && loginPosts.length === 0", 'A rota ausente no painel em execução não foi identificada.');
    await click('[data-codex-login-retry]');
    await waitFor("loginReads === 2 && loginPosts.length === 0 && document.querySelector('[data-codex-login-retry]:not([hidden])')",
        'Consultar com a rota ausente iniciou uma autorização.');
    await evaluate("window.loginFault = 'gateway'");
    await click('[data-codex-login-retry]');
    await waitFor("loginReads === 3 && loginPosts.length === 0 && document.querySelector('[data-codex-login-error]').textContent.includes('Gateway em execução')",
        'Uma operação ausente no Gateway precisa ser identificada.');
    await evaluate("window.loginFault = 'unavailable'");
    await click('[data-codex-login-retry]');
    await waitFor("loginReads === 4 && loginPosts.length === 0 && document.querySelector('[data-codex-login-error]').textContent.includes('está indisponível')",
        'Uma resposta 503 precisa orientar a consultar o andamento.');
    await evaluate("window.loginFault = 'invalid'");
    await click('[data-codex-login-retry]');
    await waitFor("loginReads === 5 && loginPosts.length === 0 && document.querySelector('[data-codex-login-error]').textContent.includes('resposta inválida')",
        'Um estado desconhecido precisa ser identificado como resposta inválida.');
    await evaluate('window.loginFault = null');
    await click('[data-codex-login-retry]');
    await waitFor("loginReads === 6 && loginPosts.length === 0 && document.querySelector('[data-codex-login-retry]')?.textContent === 'Gerar novo código'",
        'Recuperar a rota precisa mostrar uma ação explícita para iniciar o login.');
    await click('[data-codex-login-retry]');
    await waitFor("document.querySelector('[data-codex-login-code]').value === 'CODE-1234'"
        + " && !document.querySelector('[data-codex-login-device]').hidden", 'O código do dispositivo não apareceu.');
    if (!await evaluate(`(() => {
        const dialog = document.querySelector('${authDialog}');
        const link = dialog.querySelector('[data-codex-login-link]');
        const bounds = dialog.getBoundingClientRect();
        return dialog.open && link.href === 'https://auth.openai.com/codex/device' && link.target === '_blank'
            && link.relList.contains('noopener') && bounds.left >= 0 && bounds.right <= innerWidth;
    })()`)) throw Error('O diálogo ou o link de autorização não funciona em tela estreita.');
    await click('[data-codex-login-copy]');
    const copyNotice = `${authDialog}[open] [data-portal-notifications]:popover-open [data-portal-notification=success]`;
    await waitFor(`window.copiedCode === 'CODE-1234'
        && document.querySelector('${copyNotice} [role=status] p')?.textContent === 'Código copiado.'
        && document.querySelector('[data-codex-login-copy-status]').textContent === ''`,
    'A cópia do código precisa ser confirmada pela notificação do painel.');
    await waitFor(`!document.querySelector('${copyNotice}') && document.querySelector('${authDialog}').open
        && document.querySelector('[data-codex-login-code]').value === 'CODE-1234'`,
    'A notificação de cópia precisa desaparecer automaticamente durante a autorização.');

    await evaluate('window.failPoll = true');
    await waitFor("document.querySelector('[data-codex-login-retry]:not([hidden])')?.textContent === 'Consultar andamento'"
        + " && document.querySelector('[data-codex-login-code]').value === 'CODE-1234'", 'A falha de consulta perdeu o código ou a retomada.');
    await click('[data-codex-login-retry]');
    await waitFor("document.querySelector('[data-codex-login-error]').hidden && loginPosts.length === 1",
        'Consultar andamento começou outro login.');
    await click('[data-codex-login-dismiss]');
    await waitFor("!document.querySelector('#codex-account-login').open", 'Fechar manteve o diálogo aberto.');
    await click('.section-link[href="?section=visao-geral"]');
    await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'Não foi possível voltar à Visão geral.');
    await click('.section-link[href="?section=codex"]');
    await waitFor("document.querySelector('[data-codex-account-action]:not([hidden]):enabled')", 'A página Codex não reabriu.');
    await click('[data-codex-account-action]');
    await waitFor("document.querySelector('[data-codex-login-code]').value === 'CODE-1234' && loginPosts.length === 1",
        'Reabrir não retomou o código existente.');
    await click('[data-codex-login-dismiss]');
    await evaluate('window.finishLogin()');
    await waitFor(`!document.querySelector('${authDialog}').open
        && document.querySelector('[data-codex-account-email]').textContent === 'outra@example.test'
        && document.querySelector('[data-codex-account-action]').textContent === 'Alterar'
        && document.querySelector('[data-codex-usage-stat]')?.textContent.includes('17%')`,
    'A conclusão com o diálogo fechado não atualizou a conta e a franquia.');

    await evaluate('window.failReplace = true');
    await click('[data-codex-account-action]');
    await waitFor("loginPosts.length === 2 && document.querySelector('[data-codex-login-retry]:not([hidden])')?.textContent === 'Consultar andamento'",
        'A troca com resposta incerta deveria oferecer consulta.');
    await click('[data-codex-login-retry]');
    await waitFor("document.querySelector('#codex-account-login').open && loginPosts.length === 2"
        + " && document.querySelector('[data-codex-login-error]').textContent.includes('Nenhuma nova autorização')",
    'A tentativa de consulta confundiu o login anterior com uma nova troca ou repetiu o POST.');
    await click('[data-codex-login-retry]');
    await waitFor("document.querySelector('[data-codex-login-code]').value === 'REPL-5678'"
        + " && document.querySelector('[data-codex-login-cancel]:enabled') && loginPosts[2].action === 'replace'",
    'Alterar conta não iniciou o fluxo de troca.');
    await click('[data-codex-login-cancel]');
    await waitFor(`!document.querySelector('${authDialog}').open && loginPosts[3]?.action === 'cancel'
        && loginPosts[3].job === 'login-replace'
        && document.querySelector('[data-codex-account-email]').textContent === 'outra@example.test'`,
    'O cancelamento explícito não preservou a conta conectada.');
    await click('[data-codex-account-disconnect]');
    await waitFor("document.querySelector('#codex-account-logout').open && loginPosts.length === 4"
        + " && document.querySelector('#codex-account-logout').textContent.includes('Telegram')",
    'A desconexão precisa informar o escopo e aguardar confirmação.');
    await click('[data-codex-logout-cancel]');
    await waitFor("!document.querySelector('#codex-account-logout').open && loginPosts.length === 4", 'Cancelar desconectou a conta.');
    await click('[data-codex-account-disconnect]');
    await click('[data-codex-logout-confirm]');
    await waitFor("loginPosts[4]?.action === 'logout' && loginPosts[4]?.confirm === true"
        + " && document.querySelector('[data-codex-logout-confirm]').disabled",
    'A confirmação da desconexão não iniciou a operação.');
    await evaluate('window.finishLogout()');
    await waitFor(`!document.querySelector('#codex-account-logout').open && loginPosts.length === 5
        && document.querySelector('[data-codex-account-email]').textContent === 'Não conectada'
        && document.querySelector('[data-codex-account-action]').textContent === 'Fazer login'
        && document.querySelector('[data-codex-account-disconnect]').hidden
        && document.querySelector('[data-codex-usage-limits]').hidden`,
    'A conclusão da desconexão não atualizou a conta e a franquia.');
"""


def test_codex_device_login_and_replacement_on_mobile(tmp_path: Path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    browser, cookies = new_browser()
    with panel(php, tmp_path, monkeypatch) as (url, process):
        sign_in(browser, url, server=process)
        run_browser_check(tmp_path, url, cookies, LOGIN_CHECK)

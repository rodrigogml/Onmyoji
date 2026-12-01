"""Valida atualizações locais pela Web UI em um navegador Chromium isolado."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

import pytest

from tests.web_chromium import run_browser_check
from tests.web_admin_http import create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
PYTHON_BRIDGE = """
import json
from pathlib import Path
import sys
import time

root = Path(sys.argv[2])
action = sys.argv[3]
data = json.load(sys.stdin)
directory = root / 'tmp'
active_file = directory / 'active-version'
import_attempted = directory / 'import-attempted'
import_enqueued = directory / 'import-enqueued'
catalog_imported = directory / 'catalog-imported'
account_saved = directory / 'account-saved'
active = active_file.read_text(encoding='utf-8') if active_file.exists() else '2026.10.0'
hostname = 'apps.exemplo.test'
reference = {'credential_profile': 'local', 'credential_entry_path': 'Shikigami/Serviço/CloudflareTunnel:APIToken'}
account_entry_path = 'Shikigami/Serviço/Cloudflare:Conta:{alias}:TunnelApiToken'
new_account = {'alias': 'equipe-nova', 'account_id': '3' * 32, 'credential_profile': 'equipe',
               'credential_entry_path': 'Equipe/Operações/Cloudflare:TokenDeTúneis'}
fixture_api_token = 'browser-fixture-cloudflare-0123456789abcdef'
paths = {version: str(directory / version / 'cloudflared.exe') for version in ('2026.9.1', '2026.10.0', '2026.11.0')}
if action == 'status':
    management = {'revision': 3, 'gateway': {'hostname': hostname, 'reserved': True}}
    if catalog_imported.exists():
        management.update(
            revision=4,
            accounts=[{'alias': 'gateway-account', 'account_id': '1' * 32, 'gateway_only': True, **reference}],
            zones=[{'alias': 'gateway-zone', 'account': 'gateway-account', 'zone_id': '2' * 32,
                    'domain': 'exemplo.test', 'gateway_only': True, **reference}],
            hostnames=[{'hostname': hostname, 'zone': 'gateway-zone', 'reserved': True}],
        )
    if account_saved.exists():
        management['revision'] = 5
        management.setdefault('accounts', []).append(new_account)
    result = {'settings': {'managed_version': active}, 'revision': 'a' * 64, 'vault_profiles': ['local', 'equipe'],
              'account_entry_path_template': account_entry_path,
              'install_directory': str(directory), 'active_binary': paths[active], 'active_binary_version': active,
              'active_binary_available': True, 'active_binary_source': 'managed', 'management': management,
              'tunnel': {'cloudflared_available': True, 'running': True, 'connected': True}, 'daemon_running': True}
elif action == 'diagnose_executable':
    time.sleep(0.65)
    result = {'checks': [{'label': f'Plataforma {index}', 'state': 'ok', 'detail': 'cloudflared fixture'}
                         for index in range(1, 31)]}
elif action == 'inspect_binary':
    if data.get('path'):
        print(json.dumps({'ok': False, 'error': {'code': 'invalid_executable', 'message': 'O executável de teste não é válido.'}}))
        sys.exit(2)
    time.sleep(0.65)
    result = {'path': '', 'latest_error': 'A release oficial não pôde ser consultada no teste.',
              'candidates': [{'executable': paths[version], 'version': version, 'source': 'managed',
                              'selectable': True, 'previous': version == '2026.9.1', 'active': version == active}
                             for version in ('2026.10.0', '2026.9.1')]}
elif action == 'use_binary':
    assert data['confirm'] is True and data['path'] == paths['2026.9.1']
    result = {'operation_id': 'b' * 32, 'state': 'queued', 'progress': 'Selecionando a versão anterior'}
elif action == 'install_binary':
    assert data['confirm'] is True
    time.sleep(1)
    result = {'operation_id': 'c' * 32, 'state': 'queued', 'progress': 'Instalação em andamento'}
elif action in {'test_account_credentials', 'save_account'}:
    assert data['alias'] == new_account['alias'] and data['account_id'] == new_account['account_id']
    if data['credential_mode'] == 'existing':
        assert data['credential_path_mode'] == 'standard' and data['credential_profile'] == 'local'
        assert 'api_token' not in data
    else:
        assert data['credential_mode'] == 'provided' and data['credential_path_mode'] == 'custom'
        assert data['credential_profile'] == new_account['credential_profile']
        assert data['credential_entry_path'] == new_account['credential_entry_path']
        if data['api_token'] != fixture_api_token:
            print(json.dumps({'ok': False, 'error': {'code': 'cloudflare_api_error',
                  'message': 'O API Token de teste não tem acesso à conta.'}}))
            raise SystemExit
    if action == 'test_account_credentials':
        assert 'confirm' not in data and 'revision' not in data
        result = {'alias': data['alias'], 'account_id': data['account_id'], 'authenticated': True, 'token_status': 'active'}
    else:
        assert data['confirm'] is True and data['revision'] == 4 and data['api_token'] == fixture_api_token
        account_saved.touch()
        result = {'alias': data['alias'], 'saved': True}
elif action == 'import_gateway':
    assert data == {'confirm': True}
    time.sleep(0.65)
    if not import_attempted.exists():
        import_attempted.touch()
        print(json.dumps({'ok': False, 'error': {'code': 'service_not_registered',
              'message': 'O Daemon em execução não tem o serviço de gestão Cloudflare (cloudflare-management) registrado. '
                         'Reinicie o serviço do Daemon para carregar a versão instalada e tente importar novamente.'}}))
        raise SystemExit
    identifier = ('e' if import_enqueued.exists() else 'd') * 32
    import_enqueued.touch()
    result = {'operation_id': identifier, 'state': 'queued', 'progress': 'Consultando a zona da publicação de teste'}
elif action == 'management_operation_status':
    identifier = data['operation_id']
    assert identifier in {'d' * 32, 'e' * 32}
    if identifier == 'd' * 32:
        result = {'operation_id': identifier, 'state': 'failed', 'error': 'A zona da publicação de teste não pôde ser consultada.'}
    else:
        catalog_imported.touch()
        result = {'operation_id': identifier, 'state': 'succeeded',
                  'result': {'hostname': hostname, 'account': 'gateway-account', 'zone': 'gateway-zone', 'imported': True}}
elif action == 'operation_status':
    identifier = data['operation_id']
    assert identifier in {'b' * 32, 'c' * 32}
    failed_poll = directory / 'install-poll-failed'
    if identifier == 'c' * 32 and not failed_poll.exists():
        failed_poll.touch()
        print(json.dumps({'ok': False, 'error': {'code': 'daemon_unavailable', 'message': 'Não foi possível consultar a instalação de teste.'}}))
        raise SystemExit
    install_polled = directory / 'install-polled'
    if identifier == 'c' * 32 and not install_polled.exists():
        install_polled.touch()
        result = {'operation_id': identifier, 'state': 'running', 'progress': 'Validando a instalação de teste'}
    else:
        active = '2026.9.1' if identifier == 'b' * 32 else '2026.11.0'
        active_file.write_text(active, encoding='utf-8')
        result = {'operation_id': identifier, 'state': 'succeeded', 'result': {'version': active}}
else:
    raise AssertionError(action)
print(json.dumps({'ok': True, 'data': result}))
"""
PORTAL_CHECK = r"""
    const hasNotification = (type, text, container = '#portal-notifications') => {
        const selector = container + ' [data-portal-notification=' + type + ']';
        const role = type === 'error' ? '[role=alert]' : '[role=status]';
        return '[...document.querySelectorAll(' + JSON.stringify(selector) + ')].some(notice => notice.getClientRects().length'
            + ' && notice.querySelector(' + JSON.stringify(role) + ')?.textContent.includes(' + JSON.stringify(text) + '))';
    };
    const binaryRequests = new Map([['cloudflare:use_binary', 0], ['cloudflare:install_binary', 0]]);
    await command('Network.enable', {maxPostDataSize: 4096});
    socket.addEventListener('message', event => {
        const message = JSON.parse(event.data);
        const request = message.params?.request;
        if (message.method !== 'Network.requestWillBeSent' || request?.method !== 'POST') return;
        const action = new URLSearchParams(request.postData).get('action');
        if (binaryRequests.has(action)) binaryRequests.set(action, binaryRequests.get(action) + 1);
    });
    const binaryImpact = 'reinicia o conector da publicação integrada';
    const confirmBinaryChange = async (form, dialog, action) => {
        const trigger = JSON.stringify(form + ' button[data-cloudflare-binary-confirmation-open]');
        const impact = JSON.stringify(dialog + '[open] [data-cloudflare-binary-impacts]');
        const opened = JSON.stringify(dialog + '[open]');
        const cancel = JSON.stringify(dialog + ' button[data-portal-close-dialog]');
        const submit = JSON.stringify(dialog + ' button[data-cloudflare-binary-confirmation-submit]');

        await evaluate('document.querySelector(' + trigger + ').click()');
        await waitFor('document.querySelector(' + impact + ')?.innerText.includes(' + JSON.stringify(binaryImpact) + ')',
            'A confirmação não informou o impacto sobre o conector em execução.');
        if (binaryRequests.get(action) !== 0) throw new Error('Abrir a confirmação iniciou a alteração do executável.');
        await evaluate('document.querySelector(' + cancel + ').click()');
        await waitFor('!document.querySelector(' + opened + ')', 'Cancelar não fechou a confirmação.');
        if (binaryRequests.get(action) !== 0) throw new Error('Cancelar enviou uma alteração do executável.');

        await evaluate('document.querySelector(' + trigger + ').click()');
        await waitFor('document.querySelector(' + opened + ')', 'A confirmação não voltou a abrir.');
        await evaluate('document.querySelector(' + submit + ').click()');
    };
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=executavel'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#cloudflare-run-executable-diagnostic')", 'A aba Executável não foi aberta.');
    if (await evaluate("document.querySelector('#portal-notifications [data-portal-notification]') !== null"
        + " || document.querySelector('#cloudflare-executavel').innerText.includes(" + JSON.stringify(binaryImpact) + ")")) {
        throw new Error('Abrir Cloudflare com um conector em execução apresentou um aviso de alteração do executável.');
    }
    await evaluate("window.testPageInstance = 'portal'; window.originalDialog = document.querySelector('#cloudflare-executable-dialog'); document.querySelector('#cloudflare-run-executable-diagnostic').click()");
    await waitFor(hasNotification('info', 'Executando diagnóstico', '#cloudflare-executable-dialog[open] [data-portal-notifications]'), 'O diagnóstico não mostrou progresso no diálogo aberto.');
    await waitFor("document.querySelector('#cloudflare-executable-dialog[open]')?.textContent.includes('cloudflared fixture')", 'O resultado de diagnóstico não apareceu no diálogo.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isConnected")) throw new Error('O diagnóstico recarregou a página ou recriou o diálogo.');
    const scroll = await evaluate(`(() => {
        const body = window.originalDialog.querySelector('.portal-dialog-body');
        const {x,y,width,height} = body.getBoundingClientRect();
        const labels = [...body.querySelectorAll('dt')].map(item => item.getBoundingClientRect().left);
        const values = [...body.querySelectorAll('dd')].map(item => item.getBoundingClientRect().left);
        return {x:x+width/2, y:y+Math.min(height/2,40), overflow:body.scrollHeight > body.clientHeight,
                background:document.scrollingElement.scrollTop, aligned:labels.length === 30
                    && Math.max(...labels)-Math.min(...labels) < 1 && Math.max(...values)-Math.min(...values) < 1};
    })()`);
    if (!scroll.overflow || !scroll.aligned) throw new Error('O conteúdo longo precisa rolar com os diagnósticos alinhados.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:scroll.x, y:scroll.y, deltaX:0, deltaY:480});
    await waitFor("window.originalDialog.querySelector('.portal-dialog-body').scrollTop > 0", 'O conteúdo do diálogo não rolou.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:5, y:50, deltaX:0, deltaY:480});
    await new Promise(resolve => setTimeout(resolve, 250));
    if (await evaluate("document.scrollingElement.scrollTop") !== scroll.background) throw new Error('O scroll escapou do diálogo e moveu a página.');

    await evaluate("window.originalDialog.close()");
    const installPosition = "(() => {const {top, height} = document.querySelector('#cloudflare-executable-install').getBoundingClientRect(); return [top, height];})()";
    const installBefore = await evaluate(installPosition);
    await evaluate("document.querySelector('#cloudflare-discover-binary').requestSubmit()");
    await waitFor(hasNotification('info', 'Localizando executáveis'), 'A busca não exibiu a notificação flutuante de progresso.');
    const installDuring = await evaluate(installPosition);
    if (installBefore.some((value, index) => Math.abs(value - installDuring[index]) > 1)) {
        throw new Error('A notificação de progresso deslocou ou redimensionou o bloco adjacente.');
    }
    await waitFor("[...document.querySelectorAll('#cloudflare-select-binary option')].some(option => option.label.includes('Versão anterior'))", 'A lista de executáveis não incluiu a versão anterior.');
    await waitFor(hasNotification('warning', 'A release oficial não pôde ser consultada no teste'), 'O aviso da release indisponível não apareceu nas notificações.');
    const closeWarning = await evaluate(`(() => {
        window.warningNotice = [...document.querySelectorAll('#portal-notifications [data-portal-notification=warning]')]
            .find(notice => notice.textContent.includes('A release oficial não pôde ser consultada no teste'));
        const button = warningNotice.querySelector('button[data-portal-notification-close]');
        if (!button?.getAttribute('aria-label')) throw new Error('O botão de fechar precisa de um nome acessível.');
        const {left, top, width, height} = button.getBoundingClientRect();
        return {x:left + width / 2, y:top + height / 2};
    })()`);
    await command('Input.dispatchMouseEvent', {type:'mousePressed', ...closeWarning, button:'left', clickCount:1});
    await command('Input.dispatchMouseEvent', {type:'mouseReleased', ...closeWarning, button:'left', clickCount:1});
    await waitFor("!window.warningNotice.isConnected", 'O botão de fechar não dispensou o aviso.');
    await evaluate("document.querySelector('#cloudflare-discover-binary').requestSubmit()");
    await waitFor(hasNotification('warning', 'A release oficial não pôde ser consultada no teste'), 'Uma nova verificação não voltou a informar o aviso descartado.');

    await evaluate(`(() => {
        document.querySelector('#cloudflare-manual-binary').open = true;
        const form = document.querySelector('#cloudflare-inspect-manual-binary');
        form.elements.path.value = 'executavel-invalido-de-teste';
        form.requestSubmit();
    })()`);
    await waitFor(hasNotification('error', 'O executável de teste não é válido'), 'A falha de verificação não apareceu como notificação de erro.');
    await evaluate("document.querySelector('#cloudflare-manual-binary').open = false");
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isSameNode(document.querySelector('#cloudflare-executable-dialog'))")) {
        throw new Error('A verificação de executáveis substituiu o diálogo independente ou recarregou a página.');
    }
    await evaluate(`(() => {
        const form = document.querySelector('#cloudflare-select-binary');
        form.elements.path.value = [...form.elements.path.options].find(item => item.label.includes('Versão anterior')).value;
        form.elements.path.dispatchEvent(new Event('change', {bubbles: true}));
    })()`);
    await confirmBinaryChange('#cloudflare-select-binary', '#cloudflare-use-binary-confirmation', 'cloudflare:use_binary');
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.9.1')", 'A versão anterior não foi selecionada.');
    if (binaryRequests.get('cloudflare:use_binary') !== 1) throw new Error('Confirmar a seleção precisa enviar uma única alteração.');
    await confirmBinaryChange('#cloudflare-install-binary', '#cloudflare-install-binary-confirmation', 'cloudflare:install_binary');
    await waitFor(hasNotification('info', 'Instalando cloudflared'), 'A instalação não informou progresso nas notificações.');
    await waitFor(hasNotification('error', 'Não foi possível consultar a instalação de teste.'), 'A falha de consulta não apareceu na notificação.');
    await evaluate("document.querySelector('#portal-notifications [data-portal-notification=error] .portal-notification-retry:not([hidden])').click()");
    await waitFor(hasNotification('info', 'Validando a instalação de teste'), 'A notificação não recebeu o progresso confirmado pelo daemon.');
    if (!await evaluate("[...document.querySelectorAll('#cloudflare-executavel progress, #cloudflare-executavel [data-portal-poll]')].every(element => element.getClientRects().length === 0)")) {
        throw new Error('A instalação duplicou o progresso num painel visível.');
    }
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.11.0')", 'A instalação não atualizou a versão em uso.');
    await waitFor(hasNotification('success', '2026.11.0'), 'A conclusão da instalação não apareceu como notificação de sucesso.');
    if (binaryRequests.get('cloudflare:install_binary') !== 1) throw new Error('Confirmar a instalação precisa enviar uma única alteração.');
    if (!await evaluate("window.testPageInstance === 'portal' && !document.querySelector('#cloudflare-executavel').textContent.includes('Operações recentes')")) {
        throw new Error('A instalação recarregou o portal ou apresentou operações fora do bloco.');
    }

    await evaluate("window.originalDrawer = document.querySelector('#settings-drawer'); document.querySelector('#settings-drawer a[href=\"?section=skills\"]').click()");
    await waitFor("location.search === '?section=skills' && document.querySelector('input[value=\"skill:fixture\"]')", 'A navegação não abriu a página de Skills.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('A navegação recriou o portal.');
    await evaluate("const skill = document.querySelector('input[value=\"skill:fixture\"]').form; window.oldSkillRevision = skill.elements.revision.value; skill.elements.enabled.click(); skill.requestSubmit()");
    await waitFor("document.body.textContent.includes('Estado de publicação da skill salvo')", 'O salvamento de Skills não retornou confirmação.');
    if (!await evaluate("window.testPageInstance === 'portal' && document.querySelector('input[value=\"skill:fixture\"]').form.elements.enabled.checked")) {
        throw new Error('O salvamento recarregou a página ou não refletiu a configuração da Skill.');
    }
    await evaluate("const staleSkill = document.querySelector('input[value=\"skill:fixture\"]').form; staleSkill.elements.revision.value = window.oldSkillRevision; staleSkill.elements.enabled.click(); staleSkill.requestSubmit()");
    await waitFor("document.querySelector('[data-portal-messages] [role=alert]') && document.querySelector('input[value=\"skill:fixture\"]').form.elements.revision.value !== window.oldSkillRevision", 'Uma revisão antiga de Skills não recebeu a configuração atual.');
    const invalidCsrf = await evaluate("(async () => { const r = await fetch('?section=skills', {method:'POST', headers:{Accept:'application/json'}, body:new URLSearchParams({action:'skill:fixture', revision:window.oldSkillRevision, csrf:'invalid'})}); return {status:r.status, markup:(await r.json()).markup}; })()");
    if (invalidCsrf.status !== 403 || invalidCsrf.markup) throw new Error('A operação JSON aceitou um token CSRF inválido.');

    await evaluate("document.querySelector('#settings-drawer a[href=\"?section=git\"]').click()");
    await waitFor("location.search === '?section=git' && document.getElementById('form-update:refresh-controls')", 'A navegação não abriu o Git.');
    await waitFor("!document.querySelector('#portal-settings-panel').textContent.includes('Aguardando consulta')", 'A entrada no Git não carregou o estado da atualização.');
    await evaluate("document.getElementById('form-update:refresh-controls').requestSubmit()");
    await waitFor("document.querySelector('[data-portal-messages] [role=alert]')", 'A falha de consulta ao upstream não foi apresentada.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('A consulta Git recarregou o portal.');

    await evaluate("history.back()");
    await waitFor("location.search === '?section=skills' && document.querySelector('input[value=\"skill:fixture\"]')", 'O histórico não restaurou a aba de Skills.');
    await evaluate("history.back()");
    await waitFor("location.search === '?section=cloudflare&tab=executavel' && document.querySelector('#cloudflare-executable-dialog')", 'O histórico não restaurou o Executável.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('Voltar no histórico recarregou o portal.');

    await evaluate("document.querySelector('#cloudflare-tab-contas').click()");
    const importButton = "document.querySelector('input[value=\"cloudflare:import_gateway\"]')?.form?.querySelector('button[type=submit]:not([disabled])')";
    await waitFor(importButton + "?.checkVisibility()", 'A publicação atual não pôde ser importada na aba Contas.');
    if (!await evaluate(`(() => {
        const link = document.querySelector('#cloudflare-contas a[href^="https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/"]');
        return link?.target === '_blank' && link.relList.contains('noopener') && link.relList.contains('noreferrer')
            && !!link.querySelector('[data-external-link-icon]');
    })()`)) throw new Error('O link externo da Cloudflare perdeu a abertura isolada ou o ícone.');
    if (await evaluate("document.querySelector('#cloudflare-contas').textContent.includes('Consulte a zona de')")) {
        throw new Error('A instrução redundante da importação permaneceu no painel Contas.');
    }
    const hasInlineImport = `[...document.querySelectorAll('#cloudflare-contas [role=alert], #cloudflare-contas [role=status], #cloudflare-contas .notice, [data-portal-messages]')]
        .some(item => item.getClientRects().length > 0 && /importando|publicação de teste|importada para o catálogo|cloudflare-management\\) registrado/i.test(item.textContent))`;
    await evaluate(importButton + ".click()");
    await waitFor(hasNotification('info', 'Importando a publicação de apps.exemplo.test'), 'A importação não anunciou o início nas notificações.');
    if (await evaluate(hasInlineImport)) throw new Error('O progresso da importação também apareceu inline.');
    await waitFor(hasNotification('error', 'Reinicie o serviço do Daemon para carregar a versão instalada e tente importar novamente.'),
        'A indisponibilidade do serviço de gestão no daemon ativo não forneceu instruções de recuperação na notificação.');
    if (await evaluate(hasInlineImport)) throw new Error('O erro de serviço não registrado também apareceu inline.');
    await waitFor(importButton + "?.checkVisibility()", 'A importação não voltou a ficar disponível depois do erro.');
    await evaluate(importButton + ".click()");
    await waitFor(hasNotification('info', 'Consultando a zona da publicação de teste'), 'A importação não mostrou o andamento do daemon.');
    await waitFor(hasNotification('error', 'A zona da publicação de teste não pôde ser consultada.'), 'A falha da importação não foi informada nas notificações.');
    if (await evaluate(hasInlineImport)) throw new Error('O erro da importação também apareceu inline.');
    await evaluate(importButton + ".click()");
    await waitFor(hasNotification('success', 'Publicação atual importada para o catálogo Cloudflare.'), 'A importação não confirmou o sucesso nas notificações.');
    if (!await evaluate("window.testPageInstance === 'portal' && document.querySelector('#cloudflare-account-record-gateway-account') && document.querySelector('#cloudflare-zone-record-gateway-zone') && !document.querySelector('input[value=\"cloudflare:import_gateway\"]')")) {
        throw new Error('A importação não atualizou os registros de Contas ou recarregou a página.');
    }
    if (await evaluate(hasInlineImport)) throw new Error('O sucesso da importação também apareceu inline.');

    const registrationDialog = '#cloudflare-include-account-dialog';
    const dialogNotices = registrationDialog + '[open] [data-portal-notifications]';
    const registrationForm = '#cloudflare-account-registration';
    const testAccess = registrationDialog + ' button[value="cloudflare:test_account_credentials"]';
    const saveAccount = registrationDialog + ' button[value="cloudflare:save_account"]';
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    if (!await evaluate(`document.querySelector('#cloudflare-tab-contas').textContent.trim() === 'Contas e Zonas'
        && !document.querySelector('${registrationForm}').checkVisibility()
        && document.querySelector('${registrationForm}').closest('${registrationDialog}')`)) {
        throw new Error('Contas e Zonas deve iniciar sem formulário de inclusão visível no painel.');
    }
    await click('#cloudflare-include-account');
    await waitFor(`document.querySelector('${registrationDialog}[open]')`, 'Incluir conta não abriu um diálogo.');
    await evaluate(`(() => {
        window.registrationForm = document.querySelector('${registrationForm}');
        window.fillAccountField = (name, value) => {
            const field = registrationForm.elements.namedItem(name);
            field.value = value;
            field.dispatchEvent(new Event('input', {bubbles: true}));
            field.dispatchEvent(new Event('change', {bubbles: true}));
        };
        fillAccountField('alias', 'equipe-nova');
        fillAccountField('account_id', '3'.repeat(32));
        fillAccountField('credential_profile', 'local');
    })()`);
    if (!await evaluate(`registrationForm.elements.credential_mode.value === 'provided'
        && registrationForm.elements.api_token.required && registrationForm.elements.api_token.checkVisibility()
        && registrationForm.elements.credential_path_mode.value === 'standard'
        && document.querySelector('#cloudflare-account-standard-path').value === 'Shikigami/Serviço/Cloudflare:Conta:equipe-nova:TunnelApiToken'`)) {
        throw new Error('A conta não sugeriu a entrada padrão do KeePass para o alias ou não permitiu informar o token de início.');
    }
    await click(registrationForm + ' [name=credential_mode][value=existing]');
    if (!await evaluate("registrationForm.elements.api_token.disabled && !registrationForm.elements.api_token.checkVisibility()")) {
        throw new Error('Escolher um token salvo não desabilitou e escondeu o campo de senha.');
    }
    const accessSuccess = 'O API Token tem acesso de leitura aos túneis desta conta.';
    await click(testAccess);
    await waitFor(hasNotification('success', accessSuccess, dialogNotices), 'Testar o acesso da entrada KeePass existente não manteve o resultado no diálogo.');
    if (!await evaluate(`registrationForm.isConnected && registrationForm.closest('dialog').open
        && !document.querySelector('#cloudflare-account-record-equipe-nova')`)) {
        throw new Error('O teste de acesso da conta existente fechou o diálogo ou gravou uma conta.');
    }

    await click(registrationForm + ' [name=credential_path_mode][value=custom]');
    await click(registrationForm + ' [name=credential_mode][value=provided]');
    await evaluate(`fillAccountField('credential_entry_path', 'Equipe/Operações/Cloudflare:TokenDeTúneis');
        fillAccountField('credential_profile', 'equipe');
        fillAccountField('api_token', 'rejected-browser-fixture-0123456789abcdef')`);
    if (!await evaluate(`!registrationForm.elements.credential_entry_path.disabled
        && !registrationForm.elements.api_token.disabled && registrationForm.elements.api_token.type === 'password'`)) {
        throw new Error('O caminho personalizado e o campo protegido de API Token não foram habilitados.');
    }
    await click(testAccess);
    await waitFor(hasNotification('error', 'O API Token de teste não tem acesso à conta.', dialogNotices), 'O erro ao testar o novo API Token não apareceu no diálogo.');
    if (!await evaluate(`registrationForm.isConnected && registrationForm.closest('dialog').open
        && registrationForm.elements.alias.value === 'equipe-nova'
        && registrationForm.elements.account_id.value === '3'.repeat(32)
        && registrationForm.elements.credential_profile.value === 'equipe'
        && registrationForm.elements.credential_entry_path.value === 'Equipe/Operações/Cloudflare:TokenDeTúneis'
        && !document.documentElement.outerHTML.includes('rejected-browser-fixture-0123456789abcdef')`)) {
        throw new Error('A falha de acesso perdeu o rascunho do diálogo ou expôs o API Token no HTML.');
    }
    await evaluate("fillAccountField('api_token', 'browser-fixture-cloudflare-0123456789abcdef')");
    await click(testAccess);
    await waitFor(hasNotification('success', accessSuccess, dialogNotices), 'O teste do novo API Token não confirmou o acesso antes do salvamento.');
    await click(saveAccount);
    await waitFor(`!document.querySelector('${registrationDialog}[open]') && document.querySelector('#cloudflare-account-record-equipe-nova')`,
        'Salvar a conta validada não fechou o diálogo e atualizou a lista.');
    await waitFor(hasNotification('success', 'Conta Cloudflare salva.'), 'Salvar a conta não confirmou o sucesso.');
    if (!await evaluate(`window.testPageInstance === 'portal'
        && !document.documentElement.outerHTML.includes('browser-fixture-cloudflare-0123456789abcdef')`)) {
        throw new Error('Salvar a conta recarregou o portal ou expôs o API Token no HTML.');
    }

    await evaluate(`const supports = CSS.supports.bind(CSS); CSS.supports = (...args) =>
        args[0] === 'field-sizing' ? false : supports(...args);
        document.querySelector('#settings-drawer a[href="?section=conversas"]').click()`);
    await waitFor("document.querySelector('#portal-view[data-portal-chat=preview] [data-chat-input]')", 'A navegação não abriu a prévia de conversas.');
    await evaluate(`window.chatDraft = document.querySelector('[data-chat-input]');
        chatDraft.style.fieldSizing = 'fixed'; window.singleLine = chatDraft.clientHeight;
        chatDraft.value = 'Linha do rascunho\\n'.repeat(80);
        chatDraft.dispatchEvent(new Event('input', {bubbles:true}))`);
    await waitFor("chatDraft.clientHeight > singleLine * 2 && chatDraft.scrollHeight > chatDraft.clientHeight && chatDraft.clientHeight <= document.querySelector('[data-chat]').clientHeight * .35 + 2", 'O compositor da prévia não cresceu até o limite.');
    await evaluate("chatDraft.value = ''; chatDraft.dispatchEvent(new Event('input', {bubbles:true}));");
    await waitFor("chatDraft.clientHeight === singleLine", 'O compositor da prévia não voltou a uma linha.');
    await evaluate("window.chatDraft = document.querySelector('[data-chat-input]'); window.chatDraft.value = 'Rascunho no portal'; document.querySelector('#settings-drawer a[href=\"?section=skills\"]').click()");
    await waitFor("document.querySelector('input[value=\"skill:fixture\"]')", 'A saída de Conversas não abriu as configurações.');
    await evaluate("history.back()");
    await waitFor("window.chatDraft.isConnected && window.chatDraft.value === 'Rascunho no portal'", 'O histórico descartou um rascunho de Conversas.');

    await command('Network.clearBrowserCookies');
    const access = await evaluate("(async () => { const r = await fetch('?section=skills', {headers:{Accept:'application/json'}}); return {status:r.status, markup: (await r.json()).markup}; })()");
    if (access.status !== 401 || access.markup) throw new Error('A navegação JSON aceitou uma sessão ausente.');
"""


def test_portal_updates_in_place_with_protected_navigation(tmp_path: Path) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.parent.mkdir(parents=True)
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8")
    catalog = config.parent / "shikigami" / "skills.toml"
    catalog.parent.mkdir()
    catalog.write_text('schema_version = 1\n[skills.fixture]\nmode = "managed_copy"\nenabled = false\n', encoding="utf-8")
    skill = tmp_path / "shikigami-skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Skill de teste\n", encoding="utf-8")
    create_admin(php, tmp_path)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    client, cookies = new_browser()
    detached_output = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment, **detached_output) as server:
        try:
            sign_in(client, base, server=server)
            run_browser_check(tmp_path, base, cookies, PORTAL_CHECK)
            assert "enabled = true" in catalog.read_text(encoding="utf-8")
        finally:
            server.terminate()

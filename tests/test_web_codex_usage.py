"""Verifica a consulta de franquia pelo painel e o card no navegador."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import time
from types import SimpleNamespace
from urllib.request import HTTPSHandler

import pytest

from onmyoji_daemon.web_conversations.service import start_web_conversations
from tests.test_web_conversations_http import gateway_for, panel, request
from tests.web_admin_http import create_admin, new_browser, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


USAGE_PATH = "/api/codex/usage"


@pytest.fixture
def usage_panel(tmp_path: Path):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    return php


def test_usage_api_checks_session_and_returns_read_only_projection(tmp_path, monkeypatch, usage_panel):
    calls = []
    renews_at = int(time.time()) + 3600

    def app_request(method, params, **_options):
        calls.append((method, params))
        if method == "account/read":
            return {"account": {"type": "chatgpt", "email": "private@example.test"}}
        assert method == "account/rateLimits/read"
        return {
            "accountId": "private-account-fixture",
            "ordinaryUsageAllowed": True,
            "rateLimits": {
                "limitId": "codex", "planType": "pro",
                "primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": renews_at},
                "secondary": {"usedPercent": 70, "windowDurationMins": 10080, "resetsAt": renews_at + 86400},
            },
            "rateLimitResetCredits": {"availableCount": 2, "credits": [{"id": "private-credit-fixture"}]},
        }

    gateway = gateway_for(tmp_path)
    app_server = SimpleNamespace(request=app_request, running=lambda: True, process_epoch="usage-test")
    monkeypatch.setattr(gateway, "app_server", app_server)
    monkeypatch.setattr(gateway, "_app_client", lambda: app_server)
    certificate, key = tls_certificate(tmp_path)
    client_context = ssl.create_default_context(cafile=str(certificate))
    guest, _ = new_browser(HTTPSHandler(context=client_context))
    operator, _ = new_browser(HTTPSHandler(context=client_context))
    api = start_web_conversations(gateway)
    assert api is not None
    tls_context = start._tls_context(certificate, key)
    with (
        closing(gateway.database), closing(api),
        panel(usage_panel, tmp_path, monkeypatch, tls_context=tls_context) as (url, process),
    ):
        assert request(guest, url, USAGE_PATH)[0] == 401
        sign_in(operator, url, server=process)
        assert request(operator, url, USAGE_PATH, method="DELETE")[0] == 405
        assert request(operator, url, USAGE_PATH + "?consume=1")[0] == 400
        assert request(operator, url, "/api/conversations")[0] == 503
        assert calls == []

        deadline = time.monotonic() + 5
        while True:
            status, result = request(operator, url, USAGE_PATH)
            assert status == 200
            if result["status"] != "loading" or time.monotonic() >= deadline:
                break
            time.sleep(0.05)

        assert result["status"] == "available"
        assert result["available_reset_credits"] == 2
        assert result["ordinary_usage_allowed"] is True
        assert result["buckets"][0]["windows"] == [
            {"kind": "primary", "used_percent": 25, "duration_minutes": 300, "resets_at": renews_at},
            {"kind": "secondary", "used_percent": 70, "duration_minutes": 10080, "resets_at": renews_at + 86400},
        ]
        assert all(secret not in json.dumps(result) for secret in (
            "private@example.test", "private-account-fixture", "private-credit-fixture",
        ))
        assert calls == [("account/read", {"refreshToken": False}), ("account/rateLimits/read", {})]


def test_content_panel_escapes_its_title_and_accepts_a_free_body_without_shortcut(tmp_path, usage_panel):
    script = r"""
        $icon = static fn (string $name): string => '<svg aria-hidden="true"></svg>';
        $escape = static fn (string $value): string => htmlspecialchars($value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
        $sectionUrl = static fn (string $id): string => '?section=' . rawurlencode($id);
        require 'webui/src/view-components.php';

        $renderContentPanel('custom-panel', 'code', 'Painel <rascunho> & custos', static function (): void {
            echo '<article><p>Corpo livre</p></article>';
        });
    """
    rendered = subprocess.run(
        [usage_panel, "-r", script], cwd=tmp_path, capture_output=True, encoding="utf-8", check=True, timeout=10,
    ).stdout

    assert 'id="custom-panel"' in rendered
    assert 'aria-labelledby="custom-panel-title"' in rendered
    assert 'id="custom-panel-title"' in rendered
    assert "Painel &lt;rascunho&gt; &amp; custos" in rendered
    assert "<article><p>Corpo livre</p></article>" in rendered
    assert "panel-shortcut" not in rendered
    assert "<a " not in rendered


USAGE_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const fetchPanel = window.fetch.bind(window);
        window.usageRequests = 0;
        window.fetch = async (resource, options) => {
            const {pathname, search} = new URL(resource, location.href);
            if (pathname === '/api/codex/settings') {
                const settings = {revision:'codex-revision', executable:'fixture/codex', resolved_executable:'/local/fixture/codex',
                    version:'1.0.0', model:'', reasoning_effort:'', default_model:'modelo-teste',
                    models:[{id:'modelo-teste', label:'Modelo de teste', efforts:[]}]};
                if (!options?.method || options.method === 'GET') return Response.json({ok:true, settings});
                const payload = JSON.parse(options.body);
                if (payload.action === 'snapshot') {
                    return new Promise(resolve => {
                        window.releaseCodexSettings = () => resolve(Response.json({ok:true, settings}));
                    });
                }
                if (options.method !== 'POST' || payload.action !== 'discover') throw Error('Ação inesperada do Codex CLI.');
                window.codexDiscovery = {revision:payload.revision, csrf:new Headers(options.headers).has('X-CSRF-Token')
                    && Boolean(new Headers(options.headers).get('X-CSRF-Token'))};
                if (!payload.job) return Response.json({ok:true, job:'fixture-job', candidates:[]}, {status:202});
                return new Promise(resolve => {
                    window.releaseCodexDiscovery = () => resolve(Response.json({ok:true,
                        candidates:[{path:'/local/fixture/codex', version:'1.0.0'}]}));
                });
            }
            if (pathname !== '/api/codex/usage') return fetchPanel(resource, options);
            if (options?.method && options.method !== 'GET') throw new Error('Método inesperado para a consulta de uso.');
            if (search === '?details=1') return Response.json({
                status:'available', account_email:'codex@example.test', available_reset_credits:1,
                account_status:'connected', reset_credits:null, ordinary_usage_allowed:false, ordinary_usage_block_reason:'spend_control',
                buckets:[{name:'Codex', plan:'Pro', has_credits:true, credit_balance:'12345678901234567890.125', block_reason:'spend_control', windows:[
                    {kind:'primary', used_percent:42, duration_minutes:300, resets_at:1800000000}
                ]}],
            });
            if (search) throw new Error('Consulta de franquia inesperada.');
            window.usageRequests++;
            if ([1, 3].includes(window.usageRequests)) return Response.json({status:'unavailable'});
            if ([2, 4].includes(window.usageRequests)) return Response.json({status:'loading'});
            return Response.json({status:'available', available_reset_credits:0, ordinary_usage_allowed:true, buckets:[{
                name:'Codex', plan:'Pro', windows:[
                    {kind:'primary', used_percent:25, duration_minutes:300, resets_at:1800000000},
                    {kind:'secondary', used_percent:70, duration_minutes:10080, resets_at:null}
                ]
            }]});
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=visao-geral'});
    await waitFor("window.usageRequests === 1 && document.querySelector('[data-codex-usage-retry]:not([hidden]):enabled')", 'O card não ofereceu nova tentativa.');
    const iconLayout = `(() => {
        const heading = document.querySelector('[data-portal-view="visao-geral"] .workspace-header.page-header');
        const daemonCard = document.querySelector('.summary-grid > .summary-card.kpi-card');
        const codexPanel = document.querySelector('#codex-usage.panel.content-panel');
        const dashboard = heading?.querySelector(':scope > svg');
        const daemonTitle = daemonCard?.querySelector(':scope > dt');
        const daemonValue = daemonCard?.querySelector(':scope > dd');
        const daemon = daemonTitle?.querySelector(':scope > svg');
        const codex = codexPanel?.querySelector('.panel-header > svg');
        const arrow = codexPanel?.querySelector('.panel-shortcut > svg');
        const [dashboardSize, daemonSize, codexSize, arrowSize] = [dashboard, daemon, codex, arrow]
            .map(icon => icon?.getBoundingClientRect());
        return dashboardSize?.width >= 40 && !heading.querySelector('.section-icon') && !daemonCard?.querySelector('.summary-icon')
            && [daemonSize, codexSize].every(size => size?.width === dashboardSize.width && size.height === dashboardSize.height)
            && daemonSize.right < daemonTitle.getBoundingClientRect().left && daemonSize.right < daemonValue?.getBoundingClientRect().left
            && arrowSize?.width < dashboardSize.width;
    })()`;
    const kpiLayout = `(() => {
        const summary = document.querySelector('[data-portal-view="visao-geral"] .summary-grid');
        const cards = [...summary.querySelectorAll(':scope > .kpi-card')];
        const system = document.getElementById('system-kpi')?.closest('.kpi-card');
        const daemon = cards.find(card => card.querySelector('dt').textContent.trim() === 'Daemon');
        if (cards.length !== 2 || !daemon || !cards.includes(system)
            || system.querySelector('dt').textContent.trim() !== 'Sistema') return false;

        const close = (first, second) => Math.abs(first - second) < 1;
        const row = summary.getBoundingClientRect();
        const fillsRow = bounds => close(bounds.left, row.left) && close(bounds.right, row.right);
        const daemonBounds = daemon.getBoundingClientRect();
        const systemBounds = system.getBoundingClientRect();
        if (innerWidth === 320) {
            return daemonBounds.bottom < systemBounds.top && fillsRow(daemonBounds) && fillsRow(systemBounds);
        }

        if (!close(daemonBounds.top, systemBounds.top) || !close(daemonBounds.width, systemBounds.width)
            || daemonBounds.right >= systemBounds.left || !close(daemonBounds.left, row.left)
            || !close(systemBounds.right, row.right)) return false;

        const next = system.nextSibling;
        system.remove();
        try {
            return fillsRow(daemon.getBoundingClientRect());
        } finally {
            summary.insertBefore(system, next);
        }
    })()`;
    for (const width of [320, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height:568, deviceScaleFactor:1, mobile:false});
        await waitFor(`innerWidth === ${width}`, `A tela não passou para ${width} px.`);
        if (!await evaluate(iconLayout)) throw Error(`Os ícones da Visão geral, do Daemon e do Codex estão desalinhados em ${width} px.`);
        if (!await evaluate(kpiLayout)) throw Error(`Os indicadores Daemon e Sistema não se ajustaram à largura em ${width} px.`);
    }
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await waitFor('innerWidth === 320', 'A tela não voltou para 320 px.');
    if (!await evaluate(`(() => {
        const card = document.querySelector('#codex-usage');
        const header = card.querySelector('.panel-header');
        const menuIcon = document.querySelector('#settings-drawer a[href="?section=codex"] svg');
        const title = header.querySelector('h2');
        const shortcut = header.querySelector('a.panel-shortcut');
        return title.textContent.trim() === 'Codex' && menuIcon?.querySelector('rect')
            && menuIcon.querySelectorAll('circle').length === 2
            && header.querySelector('svg').isEqualNode(menuIcon)
            && title.id === card.getAttribute('aria-labelledby') && title.tabIndex === -1
            && !document.querySelector('[data-codex-account-email]')
            && shortcut?.getAttribute('aria-label') === 'Abrir configurações do Codex CLI'
            && shortcut.getBoundingClientRect().left > title.getBoundingClientRect().right;
    })()`)) throw Error('O título, o ícone ou o atalho do card Codex não correspondem ao menu.');
    await evaluate("document.querySelector('[data-codex-usage-retry]').click()");
    await waitFor("window.usageRequests === 2 && document.querySelector('[data-codex-usage-body][aria-busy=true]')", 'A consulta em andamento não apareceu no card.');
    await waitFor("window.usageRequests === 3 && document.querySelector('[data-codex-usage-retry]:enabled')"
        + " && document.querySelector('[data-codex-usage-status]').textContent.includes('indisponíveis')", 'A falha da nova tentativa não apareceu no card.');
    if (await evaluate("Boolean(document.querySelector('[data-portal-notification]'))")) {
        throw Error('A consulta do card duplicou a mensagem em uma notificação.');
    }
    await evaluate("document.querySelector('[data-codex-usage-retry]').click()");
    await waitFor(`(() => {
        const card = document.querySelector('#codex-usage');
        const stats = [...card.querySelectorAll('[data-codex-usage-stat]')].map(node => node.textContent);
        const credits = card.querySelector('[data-codex-usage-credits]');
        const reset = card.querySelector('[data-codex-usage-reset]');
        return !card.querySelector('[aria-busy=true]') && stats.some(text => text.includes('25%'))
            && stats.some(text => text.includes('70%')) && credits?.textContent.trim() === '0'
            && reset?.textContent.trim() && reset.getClientRects().length > 0;
    })()`, 'Janelas, horário de renovação ou zero reinícios não apareceram.');
    if (!await evaluate(`(() => {
        const bounds = document.querySelector('#codex-usage').getBoundingClientRect();
        return bounds.width > 0 && bounds.left >= 0 && bounds.right <= innerWidth && document.documentElement.scrollWidth <= innerWidth;
    })()`)) throw Error('O card ultrapassa a largura da tela em 320 px.');
    await evaluate("document.querySelector('#codex-usage a.panel-shortcut').click()");
    await waitFor("document.querySelector('[data-portal-view=codex] h1')?.textContent.trim() === 'Codex CLI'"
        + " && new URLSearchParams(location.search).get('section') === 'codex'", 'O atalho não abriu a configuração do Codex CLI.');
    await waitFor(`document.querySelector('#details [data-codex-account-email]')?.textContent === 'codex@example.test'
        && document.querySelector('#codex-usage [data-codex-usage-stat]')?.textContent.includes('42%')
        && document.querySelector('[data-codex-usage-status]').textContent.includes('limite de gastos')
        && document.querySelector('[data-codex-bucket-credits]:not([hidden])').textContent.includes('12345678901234567890,125')
        && document.querySelector('[data-codex-bucket-block]').hidden
        && document.querySelector('[data-codex-reset-count]:not([hidden])')?.textContent === 'O Codex informou 1 cupom sem detalhes individuais.'
        && !document.querySelector('[data-codex-usage-summary]')
        && document.querySelector('[data-codex-reset-credits]').hidden && !document.querySelector('[data-codex-reset-use]:enabled')`,
    'A configuração do Codex não exibiu a conta e os limites.');
    await waitFor("typeof window.releaseCodexSettings === 'function'", 'O Codex CLI não iniciou a leitura das configurações.');
    if (!await evaluate("document.querySelector('[data-codex-executables]:disabled')?.value === 'fixture/codex'")) {
        throw Error('O seletor precisa mostrar o caminho configurado enquanto consulta a versão.');
    }
    if (!await evaluate(`(() => {
        const view = document.querySelector('[data-portal-view=codex]');
        const heading = view.querySelector('.workspace-header.page-header');
        const panels = [...view.querySelector('.codex-settings-panels').children];
        const ids = panels.map(panel => panel.id).join(',');
        return heading?.querySelector(':scope > svg') && !heading.querySelector('.section-icon')
            && ids === 'details,codex-usage,codex-executable,codex-defaults,codex-permissions'
            && panels.every(panel => panel?.matches('.content-panel') && !panel.querySelector('.panel-shortcut'));
    })()`)) throw Error('O Codex CLI não reutilizou o cabeçalho e os painéis da interface.');
    await evaluate(`(() => {
        const panels = ['details', 'codex-usage', 'codex-executable', 'codex-defaults', 'codex-permissions'].map(id => document.getElementById(id));
        for (const panel of panels) {
            const header = panel.querySelector(':scope > .panel-header');
            const panelBounds = panel.getBoundingClientRect();
            const headerBounds = header.getBoundingClientRect();
            const panelStyle = getComputedStyle(panel);
            const left = panelBounds.left + parseFloat(panelStyle.borderLeftWidth);
            const right = panelBounds.right - parseFloat(panelStyle.borderRightWidth);
            if (getComputedStyle(header).borderBlockEndWidth !== '2px'
                || Math.abs(headerBounds.left - left) > 0.5 || Math.abs(headerBounds.right - right) > 0.5) {
                throw Error('A linha de 2px do título precisa ocupar toda a largura interna de ' + panel.id + '.');
            }
        }

        const footers = ['#codex-executable > .form-footer', '#codex-defaults > form > .form-footer'];
        for (const selector of footers) {
            const footer = document.querySelector(selector);
            if (!footer || parseFloat(getComputedStyle(footer).borderBlockStartWidth) !== 0) {
                throw Error('O rodapé de ações deve usar espaçamento em ' + selector + '.');
            }
        }

        const maxRowPadding = 0.5 * parseFloat(getComputedStyle(document.documentElement).fontSize);
        for (const id of ['details', 'codex-executable']) {
            const rows = [...document.querySelectorAll('#' + id + ' > .detail-list-plain > .detail-row')];
            if (rows.length < 2) throw Error('O painel ' + id + ' precisa de uma lista compacta de detalhes.');
            for (const row of rows) {
                const style = getComputedStyle(row);
                const padding = [style.paddingBlockStart, style.paddingBlockEnd].map(parseFloat);
                if (style.borderBlockStartWidth !== '0px' || style.borderBlockEndWidth !== '0px'
                    || !padding.every(value => value > 0 && value <= maxRowPadding)) {
                    throw Error('Os itens de ' + id + ' devem usar espaçamento compacto, sem divisórias.');
                }
            }
        }
    })()`);
    if (!await evaluate(`(() => {
        const discover = document.querySelector('[data-codex-discover]');
        const saveDefaults = document.querySelector('[data-codex-defaults] button[type=submit]');
        const secondary = [discover, document.querySelector('[data-codex-retry]'),
            document.querySelector('#codex-executable-confirmation button[value=cancel]')];
        const primary = [saveDefaults, document.querySelector('[data-codex-review]'),
            document.querySelector('#codex-executable-confirmation button[value=save]')];
        const disabledDiscover = getComputedStyle(discover);
        const disabledSave = getComputedStyle(saveDefaults);
        return secondary.every(button => button?.matches('.primary-button.secondary-button'))
            && primary.every(button => button?.matches('.primary-button:not(.secondary-button)'))
            && discover.matches(':disabled') && saveDefaults.matches(':disabled')
            && disabledDiscover.cursor === 'default' && disabledSave.cursor === 'default'
            && disabledDiscover.backgroundColor === disabledSave.backgroundColor
            && disabledDiscover.borderTopColor === disabledSave.borderTopColor
            && disabledDiscover.color === disabledSave.color;
    })()`)) throw Error('As ações do Codex CLI não respeitam a hierarquia e o estado desabilitado.');
    await evaluate('window.releaseCodexSettings()');
    await waitFor("document.querySelector('[data-codex-discover]:enabled')"
        + " && document.querySelector('[data-codex-defaults] select[name=model]:enabled')"
        + " && document.querySelector('[data-codex-defaults] button[type=submit]:disabled')", 'A leitura inicial habilitou as ações erradas.');
    if (!await evaluate(`(() => {
        const select = document.querySelector('[data-codex-executables]');
        return select.options.length === 1 && select.value === '/local/fixture/codex'
            && select.selectedOptions[0].textContent === '1.0.0 · Configurado · /local/fixture/codex'
            && document.querySelector('[data-codex-active-path]').textContent === 'fixture/codex'
            && document.querySelector('[data-codex-review]').disabled && !window.codexDiscovery;
    })()`)) throw Error('O executável configurado deve aparecer selecionado antes de procurar.');
    if (!await evaluate(`(() => {
        const model = document.querySelector('[data-codex-defaults] select[name=model]');
        const save = document.querySelector('[data-codex-defaults] button[type=submit]');
        model.value = 'modelo-teste';
        model.dispatchEvent(new Event('change', {bubbles:true}));
        const discoverStyle = getComputedStyle(document.querySelector('[data-codex-discover]'));
        const saveStyle = getComputedStyle(save);
        return !save.disabled && discoverStyle.backgroundColor !== saveStyle.backgroundColor
            && discoverStyle.color !== saveStyle.color;
    })()`)) throw Error('Salvar padrões deveria habilitar após edição e ter aparência primária.');
    await evaluate("document.querySelector('[data-codex-discover]').click()");
    await waitFor(`(() => {
        const button = document.querySelector('[data-codex-discover]');
        const indicator = button.querySelector('[data-portal-busy-label]');
        const select = document.querySelector('[data-codex-executables]');
        return typeof window.releaseCodexDiscovery === 'function' && button.disabled
            && button.getAttribute('aria-busy') === 'true' && button.innerText.trim() === 'Procurar'
            && select.value === '/local/fixture/codex'
            && indicator.getBoundingClientRect().width > 0 && getComputedStyle(indicator).visibility === 'visible';
    })()`, 'O indicador deve aparecer junto ao texto enquanto a procura estiver em andamento.');
    await evaluate('window.releaseCodexDiscovery()');
    await waitFor("window.codexDiscovery?.revision === 'codex-revision' && window.codexDiscovery.csrf"
        + " && document.querySelector('[data-codex-discovery-status]').textContent.includes('Nenhum executável')", 'Procurar não enviou os dados necessários ou não mostrou o resultado.');
    if (!await evaluate(`(() => {
        const button = document.querySelector('[data-codex-discover]');
        const select = document.querySelector('[data-codex-executables]');
        return !button.disabled && button.getAttribute('aria-busy') === 'false' && button.innerText.trim() === 'Procurar'
            && select.options.length === 1 && select.value === '/local/fixture/codex'
            && getComputedStyle(button.querySelector('[data-portal-busy-label]')).display === 'none';
    })()`)) throw Error('Ao concluir a procura, o botão deve voltar a exibir apenas Procurar.');
"""


def test_overview_retries_and_displays_zero_resets_on_mobile(tmp_path, monkeypatch, usage_panel):
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        'schema_version = 2\n[codex]\nexecutable = "fixture/codex"\n', encoding="utf-8",
    )
    operator, cookies = new_browser()
    with panel(usage_panel, tmp_path, monkeypatch) as (url, process):
        sign_in(operator, url, server=process)
        run_browser_check(tmp_path, url, cookies, USAGE_CHECK)


TOPBAR_USAGE_CHECK = r"""
    await command('Emulation.setDeviceMetricsOverride', {width:360, height:740, deviceScaleFactor:1, mobile:false});
    await command('Emulation.setTouchEmulationEnabled', {enabled: true});
    await command('Emulation.setTimezoneOverride', {timezoneId: 'America/Sao_Paulo'});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        const setTimer = window.setTimeout.bind(window);
        const clearTimer = window.clearTimeout.bind(window);
        const periodic = new Map();
        window.setTimeout = (callback, delay, ...args) => {
            if (delay !== 20000) return setTimer(callback, delay, ...args);
            const fire = () => {
                window.clearTimeout(id);
                callback(...args);
            };
            const id = setTimer(fire, delay);
            periodic.set(id, fire);
            return id;
        };
        window.clearTimeout = (id) => { periodic.delete(id); clearTimer(id); };
        window.advanceTopbarPoll = () => periodic.values().next().value?.();
        window.topbarUsageReads = [];
        window.fetch = (resource, options) => {
            const {pathname, search} = new URL(resource, location.href);
            if (pathname !== '/api/codex/usage' || search || (options?.method ?? 'GET') !== 'GET') {
                return portalFetch(resource, options);
            }
            return new Promise(resolve => window.topbarUsageReads.push(resolve));
        };
    })()`});
    await command('Page.navigate', {url: base + '/?section=conversas'});

    const button = "document.querySelector('[data-topbar-codex-usage]')";
    const popup = "document.querySelector('#topbar-codex-usage')";
    const windowUsage = (kind, duration_minutes, used_percent, resets_at = null) => (
        {kind, duration_minutes, used_percent, resets_at}
    );
    const summary = (...windows) => ({status: 'available', buckets: [
        {name: 'Outro produto', windows: [windowUsage('primary', 300, 90)]},
        {name: 'Codex', windows},
    ]});
    const reply = (index, data) => evaluate(`window.topbarUsageReads[${index}](Response.json(${JSON.stringify(data)}))`);
    const drawing = expected => `(() => {
        const used = ${JSON.stringify(expected)};
        return ['left', 'right', 'full'].every(shape => {
            const track = ${button}.querySelector('[data-topbar-usage-track="' + shape + '"]');
            const fill = ${button}.querySelector('[data-topbar-usage-fill="' + shape + '"]');
            if (!track || !fill) return false;
            if (!Object.hasOwn(used, shape)) return track.hasAttribute('hidden') && fill.hasAttribute('hidden');
            return !track.hasAttribute('hidden') && fill.hasAttribute('hidden') === (used[shape] === 0)
                && fill.getAttribute('pathLength') === '100'
                && parseFloat(fill.getAttribute('stroke-dasharray')) === used[shape];
        });
    })()`;
    const description = (...pieces) => `(() => {
        const values = ${JSON.stringify(pieces.map(value => value.replace(/\s/g, '')))};
        return ['title', 'aria-label'].every(attribute => {
            const label = ${button}.getAttribute(attribute)?.replace(/\\s/g, '');
            return label && values.every(value => label.includes(value));
        });
    })()`;
    const popupText = (...pieces) => `(() => {
        const label = ${popup}.textContent.replace(/\\s/g, '');
        return ${JSON.stringify(pieces.map(value => value.replace(/\s/g, '')))}.every(value => label.includes(value));
    })()`;

    await waitFor(`${button} && window.topbarUsageReads?.length === 1`, 'A top bar deve consultar o consumo resumido já na área de conversas.');
    await reply(0, summary(
        windowUsage('secondary', 10080, 73, Date.parse('2027-01-03T03:05:00Z') / 1000),
        windowUsage('primary', 300, 17, Date.parse('2026-12-31T19:08:00Z') / 1000),
    ));
    const dualDrawing = drawing({left: 17, right: 73});
    const dualLabels = ['5 h 17% - 31/12 16:08', 'Semanal 73% - 03/01 00:05'];
    const dualDescription = description(...dualLabels);
    await waitFor(`(${dualDrawing}) && (${dualDescription})`, 'As janelas de 5 h e semanal devem ocupar as metades corretas, independentemente da ordem dos dados.');
    const point = await evaluate(`(() => {
        const button = ${button};
        const update = document.querySelector('[data-update-indicator]');
        const rect = button.getBoundingClientRect();
        const x = rect.left + rect.width / 2;
        const y = rect.top + rect.height / 2;
        return button.matches('button[popovertarget="topbar-codex-usage"]:enabled') && ${popup}.popover === 'auto'
            && update && rect.right <= update.getBoundingClientRect().left
            && button.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
    })()`);
    if (!point) throw Error('O botão do Codex deve ser acessível à esquerda do indicador de atualização.');
    await command('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [point]});
    await command('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    await waitFor(`${popup}.matches(':popover-open') && (${popupText(...dualLabels)})
        && window.topbarUsageReads.length === 2`, 'Um toque no celular deve abrir o popover nativo com as duas janelas e iniciar uma atualização.');
    if (!await evaluate(`(() => {
        const rect = ${popup}.getBoundingClientRect();
        return rect.width > 0 && rect.left >= 0 && rect.right <= innerWidth;
    })()`)) throw Error('O popover deve caber na largura do celular.');

    const preservesUsage = `(${dualDrawing}) && (${dualDescription}) && ${popup}.matches(':popover-open')
        && (${popupText(...dualLabels)})`;
    await evaluate(`(() => {
        const observer = new MutationObserver(() => {
            if (!(${preservesUsage})) window.usageFlickered = true;
        });
        observer.observe(${button}, {attributes: true, subtree: true});
        observer.observe(${popup}, {attributes: true, childList: true, subtree: true});
        window.stopMonitoringUsage = () => observer.disconnect();
    })()`);
    await reply(1, {status: 'loading'});
    await waitFor('window.topbarUsageReads.length === 3', 'O estado de carregamento do serviço deve agendar nova consulta.');
    if (!await evaluate(`(${preservesUsage}) && !window.usageFlickered`)) throw Error('A nova consulta ocultou ou alterou os valores já apresentados.');
    await evaluate('window.stopMonitoringUsage()');
    await reply(2, summary(windowUsage('primary', 10080, 41)));
    await waitFor(`(${drawing({full: 41})}) && (${description('Semanal', '41%')})
        && (${popupText('Semanal', '41%')}) && !(${popupText('5 h')})`
        + ` && ${popup}.querySelector('dd').textContent.replace(/\\s/g, '') === '41%'`,
        'Quando só houver janela semanal, deve aparecer um círculo inteiro e apenas a linha Semanal.');

    await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    await waitFor(`!${popup}.matches(':popover-open') && document.activeElement === ${button}
        && document.querySelector('[data-chat][data-chat-has-conversation]')`,
        'Escape deve recolher o popover e devolver o foco ao botão, mantendo a conversa aberta.');
    await evaluate("window.dispatchEvent(new Event('online'))");
    await waitFor('window.topbarUsageReads.length === 4', 'Voltar à rede deve atualizar a top bar com o popover fechado.');
    await reply(3, summary(windowUsage('secondary', 10080, 52)));
    await waitFor(`(${drawing({full: 52})}) && (${description('Semanal', '52%')})`, 'A nova franquia não chegou ao indicador recolhido.');
    await evaluate('window.advanceTopbarPoll()');
    await waitFor('window.topbarUsageReads.length === 5', 'O temporizador deve atualizar o indicador sem clique, abertura ou reconexão.');
    await reply(4, summary(windowUsage('primary', 10080, 0)));
    await waitFor(`(${drawing({full: 0})}) && (${description('Semanal', '0%')})`,
        'Com uso zero, deve permanecer somente o traço de fundo, sem um ponto pintado.');
"""


def test_topbar_codex_usage_tracks_windows_without_flickering_on_mobile(tmp_path, monkeypatch, usage_panel):
    operator, cookies = new_browser()
    with panel(usage_panel, tmp_path, monkeypatch) as (url, process):
        sign_in(operator, url, server=process)
        run_browser_check(tmp_path, url, cookies, TOPBAR_USAGE_CHECK)


RESET_CHECK = r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const openSection = async (section, view) => {
        if (await evaluate("document.querySelector('[data-settings-drawer]').inert")) await click('[data-settings-toggle]');
        if (!await evaluate(`document.querySelector('[data-settings-view="${view}"]') !== null`)) {
            await click(view === 'settings' ? '[data-settings-next]' : '[data-settings-back]');
        }
        await click(`nav[data-drawer-view="${view}"]:not([hidden]) .section-link[href="?section=${section}"]`);
    };
    await command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:false});
    await command('Page.enable');
    await command('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const portalFetch = window.fetch.bind(window);
        window.resetPosts = [];
        window.detailReads = 0;
        let redeemed = false;
        window.fetch = async (resource, options) => {
            const {pathname, search} = new URL(resource, location.href);
            if (pathname !== '/api/codex/usage') return portalFetch(resource, options);
            if (options?.method === 'POST') {
                if (search || !options.headers['X-CSRF-Token']) throw Error('Resgate sem a sessão autenticada.');
                resetPosts.push(JSON.parse(options.body));
                return new Promise(resolve => {
                    window.finishResetPost = () => {
                        redeemed = true;
                        resolve(Response.json({status:'reset', message:'Cupom resgatado.'}));
                    };
                });
            }
            const exhausted = Boolean(window.exhausted) && !redeemed;
            const usage = {
                status:'available', available_reset_credits:redeemed ? 2 : 3, ordinary_usage_allowed:!exhausted,
                ordinary_usage_block_reason:exhausted ? 'workspace_owner_credits_depleted' : null,
                buckets:[{name:'Codex',plan:'Team',windows:[
                    {kind:'primary',used_percent:exhausted ? 100 : 25,duration_minutes:300,
                        resets_at:Math.floor(Date.now() / 1000) + (exhausted ? -60 : 3600)},
                    {kind:'secondary',used_percent:20,duration_minutes:10080,resets_at:1800000000},
                ]}],
            };
            if (search === '') return Response.json(usage);
            if (search !== '?details=1') throw Error('Consulta inesperada.');
            detailReads++;
            return Response.json({
                ...usage, account_status:'connected', account_email:'codex@example.test', reset_window_exhausted:exhausted,
                reset_block_reason:exhausted ? null : 'O Codex ainda permite o uso incluído. Não há necessidade confirmada de renovar.',
                reset_credits:[
                    {ref:'later-credit-ref', title:'Cupom posterior', status:'available', expires_at:1850000000, expiry_known:true},
                    {ref:null, title:'Cupom vencido', status:'expired', expires_at:1750000000, expiry_known:true},
                    {ref:redeemed || window.missingFirstRef ? null : 'opaque-fixture-ref', title:'Cupom mensal', status:redeemed ? 'redeemed' : 'available',
                        expires_at:1800000000, expiry_known:true},
                    {ref:'non-expiring-ref', title:'Cupom sem prazo', status:'available', expires_at:null, expiry_known:true},
                ],
            });
        };
    })()`});
    await command('Page.navigate', {url:base + '/?section=codex'});
    await waitFor(`document.readyState === 'complete' && document.querySelector('[data-codex-reset-use]:not([hidden]):disabled')
        && document.querySelector('[data-codex-reset-reason]')?.textContent.includes('O Codex ainda permite o uso incluído.')`,
    'O resgate deve ficar desabilitado enquanto a franquia regular estiver disponível.');
    if (!await evaluate(`(() => {
        const card = document.querySelector('#codex-usage');
        const list = card.querySelector('[data-codex-reset-list]');
        const rows = [...list.children];
        const titles = rows.map(row => row.querySelector('[data-codex-reset-title]').textContent);
        const reason = card.querySelector('[data-codex-reset-reason]');
        const style = getComputedStyle(reason);
        return titles.join('|') === 'Cupom mensal|Cupom posterior|Cupom sem prazo'
            && rows[0].querySelector('[data-codex-reset-use]').disabled
            && list.querySelectorAll('[data-codex-reset-use]').length === 1
            && !card.querySelector('[data-codex-usage-summary]') && card.querySelector('[data-codex-reset-count]').hidden
            && !list.textContent.includes('Disponível') && list.textContent.includes('Vence em')
            && style.textAlign === 'center' && style.backgroundColor !== 'rgba(0, 0, 0, 0)'
            && reason.getBoundingClientRect().bottom <= list.getBoundingClientRect().top
            && document.documentElement.scrollWidth <= innerWidth;
    })()`)) throw Error('Os cupons, a ordem por vencimento ou o aviso não correspondem ao layout esperado.');

    await evaluate('window.exhausted = true; window.missingFirstRef = true');
    await openSection('visao-geral', 'main');
    await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'Não foi possível navegar à Visão geral.');
    if (await evaluate("Boolean(document.querySelector('[data-codex-reset-list]'))")) throw Error('Os cupons foram exibidos na Visão geral.');
    await openSection('codex', 'settings');
    await waitFor("detailReads === 2 && document.querySelector('[data-codex-reset-use]:not([hidden]):disabled')"
        + " && document.querySelector('[data-codex-reset-reason]').textContent.includes('primeiro cupom')",
    'O primeiro cupom sem referência precisa continuar bloqueado e mostrar o motivo.');
    await evaluate('window.missingFirstRef = false');
    await openSection('visao-geral', 'main');
    await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'Não foi possível voltar à Visão geral.');
    await openSection('codex', 'settings');
    await waitFor("detailReads === 3 && document.querySelector('[data-codex-reset-use]:not([hidden]):enabled')"
        + " && document.querySelector('[data-codex-reset-reason]').hidden"
        + " && document.querySelector('[data-codex-usage-status]').textContent.includes('Os créditos do workspace se esgotaram.')",
    'A janela esgotada com renovação vencida deve habilitar o cupom e exibir o aviso de créditos.');
    await click('[data-codex-reset-use]:enabled');
    await waitFor(`document.querySelector('#codex-reset-confirmation').open
        && document.querySelector('[data-codex-reset-selection]').textContent === 'Cupom mensal'
        && document.querySelector('#codex-reset-confirmation').textContent.includes('consome 1 cupom')
        && resetPosts.length === 0`, 'Usar deve pedir confirmação e identificar o cupom sem resgatá-lo.');
    await click('#codex-reset-confirmation button[value=cancel]');
    await waitFor("!document.querySelector('#codex-reset-confirmation').open && resetPosts.length === 0", 'Cancelar consumiu um cupom.');

    await click('[data-codex-reset-use]:enabled');
    await click('#codex-reset-confirmation button[value=redeem]');
    await waitFor(`(() => {
        const confirm = document.querySelector('#codex-reset-confirmation button[value=redeem]');
        return resetPosts.length === 1 && resetPosts[0].credit === 'opaque-fixture-ref' && resetPosts[0].confirm === true
            && confirm.disabled && confirm.innerText.trim() === 'Confirmar resgate' && confirm.hasAttribute('data-portal-busy');
    })()`, 'A confirmação não enviou o único resgate ou não exibiu o andamento.');
    await evaluate('window.finishResetPost()');
    await waitFor(`!document.querySelector('#codex-reset-confirmation').open && resetPosts.length === 1 && detailReads === 4
        && document.querySelectorAll('[data-codex-usage-stat]').length === 2
        && document.querySelector('[data-codex-usage-stat]').textContent.includes('25%')
        && !document.querySelector('[data-codex-reset-list]').textContent.includes('Cupom mensal')
        && document.querySelector('[data-codex-reset-list] [data-codex-reset-title]').textContent === 'Cupom posterior'
        && document.querySelector('[data-codex-reset-use]:not([hidden]):disabled')
        && document.querySelector('[data-portal-notification=success]')?.textContent.includes('Cupom resgatado')`,
    'O resgate não atualizou a franquia e o estado do cupom.');
"""


def test_codex_reset_requires_eligible_coupon_and_explicit_confirmation(tmp_path, monkeypatch, usage_panel):
    operator, cookies = new_browser()
    with panel(usage_panel, tmp_path, monkeypatch) as (url, process):
        sign_in(operator, url, server=process)
        run_browser_check(tmp_path, url, cookies, RESET_CHECK)

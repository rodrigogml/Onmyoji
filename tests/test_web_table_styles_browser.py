"""Check shared table stripes against the styles used by every table context."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]


def test_table_stripes_cover_portal_dialogs_and_markdown(tmp_path: Path) -> None:
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(ROOT / "webui/public"))
    )
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        run_browser_check(tmp_path, base, [], r"""
    await command('Page.navigate', {url: base + '/assets/app.css'});
    await waitFor("document.readyState === 'complete'", 'Fixture did not load.');
    await evaluate(`document.documentElement.innerHTML = '<head></head><body></body>'`);
    for (const name of ['app', 'chat-format', 'cloudflare', 'keepass-vault', 'portal', 'skills-editor']) {
        await evaluate(`new Promise((resolve, reject) => {
            const link = document.createElement('link');
            link.rel = 'stylesheet'; link.href = '${base}/assets/${name}.css';
            link.onload = resolve; link.onerror = reject; document.head.append(link);
        })`);
    }
    const contexts = [
        ['catalog-table', '', 'cloudflare-tunnel-table'],
        ['data-table catalog-table', 'catalog-table-frame', ''],
        ['data-table update-local-changes', '', ''],
        ['catalog-table keepass-vault-table', 'keepass-vault-group', ''],
        ['data-table keepass-vault-detail-table', '', ''],
        ['', 'chat-table-scroll', ''],
        ['', 'skills-md-table', ''],
        ['', '', ''],
    ];
    await evaluate(`(() => {
        for (const [classes, frameClass, id] of ${JSON.stringify(contexts)}) {
            const frame = document.createElement('section'); frame.className = frameClass;
            frame.innerHTML = '<table class="' + classes + '" id="' + id + '"><caption>Fixture</caption>'
                + '<thead><tr><th>Item</th><th>Status</th><th>Actions</th></tr></thead><tbody></tbody></table>';
            document.body.append(frame);
            const body = frame.querySelector('tbody');
            // Exercise dynamic insertion, as used by AJAX, chat, vault and editor tables.
            for (let index = 0; index < 3; index++) {
                body.insertAdjacentHTML('beforeend', '<tr><th scope="row">Item</th><td>Ready</td>'
                    + '<td><div class="catalog-row-actions"><button>Action</button></div></td></tr>');
            }
        }
    })()`);
    for (const width of [320, 760, 1440]) {
        await command('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        const failures = await evaluate(`(() => {
            const color = node => getComputedStyle(node).backgroundColor;
            return [...document.querySelectorAll('table')].flatMap((table, index) => {
                const rows = [...table.tBodies[0].rows];
                const colors = rows.map(color);
                const valid = colors[0] !== colors[1] && colors[0] === colors[2]
                    && !colors.includes('rgba(0, 0, 0, 0)')
                    && rows.every((row, i) => [...row.cells].every(cell => color(cell) === colors[i]));
                return valid ? [] : [{index, colors, cells: rows.map(r => [...r.cells].map(color))}];
            });
        })()`);
        if (failures.length) throw new Error('Stripes failed at ' + width + 'px: ' + JSON.stringify(failures));
    }
""")
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)

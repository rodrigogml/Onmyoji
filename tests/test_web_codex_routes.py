"""Verifica o encaminhamento das rotas Codex sem iniciar o Gateway."""

from pathlib import Path
import shutil
import ssl
import urllib.request

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, new_browser, open_panel, tls_certificate
from webui import start


@pytest.mark.parametrize("secure", [False, True], ids=["local", "https"])
def test_codex_namespace_forwards_to_the_portal_allowlist(tmp_path, monkeypatch, secure):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    shutil.copytree(Path(__file__).resolve().parents[1] / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)

    handlers, tls_context = (), None
    if secure:
        certificate, key = tls_certificate(tmp_path)
        tls_context = start._tls_context(certificate, key)
        client_context = ssl.create_default_context(cafile=str(certificate))
        handlers = (urllib.request.HTTPSHandler(context=client_context),)
    browser, _ = new_browser(*handlers)

    with panel(php, tmp_path, monkeypatch, tls_context=tls_context) as (url, _):
        for path in ("/api/codex/usage", "/api/codex/settings", "/api/codex/login"):
            status, headers, _ = open_panel(browser, url, path)
            assert status == 401
            assert headers.get_content_type() == "application/json"

        status, _, body = open_panel(browser, url, "/api/codex/new-operation?auth=entrar")
        assert status == 404
        assert body == "Página não encontrada."

        for path in ("/api/codex/", "/api/codex/index.php", "/api/codex/login/extra",
                     "/api/codex/../index.php", "/api/codex%2flogin", "/api/codex/%6cogin"):
            status, _, body = open_panel(browser, url, path)
            assert status == 404, path
            assert body != "Página não encontrada."

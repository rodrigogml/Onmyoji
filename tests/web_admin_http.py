"""Credenciais descartáveis e cliente HTTP para testes da Web UI."""

from html.parser import HTMLParser
import http.cookiejar
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request


ADMIN = "operador-teste"
PASSWORD = "Senha de teste longo prazo 27"


class CsrfField(HTMLParser):
    token = ""

    def handle_starttag(self, tag, attributes):
        fields = dict(attributes)
        if tag == "input" and fields.get("name") == "csrf":
            self.token = fields.get("value", "")


def csrf_from(page):
    parser = CsrfField()
    parser.feed(page)
    assert parser.token
    return parser.token


def create_admin(php, root):
    subprocess.run(
        [php, "-r", "require 'webui/src/auth.php'; createWebAccount(getcwd(), $argv[1], $argv[2]);", ADMIN, PASSWORD],
        cwd=root, check=True, capture_output=True,
    )


def new_browser(*handlers):
    cookies = http.cookiejar.CookieJar()
    browser = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(cookies), *handlers)
    return browser, cookies


def open_panel(browser, base_url, path="/", fields=None, *, headers=None):
    data = urllib.parse.urlencode(fields).encode() if fields is not None else None
    request = urllib.request.Request(base_url + path, data=data, headers=headers or {})
    try:
        response = browser.open(request, timeout=15)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.code, response.headers, response.read().decode("utf-8")


def wait_for_panel(browser, base_url, server):
    for _ in range(80):
        try:
            return open_panel(browser, base_url, "/?auth=entrar")
        except urllib.error.URLError:
            if server.poll() is not None:
                raise
            time.sleep(0.05)
    raise AssertionError("O servidor PHP não iniciou.")


def sign_in(browser, base_url, *, remember=False, server=None):
    status, _, page = (wait_for_panel(browser, base_url, server) if server
                       else open_panel(browser, base_url, "/?auth=entrar"))
    assert status == 401
    status, _, page = open_panel(browser, base_url, "/?auth=entrar", {
        "csrf": csrf_from(page), "username": ADMIN, "password": PASSWORD, "remember": "1" if remember else "0",
    })
    assert status == 200 and "Sair deste dispositivo" in page
    return page

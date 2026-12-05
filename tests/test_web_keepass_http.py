"""Exercita o portal KeePass com o backend real e dependências locais simuladas."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tomllib

import pytest

from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in


ROOT = Path(__file__).resolve().parents[1]
ROUTE = "/?section=keepass"
JSON_HEADERS = {"Accept": "application/json"}
PASSWORD = " senha-mestra-fixture-ç "
NEW_PASSWORD = "outra-senha-mestra-ç"
INVALID_PASSWORD = "senha-incorreta-fixture-ç"
PRIVATE_OUTPUT = "conteudo-privado-keepass-fixture"
SETTINGS_PASSWORD = "chave-real-do-painel-ç"
SETTINGS_DECOY = "chave-alternativa-do-painel-ç"
ADMIN_SESSION_DIRECTORY = Path("tmp/web-ui/admin-sessions/http")

# O CLI simulado aceita apenas as chamadas esperadas e emite conteúdo privado
# inclusive na falha, para detectar se a ponte repassa sua saída ao navegador.
KEEPASS_CLI = """
from hashlib import sha256
from pathlib import Path
import sys

arguments = sys.argv[1:]
if arguments == ['--version']:
    print('2.7.0')
    raise SystemExit(0)

passwords = sys.stdin.buffer.read().decode('utf-8').splitlines()
password_hash = sha256(passwords[0].encode()).digest()
database = Path(arguments[-1])
if arguments[:-1] == ['db-create', '--set-password']:
    assert len(passwords) == 2 and passwords[0] == passwords[1]
    with database.open('xb') as output:
        output.write(password_hash)
elif arguments[:-1] == ['ls', '-q']:
    assert len(passwords) == 1
    if not database.is_file() or database.read_bytes()[:32] != password_hash:
        print('conteudo-privado-keepass-fixture ' + passwords[0], file=sys.stderr)
        raise SystemExit(1)
    print('conteudo-privado-keepass-fixture')
else:
    raise AssertionError('Argumentos inesperados para o CLI KeePassXC.')
"""

WEB_ENTRYPOINT = """
import ctypes
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver
from onmyoji_daemon.mcp.credentials import web_real

root = Path(sys.argv[2])
fixture = root / 'tmp' / 'keepass-fixture'
executable = fixture / ('keepassxc-cli.exe' if os.name == 'nt' else 'keepassxc-cli')
real_run = subprocess.run
real_store = web_real.operations.store_profile_password


def run(command, *args, **kwargs):
    if isinstance(command, list) and command and Path(command[0]) == executable:
        command = [sys.executable, '-B', '-X', 'utf8', str(fixture / 'cli.py'), *command[1:]]
    return real_run(command, *args, **kwargs)


def store_profile_password(*args, **kwargs):
    if (fixture / 'storage-unavailable').exists():
        raise web_real.operations.ProfileOperationError('password_storage_failed', 'Provedor de teste indisponível.')
    return real_store(*args, **kwargs)


def windows_secret(target):
    return fixture / sha256(target.encode()).hexdigest()


def write_windows_credential(pointer, flags):
    credential = pointer._obj
    value = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode('utf-16-le')
    windows_secret(credential.TargetName).write_text(value, encoding='utf-8')
    return 1


def delete_windows_credential(target, kind, flags):
    windows_secret(target).unlink(missing_ok=True)
    return 1


def read_windows_password(target):
    try:
        return windows_secret(target).read_text(encoding='utf-8')
    except FileNotFoundError as error:
        raise CredentialError('auth_unavailable', 'Credencial de teste ausente.') from error


subprocess.run = run
web_real.operations.store_profile_password = store_profile_password
if os.name == 'nt':
    KeePassCredentialResolver._windows_credential = staticmethod(read_windows_password)
    ctypes.windll.advapi32.CredWriteW = write_windows_credential
    ctypes.windll.advapi32.CredDeleteW = delete_windows_credential

raise SystemExit(web_real.main())
"""


@pytest.fixture
def keepass_panel(tmp_path: Path):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")

    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    source = Path("onmyoji-daemon/src/onmyoji_daemon")
    shutil.copytree(ROOT / source, tmp_path / source, ignore=shutil.ignore_patterns("__pycache__"))
    bridge = tmp_path / source / "mcp/credentials/web.py"
    bridge.rename(bridge.with_name("web_real.py"))
    bridge.write_text(WEB_ENTRYPOINT, encoding="utf-8")
    fixture = tmp_path / "tmp/keepass-fixture"
    fixture.mkdir(parents=True)
    (fixture / "cli.py").write_text(KEEPASS_CLI, encoding="utf-8")
    executable = fixture / ("keepassxc-cli.exe" if os.name == "nt" else "keepassxc-cli")
    executable.touch()
    executable.chmod(0o755)

    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8")
    create_admin(php, tmp_path)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = {key: value for key, value in os.environ.items() if key not in {
        "ONMYOJI_WEBUI_PROXY_TOKEN", "PHP_CLI_SERVER_WORKERS", "ONMYOJI_SETUP_PASSWORD",
    }}
    environment["PATH"] = os.pathsep.join((str(fixture), environment.get("PATH", "")))
    command = [php, "-S", address, "-t", "webui/public"]
    with subprocess.Popen(command, cwd=tmp_path, env=environment, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as server:
        try:
            yield tmp_path, f"http://{address}", server
        finally:
            server.terminate()


def assert_private(body: str) -> None:
    secrets = (PASSWORD, NEW_PASSWORD, INVALID_PASSWORD, PRIVATE_OUTPUT, SETTINGS_PASSWORD, SETTINGS_DECOY)
    assert all(secret.strip() not in body for secret in secrets)


def read_keepass(browser, url: str, route: str = ROUTE) -> tuple[str, str]:
    status, _, page = open_panel(browser, url, route)
    assert status == 200
    assert_private(page)
    revisions = set(re.findall(r'name="revision"\s+value="([a-f0-9]{64})"', page))
    assert len(revisions) == 1
    return revisions.pop(), page


def post_keepass(browser, url: str, csrf: str, revision: str, action: str, expected: int = 200, *,
                 route: str = ROUTE, namespace: str = "keepass", **fields) -> dict:
    status, headers, body = open_panel(browser, url, route, {
        "csrf": csrf, "revision": revision, "action": f"{namespace}:{action}", **fields,
    }, headers=JSON_HEADERS)
    assert status == expected, body
    assert headers.get_content_type() == "application/json"
    assert_private(body)
    result = json.loads(body)
    assert result["ok"] is (expected == 200)
    return result


def configured_passwords(real: str = SETTINGS_PASSWORD, decoy: str = SETTINGS_DECOY) -> dict[str, str]:
    return {"real_password": real, "real_confirmation": real,
            "decoy_password": decoy, "decoy_confirmation": decoy}


def unlock_keepass_settings(browser, url: str, csrf: str, *, real: str = SETTINGS_PASSWORD, decoy: str = SETTINGS_DECOY) -> None:
    """Cadastra as senhas iniciais e abre a configuração para preparar um cenário."""
    post_keepass(browser, url, csrf, "", "configure", namespace="keepass-access", **configured_passwords(real, decoy))
    post_keepass(browser, url, csrf, "", "unlock", namespace="keepass-settings", password=real)


def test_web_keepass_manages_profiles_without_exposing_the_master_password(keepass_panel) -> None:
    root, url, server = keepass_panel
    browser, _ = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    unlock_keepass_settings(browser, url, csrf)
    revision, page = read_keepass(browser, url)
    assert 'value="keepass:create"' in page

    database = root / "configs/mcp/vaults/interno.kdbx"
    credentials = root / "configs/mcp/credentials.toml"
    expected_content = hashlib.sha256(PASSWORD.encode()).digest()
    create = {"name": "interno", "mode": "local", "executable": "native", "roots": "APIs/Equipe; Logins/Área",
              "password": PASSWORD, "password_confirmation": PASSWORD}
    post_keepass(browser, url, "csrf-invalido", revision, "create", 403, **create)
    post_keepass(browser, url, csrf, revision, "create", 422, **(create | {"executable": sys.executable}))
    post_keepass(browser, url, csrf, revision, "create", 422, **(create | {"password_confirmation": INVALID_PASSWORD}))
    assert not database.exists() and not credentials.exists()

    created = post_keepass(browser, url, csrf, revision, "create", **create)
    assert "keepass-profiles" in created["fragments"]
    assert database.read_bytes() == expected_content
    original_config = credentials.read_text(encoding="utf-8")
    assert_private(original_config)
    config = tomllib.loads(original_config)
    assert config["profiles"]["interno"]["allowed_entry_roots"] == ["APIs/Equipe", "Logins/Área"]

    current, page = read_keepass(browser, url)
    assert current != revision and "interno" in page
    assert all(f'value="keepass:{action}"' in page for action in ("test", "remove"))
    assert 'id="keepass-editor"' not in page
    editor = ROUTE + "&profile=interno"
    editor_revision, editor_page = read_keepass(browser, url, editor)
    assert editor_revision == current
    assert 'id="keepass-editor"' in editor_page
    assert all(f'value="keepass:{action}"' in editor_page for action in ("update", "auth", "password"))
    stale = post_keepass(browser, url, csrf, revision, "update", 409, name="interno", database=str(database),
                         executable="current", roots="APIs/Desatualizado", route=editor)
    assert stale["conflict"] and stale["errorCode"] == "stale_revision"
    assert 'id="keepass-editor"' in stale["markup"]
    assert credentials.read_text(encoding="utf-8") == original_config

    verified = post_keepass(browser, url, csrf, current, "test", name="interno")
    assert verified["fragments"] == []
    auth_fields = {}
    if os.name == "nt":
        default_target = config["profiles"]["interno"]["auth"]["windows"]["target"]
        auth_fields["windows_target"] = default_target + "/fixture"
        denied = post_keepass(browser, url, csrf, current, "auth", 422,
                              name="interno", windows_target="fora-da-instância", route=editor)
        assert denied["errorCode"] == "invalid_auth"
    post_keepass(browser, url, csrf, current, "auth", name="interno", route=editor, **auth_fields)
    current, _ = read_keepass(browser, url, editor)
    post_keepass(browser, url, csrf, current, "password", name="interno", provider="current", password=PASSWORD, route=editor)
    current, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, current, "test", name="interno")
    new_database = root / "tmp/Outro cofre.kdbx"
    new_database.write_bytes(expected_content)
    saved = post_keepass(browser, url, csrf, current, "update", name="interno", database=str(new_database),
                         executable="current", roots="", route=editor)
    assert 'id="keepass-editor"' in saved["markup"]
    updated = tomllib.loads(credentials.read_text(encoding="utf-8"))
    platform = "windows" if os.name == "nt" else "linux"
    assert updated["profiles"]["interno"]["allowed_entry_roots"] == []
    assert Path(updated["vaults"]["interno"]["database"][platform]) == new_database
    assert updated["vaults"]["interno"]["cli_command"] == config["vaults"]["interno"]["cli_command"]

    current, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, current, "remove", 422, name="interno", confirm="")
    post_keepass(browser, url, csrf, current, "remove", name="interno", confirm="REMOVER")
    _, page = read_keepass(browser, url)
    assert 'value="keepass:remove"' not in page
    _, removed_editor = read_keepass(browser, url, editor)
    assert 'id="keepass-list"' in removed_editor and 'id="keepass-editor"' not in removed_editor
    assert database.read_bytes() == new_database.read_bytes() == expected_content
    sessions = list((root / ADMIN_SESSION_DIRECTORY).glob("sess_*"))
    assert sessions
    for session in sessions:
        assert_private(session.read_text(encoding="utf-8"))


def test_web_keepass_associates_external_vault_and_protects_orphan_recreation(keepass_panel) -> None:
    root, url, server = keepass_panel
    browser, _ = new_browser()
    csrf = csrf_from(sign_in(browser, url, server=server))
    unlock_keepass_settings(browser, url, csrf)
    existing_hash = hashlib.sha256(PASSWORD.encode()).digest()
    external = root / "tmp" / "Cofre da equipe.kdbx"
    external.write_bytes(existing_hash)
    revision, _ = read_keepass(browser, url)
    associate = {"name": "associado", "mode": "existing", "database": str(external), "executable": "native", "roots": ""}
    post_keepass(browser, url, csrf, revision, "create", 422, **associate, password=INVALID_PASSWORD)
    post_keepass(browser, url, csrf, revision, "create", **associate, password=PASSWORD)
    current, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, current, "test", name="associado")
    assert external.read_bytes() == existing_hash

    orphan = root / "configs/mcp/vaults/orfao.kdbx"
    local = {"name": "orfao", "executable": "native", "roots": "", "password": NEW_PASSWORD,
             "password_confirmation": NEW_PASSWORD}
    unavailable = root / "tmp/keepass-fixture/storage-unavailable"
    unavailable.touch()
    initial_local = local | {"mode": "local", "password": PASSWORD, "password_confirmation": PASSWORD}
    failed = post_keepass(browser, url, csrf, current, "create", 422, **initial_local)
    unavailable.unlink()
    assert failed["errorCode"] == "storage_failed" and orphan.read_bytes() == existing_hash
    credentials = tomllib.loads((root / "configs/mcp/credentials.toml").read_text(encoding="utf-8"))
    assert "orfao" not in credentials["profiles"]

    occupied = post_keepass(browser, url, csrf, current, "create", 409, mode="local", **local)
    assert occupied["errorCode"] == "local_exists" and orphan.read_bytes() == existing_hash
    current, page = read_keepass(browser, url)
    file_revision = re.search(r'name="file_revision"\s+value="([a-f0-9]{64})"', page)
    assert file_revision is not None
    recreate = {**local, "mode": "recreate", "file_revision": file_revision[1]}
    post_keepass(browser, url, csrf, current, "create", 422, **recreate, confirm="")
    orphan.write_bytes(existing_hash + b"mudanca concorrente")
    stale = post_keepass(browser, url, csrf, current, "create", 409, **recreate, confirm="RECRIAR")
    assert stale["errorCode"] == "stale_database" and orphan.read_bytes().endswith(b"mudanca concorrente")

    current, page = read_keepass(browser, url)
    file_revision = re.search(r'name="file_revision"\s+value="([a-f0-9]{64})"', page)
    assert file_revision is not None
    post_keepass(browser, url, csrf, current, "create", **(recreate | {"file_revision": file_revision[1]}), confirm="RECRIAR")
    assert orphan.read_bytes() == hashlib.sha256(NEW_PASSWORD.encode()).digest()
    current, _ = read_keepass(browser, url)
    post_keepass(browser, url, csrf, current, "test", name="orfao")
    assert external.read_bytes() == existing_hash

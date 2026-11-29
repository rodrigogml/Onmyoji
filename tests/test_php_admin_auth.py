from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def php(tmp_path):
    executable = shutil.which("php")
    if executable is None:
        pytest.skip("PHP CLI não disponível.")

    def run(code):
        result = subprocess.run(
            [executable, "-r", "require $argv[1]; $root = $argv[2]; " + code,
             str(ROOT / "webui/src/auth.php"), str(tmp_path)],
            check=True, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        return json.loads(result.stdout)

    return run


def test_account_is_published_once_when_two_setup_requests_overlap(tmp_path, php):
    code = """
    try {
        createWebAccount($root, 'operador', 'Senha longa de exemplo!');
        echo json_encode('created');
    } catch (RuntimeException $error) {
        echo json_encode($error->getMessage());
    }
    """
    with ThreadPoolExecutor(max_workers=2) as threads:
        outcomes = list(threads.map(php, [code, code]))
    assert sorted(outcomes) == ["A conta administrativa desta instância já foi criada.", "created"]
    state = (tmp_path / "configs/web-ui/admin-auth.json").read_text(encoding="utf-8")
    assert "Senha longa de exemplo!" not in state
    assert json.loads(state)["username"] == "operador"


@pytest.mark.parametrize("legacy", [True, False])
def test_account_file_is_ignored_by_git_in_new_and_existing_instances(tmp_path, php, legacy):
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git não disponível.")
    template = (ROOT / "shikigami-template/.gitignore").read_text(encoding="utf-8")
    if legacy:
        template = template.replace("/configs/web-ui/\n", "")
    (tmp_path / ".gitignore").write_text(template, encoding="utf-8")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    subprocess.run([git, "init", "-q"], cwd=tmp_path, env=environment, check=True, capture_output=True)
    php("createWebAccount($root, 'operador', 'Senha longa de exemplo!'); echo json_encode(readWebAccount($root));")
    ignored = subprocess.run(
        [git, "check-ignore", "--no-index", "configs/web-ui/admin-auth.json", "configs/web-ui/.gitignore"],
        cwd=tmp_path, env=environment, check=True, capture_output=True, text=True,
    )
    assert ignored.stdout.splitlines() == ["configs/web-ui/admin-auth.json", "configs/web-ui/.gitignore"]


def test_transport_namespaces_and_expiration_reject_replayed_tokens(php):
    result = php("""
    createWebAccount($root, 'operador', 'Senha longa de exemplo!');
    $selector = str_repeat('a', 32);
    $secret = str_repeat('b', 64);
    $state = webAuthRead($root);
    $state['tokens'][$selector] = [
        'digest' => hash('sha256', $secret), 'expires' => time() + 30, 'transport' => 'http',
    ];
    webAuthSave($root, $state);
    startWebSession($root, true);
    $secure = [
        'session' => session_name(), 'cookie' => webAuthCookieName($root, true, 'REMEMBER'),
        'secureFlag' => session_get_cookie_params()['secure'],
    ];
    $_COOKIE[$secure['cookie']] = $selector . '.' . $secret;
    $secureUser = currentWebUser($root, true);
    session_write_close();
    session_id('');
    startWebSession($root, false);
    $local = ['session' => session_name(), 'cookie' => webAuthCookieName($root, false, 'REMEMBER')];
    $_COOKIE[$local['cookie']] = $selector . '.' . $secret;
    $before = [session_id(), $_SESSION['csrf']];
    $localUser = currentWebUser($root, false);
    $regenerated = [$before[0] !== session_id(), $before[1] !== $_SESSION['csrf']];
    $state['tokens'][$selector]['expires'] = time() - 1;
    webAuthSave($root, $state);
    $expiredUser = currentWebUser($root, false);
    echo json_encode(compact('secure', 'local', 'secureUser', 'localUser', 'regenerated', 'expiredUser'));
    """)
    assert result["secure"]["session"] != result["local"]["session"]
    assert result["secure"]["cookie"] != result["local"]["cookie"]
    assert result["secure"]["secureFlag"]
    assert result["secureUser"] is None
    assert result["localUser"] == "operador"
    assert result["regenerated"] == [True, True]
    assert result["expiredUser"] is None


def test_login_rate_limit_is_per_client_and_password_suffix_is_verified(php):
    result = php("""
    $good = str_repeat('abcd', 20) . '-certa';
    $wrong = str_repeat('abcd', 20) . '-errada';
    createWebAccount($root, 'operador', $good);
    startWebSession($root, false);
    $attempts = [];
    for ($index = 0; $index < WEB_AUTH_ATTEMPT_LIMIT; $index++) {
        $attempts[] = loginWebAccount($root, false, 'operador', $wrong, false, '127.0.0.2');
    }
    $blocked = loginWebAccount($root, false, 'operador', $good, false, '127.0.0.2');
    $otherClient = loginWebAccount($root, false, 'operador', $good, false, '127.0.0.3');
    echo json_encode(compact('attempts', 'blocked', 'otherClient'));
    """)
    assert result["attempts"] == ["invalid"] * 4 + ["limited"]
    assert result["blocked"] == "limited"
    assert result["otherClient"] == "authenticated"

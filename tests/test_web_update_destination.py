from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


UPDATE = Path(__file__).resolve().parents[1] / "webui" / "src" / "update.php"


def git(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *arguments], capture_output=True, check=True, text=True, encoding="utf-8",
    )
    return result.stdout.strip()


def backend(root: Path, php_code: str):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI indisponível")
    script = 'require $argv[1]; $root = $argv[2]; try {' + php_code + (
        '} catch (RuntimeException $error) { echo json_encode(["error" => $error->getMessage()], JSON_THROW_ON_ERROR); }'
    )
    result = subprocess.run(
        [php, "-r", script, str(UPDATE), str(root)], cwd=root, capture_output=True,
        check=True, text=True, encoding="utf-8", timeout=20,
    )
    assert not result.stderr
    return json.loads(result.stdout)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "shikigami"
    root.mkdir()
    git(root, "init", "-b", "local")
    git(root, "config", "user.name", "Instalação de teste")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "profile.txt").write_text("initial", encoding="utf-8")
    git(root, "add", "profile.txt")
    git(root, "commit", "-m", "Base")
    return root


@pytest.mark.parametrize(
    ("upstream", "origin_push"),
    [
        ("https://github.com/Example/Project.git/", "git@github.com:example/project"),
        ("https://github.com/example/project.git", "ssh://git@ssh.github.com:443/Example/Project.git"),
        (None, "ssh://git@ssh.github.com:443/rodrigogml/Onmyoji.git"),
        ("https://github.com/Example/Project.git", "https://hidden-user:secret@www.github.com/%45xample/./Project.git"),
    ],
)
def test_refuses_effective_origin_that_identifies_the_upstream_across_transports(repository, upstream, origin_push):
    if upstream is not None:
        git(repository, "remote", "add", "upstream", upstream)
    git(repository, "remote", "add", "origin", "https://github.com/owner/shikigami.git")
    git(repository, "remote", "set-url", "--push", "origin", origin_push)

    result = backend(repository, 'echo json_encode(readUpdate($root), JSON_THROW_ON_ERROR);')

    assert "coincide com o upstream" in result["publishBlocked"]
    assert not result["publishRevision"]
    assert "secret" not in json.dumps(result)


def test_uses_effective_push_instead_of_and_refuses_multiple_push_urls(repository):
    git(repository, "remote", "add", "upstream", "https://github.com/owner/base.git")
    git(repository, "remote", "add", "origin", "https://publish.example.invalid/owner/private")
    git(repository, "config", "url.ssh://git@github.com/owner/base.git.pushInsteadOf", "https://publish.example.invalid/owner/private")
    resolved = 'echo json_encode(updateResolvePushDestination($root, "refs/heads/local"), JSON_THROW_ON_ERROR);'

    result = backend(repository, resolved)
    assert "coincide com o upstream" in result["error"]

    git(repository, "remote", "set-url", "--add", "--push", "origin", "git@github.com:owner/one.git")
    git(repository, "remote", "set-url", "--add", "--push", "origin", "git@github.com:owner/two.git")
    result = backend(repository, resolved)
    assert "único endereço" in result["error"]


def test_local_file_url_matches_relative_path_to_same_git_directory(repository):
    local_remote = repository.parent / "own remote.git"
    local_remote.mkdir()
    git(local_remote, "init", "--bare")
    git(repository, "remote", "add", "upstream", local_remote.as_uri())
    git(repository, "remote", "add", "origin", "https://github.com/owner/shikigami.git")
    git(repository, "remote", "set-url", "--push", "origin", "../own remote.git/")

    result = backend(repository, 'echo json_encode(readUpdate($root), JSON_THROW_ON_ERROR);')

    assert "coincide com o upstream" in result["publishBlocked"]


def test_does_not_rewrite_the_effective_destination_again_when_publishing(repository):
    origin = repository.parent / "Own repository.git"
    upstream = repository.parent / "upstream.git"
    for remote in (origin, upstream):
        remote.mkdir()
        git(remote, "init", "--bare")
    git(repository, "remote", "add", "upstream", upstream.as_posix())
    git(repository, "remote", "add", "origin", "temporary-origin-alias")
    git(repository, "config", f"url.{origin.as_posix()}.insteadOf", "temporary-origin-alias")
    git(repository, "config", "--add", f"url.{upstream.as_posix()}.insteadOf", origin.as_posix())
    git(repository, "config", "--add", f"url.{upstream.as_posix()}.pushInsteadOf", "onmyoji-publish-")
    git(repository, "config", "branch.local.remote", "origin")
    git(repository, "config", "branch.local.merge", "refs/heads/configured")
    git(repository, "config", "branch.local.pushRemote", "upstream")
    git(repository, "config", "remote.pushDefault", "upstream")
    git(repository, "config", "remote.origin.push", "refs/heads/local:refs/heads/wrong-ref")
    git(repository, "config", "remote.origin.mirror", "true")

    result = backend(repository, """
        $destination = updateResolvePushDestination($root, 'refs/heads/local');
        $oid = updateCommit($root, 'HEAD');
        $resolved = updateGit($root, updateOriginPushArguments($destination, $oid));
        echo json_encode(['code' => $resolved['code'], 'ref' => $destination['ref'], 'label' => $destination['label']]);
    """)

    assert result == {"code": 0, "ref": "refs/heads/configured", "label": "Own repository"}
    assert git(origin, "show-ref") == f"{git(repository, 'rev-parse', 'HEAD')} refs/heads/configured"
    assert git(upstream, "branch") == ""


def test_state_reports_origin_without_leaking_urls_and_revises_on_content_or_destination_change(repository):
    git(repository, "remote", "add", "origin", "https://secret-user:secret-password@example.invalid/team/shikigami.git")
    git(repository, "config", "branch.local.remote", "origin")
    git(repository, "config", "branch.local.merge", "refs/heads/publish")
    git(repository, "update-ref", "refs/remotes/origin/publish", "HEAD")
    git(repository, "commit", "--allow-empty", "-m", "Local")
    (repository / "profile.txt").write_text("pending", encoding="utf-8")
    render = 'echo json_encode(readUpdate($root), JSON_THROW_ON_ERROR);'

    before = backend(repository, render)
    assert before["originRemote"] == "team/shikigami"
    assert before["originBranch"] == "publish"
    assert before["publishRevision"] and "secret-password" not in json.dumps(before)

    (repository / "profile.txt").write_text("pending modification", encoding="utf-8")
    unstaged = backend(repository, render)
    assert unstaged["publishRevision"] != before["publishRevision"]

    git(repository, "add", "profile.txt")
    staged = backend(repository, render)
    assert staged["publishRevision"] != unstaged["publishRevision"]

    git(repository, "remote", "set-url", "--push", "origin", "ssh://git@example.invalid:2222/team/shikigami.git")
    changed = backend(repository, render)
    assert changed["publishRevision"] != staged["publishRevision"]


def test_push_disables_http_redirects_even_when_enabled_for_the_destination(repository):
    address = "https://git@example.invalid/owner/shikigami.git"
    git(repository, "remote", "add", "origin", address)
    git(repository, "config", f"http.{address}.followRedirects", "true")
    assert git(repository, "-c", "http.followRedirects=false", "config", "--get-urlmatch", "http.followRedirects", address) == "true"

    result = backend(repository, """
        $destination = updateResolvePushDestination($root, 'refs/heads/local');
        $arguments = updateOriginPushArguments($destination, updateCommit($root, 'HEAD'));
        $settings = array_slice($arguments, 0, array_search('push', $arguments, true));
        $effective = updateGit($root, [...$settings, 'config', '--get-urlmatch', 'http.followRedirects', $destination['url']]);
        echo json_encode(['code' => $effective['code'], 'setting' => trim($effective['stdout'])]);
    """)

    assert result == {"code": 0, "setting": "false"}


def test_origin_metadata_remains_available_if_git_index_cannot_be_read(repository):
    git(repository, "remote", "add", "origin", "git@github.com:owner/private.git")
    (repository / ".git" / "index").write_bytes(b"invalid git index")

    state = backend(repository, 'echo json_encode(readUpdate($root), JSON_THROW_ON_ERROR);')

    assert state["originRemote"] == "owner/private"
    assert state["originBranch"] == "local"
    assert state["localChangesUnavailable"]
    assert not state["publishRevision"]
    assert "no Git" in state["publishBlocked"]
    assert "invalid git index" not in state["publishBlocked"]


@pytest.mark.parametrize("valid_record", [True, False])
def test_obsolete_publication_does_not_block_a_new_revision_but_malformed_record_does(repository, valid_record):
    git(repository, "remote", "add", "origin", "git@github.com:owner/private.git")
    (repository / ".git" / "info" / "exclude").write_text("/state/\n", encoding="utf-8")
    journal = repository / "state" / "web-ui" / "pending-publish.json"
    journal.parent.mkdir(parents=True)
    record = {
        "version": 1,
        "id": "a" * 32,
        "branch": "refs/heads/local",
        "ref": "refs/heads/local",
        "before": git(repository, "rev-parse", "HEAD"),
        "head": ("0" if valid_record else "z") * 40,
        "fingerprint": "a" * 64,
        "snapshot": "b" * 64,
    }
    journal.write_text(json.dumps(record), encoding="utf-8")
    (repository / "profile.txt").write_text("nova configuração", encoding="utf-8")

    state = backend(repository, 'echo json_encode(readUpdate($root), JSON_THROW_ON_ERROR);')

    assert state["originRemote"] == "owner/private"
    assert "pendingPublish" not in state
    assert bool(state["publishRevision"]) is valid_record
    if not valid_record:
        assert "publicação anterior" in state["publishBlocked"]

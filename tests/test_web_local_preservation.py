from __future__ import annotations

import json

import pytest

from tests.test_web_update_destination import backend, git, repository


REVIEW = '$branch = updateBranch($root); $head = updateCommit($root, "HEAD");'
SNAPSHOT = REVIEW + '$revision = updateLocalRevision($branch, $head, updateLocalSnapshot($root));'


def ignore_local_state(root):
    (root / ".gitignore").write_text("/tmp/\n/state/\n/configs/\n", encoding="utf-8")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "Ignora o estado local")


def make_changes(root):
    (root / "profile.txt").write_text("fica no índice", encoding="utf-8")
    git(root, "add", "profile.txt")
    (root / "profile.txt").write_text("inclui a cópia de trabalho", encoding="utf-8")
    (root / "draft.txt").write_text("rascunho novo", encoding="utf-8")


def test_preserving_with_a_local_commit_requires_no_remote(repository):
    ignore_local_state(repository)
    before = git(repository, "rev-parse", "HEAD")
    make_changes(repository)
    result = backend(repository, SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "commit"));')

    assert result["status"] == "committed"
    assert git(repository, "rev-parse", "HEAD^") == before
    assert git(repository, "show", "HEAD:profile.txt") == "inclui a cópia de trabalho"
    assert git(repository, "show", "HEAD:draft.txt") == "rascunho novo"
    assert not git(repository, "remote")
    assert not git(repository, "status", "--porcelain")


@pytest.mark.parametrize(("indexed_eol", "local_eol"), [(b"\r\n", b"\n"), (b"\n", b"\r\n")])
def test_update_repairs_toml_line_ending_metadata_before_merge(repository, tmp_path, indexed_eol, local_eol):
    """O upstream pode alterar o mesmo TOML sem um commit de preservação local."""
    ignore_local_state(repository)
    git(repository, "config", "core.autocrlf", "true")
    attributes = repository / ".gitattributes"
    attributes.write_bytes(b"*.toml text eol=lf\n")
    settings = repository / "settings.toml"
    settings.write_bytes(b"value = 1" + indexed_eol)
    git(repository, "add", ".gitattributes", settings.name)
    git(repository, "commit", "-m", "Configuração TOML")
    start = git(repository, "rev-parse", "HEAD")
    git(repository, "switch", "-c", "base-update")
    settings.write_bytes(b"value = 200\n")
    git(repository, "commit", "-am", "Upstream altera o mesmo TOML")
    target = git(repository, "rev-parse", "HEAD")
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "--bare")
    git(repository, "remote", "add", "upstream", upstream.as_posix())
    git(repository, "push", "upstream", "HEAD:refs/heads/main")
    git(repository, "switch", "local")
    settings.write_bytes(b"value = 1" + indexed_eol)
    git(repository, "add", "--", settings.name)
    settings.write_bytes(b"value = 1" + local_eol)
    index = repository / ".git" / "index"
    before_preview = index.read_bytes()

    preview = backend(repository, 'echo json_encode(readUpdate($root));')

    assert preview["localChanges"] == []
    assert preview["localRevision"] == ""
    assert preview["revision"]
    assert index.read_bytes() == before_preview
    assert settings.read_bytes() == b"value = 1" + local_eol

    result = backend(repository, 'echo json_encode(applyUpdate($root, ' + json.dumps(preview["revision"]) + '));')
    assert result == "Upstream integrado. Shikigami atualizado."
    assert git(repository, "rev-parse", "HEAD") == target
    assert git(repository, "rev-parse", "HEAD^") == start
    assert git(repository, "--no-optional-locks", "status", "--porcelain") == ""
    assert git(repository, "stash", "list") == ""
    assert settings.read_bytes() == b"value = 200\n"


def test_local_review_preserves_staged_toml_when_worktree_matches_head(repository):
    """Uma edição preparada conserva sua versão mesmo se a cópia local voltar ao HEAD."""
    ignore_local_state(repository)
    git(repository, "config", "core.autocrlf", "true")
    file = repository / "settings.toml"
    file.write_bytes(b"value = 1\n")
    git(repository, "add", "--", file.name)
    git(repository, "commit", "-m", "Configuração TOML")
    file.write_bytes(b"value = 20\n")
    git(repository, "add", "--", file.name)
    file.write_bytes(b"value = 1\r\n")

    state = backend(repository, 'echo json_encode(readUpdate($root));')

    assert [(entry["path"], entry["staged"], entry["unstaged"]) for entry in state["localChanges"]] == [
        (file.name, "M", "M"),
    ]
    assert state["localRevision"]
    result = backend(
        repository,
        SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "commit"));',
    )
    assert "error" in result
    assert git(repository, "show", ":" + file.name) == "value = 20"
    assert file.read_bytes() == b"value = 1\r\n"
    assert git(repository, "stash", "list") == ""


def test_preserved_stash_restores_index_and_worktree_after_separate_merge(repository):
    ignore_local_state(repository)
    git(repository, "switch", "-c", "base-update")
    (repository / "version.txt").write_text("nova versão", encoding="utf-8")
    git(repository, "add", "version.txt")
    git(repository, "commit", "-m", "Atualização")
    target = git(repository, "rev-parse", "HEAD")
    git(repository, "switch", "local")
    before = git(repository, "rev-parse", "HEAD")
    make_changes(repository)

    result = backend(repository, SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "stash"));')
    assert result["status"] == "stashed"
    assert git(repository, "rev-parse", "HEAD") == before
    assert not git(repository, "status", "--porcelain")
    journal = backend(repository, 'echo json_encode(updatePreparedLocalStash($root, updateReadLocalJournal($root)));')
    assert journal["phase"] == "prepared"
    assert git(repository, "rev-parse", "refs/onmyoji/update-backups/" + journal["id"]) == journal["stash"]

    assert backend(
        repository,
        f'updateUsePreparedLocalStash($root, updateReadLocalJournal($root), "{target}"); echo json_encode(updateReadLocalJournal($root));',
    )["phase"] == "saved"
    git(repository, "merge", "--ff-only", target)
    outcome = backend(repository, 'echo json_encode(updateFinishLocalPreservation($root, "Atualizado."));')
    assert "Alterações locais restauradas." in outcome
    assert git(repository, "show", ":profile.txt") == "fica no índice"
    assert (repository / "profile.txt").read_text(encoding="utf-8") == "inclui a cópia de trabalho"
    assert (repository / "draft.txt").read_text(encoding="utf-8") == "rascunho novo"
    assert not git(repository, "stash", "list")


def test_new_changes_can_be_preserved_without_discarding_an_existing_stash(repository):
    ignore_local_state(repository)
    make_changes(repository)
    backend(repository, SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "stash"));')
    first = backend(repository, 'echo json_encode(updateReadLocalJournal($root));')
    (repository / "second.txt").write_text("segundo conjunto", encoding="utf-8")
    description = backend(
        repository,
        'echo json_encode(updateDescribeLocalRecovery($root, updateReadLocalJournal($root), false));',
    )
    assert not description["canRestore"] and description["canKeep"]
    assert backend(repository, 'echo json_encode(updatePreparedLocalStash($root, updateReadLocalJournal($root)));') is None
    backend(repository, 'echo json_encode(keepLocalUpdateBackup($root, ' + json.dumps(description["revision"]) + '));')

    assert backend(repository, SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "stash"));')["status"] == "stashed"
    assert git(repository, "rev-parse", "refs/onmyoji/update-backups/" + first["id"]) == first["stash"]
    assert git(repository, "show", first["stash"] + "^3:draft.txt") == "rascunho novo"
    assert git(repository, "show", "refs/stash^3:second.txt") == "segundo conjunto"


def test_stashing_the_gitignore_keeps_legacy_listener_tls_out_of_local_recovery(repository):
    ignore = repository / ".gitignore"
    original = "/tmp/\n/state/\n"
    ignore.write_text(original, encoding="utf-8")
    git(repository, "add", ".gitignore")
    git(repository, "commit", "-m", "Exclusões de uma instalação anterior")
    tls_roots = [f"configs/daemon/services/{service}/tls" for service in ("mini-apps", "callbacks")]
    keys = [f"{directory}/ca-key.pem" for directory in tls_roots]
    for key in keys:
        path = repository / key
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fixture de chave local")
    updated = original + "".join(f"/{directory}/\n" for directory in tls_roots)
    ignore.write_text(updated, encoding="utf-8")
    (repository / "draft.txt").write_text("configuração local", encoding="utf-8")

    outcome = backend(repository, SNAPSHOT + 'echo json_encode(preserveLocalUpdate($root, $revision, "stash"));')

    assert outcome["status"] == "stashed"
    assert ignore.read_text(encoding="utf-8") == original
    assert not git(repository, "ls-tree", "-r", "refs/stash^3", "--", *keys)
    assert backend(repository, 'echo json_encode(updatePreparedLocalStash($root, updateReadLocalJournal($root)));')["phase"] == "prepared"
    restored = backend(repository, 'echo json_encode(updateFinishLocalPreservation($root, "Atualizado."));')
    assert "Alterações locais restauradas." in restored
    assert ignore.read_text(encoding="utf-8") == updated
    assert all((repository / key).read_bytes() == b"fixture de chave local" for key in keys)


def test_preservation_rejects_changed_snapshot_and_pending_merge(repository):
    ignore_local_state(repository)
    before = git(repository, "rev-parse", "HEAD")
    make_changes(repository)
    reviewed = backend(repository, SNAPSHOT + 'echo json_encode($revision);')
    (repository / "draft.txt").write_text("edição concorrente", encoding="utf-8")
    stale = backend(repository, f'echo json_encode(preserveLocalUpdate($root, "{reviewed}", "stash"));')
    assert "revisão local mudou" in stale["error"]

    queued = backend(
        repository,
        SNAPSHOT + 'updateWriteJob($root, ["status" => "queued", "created" => time(), "id" => str_repeat("a", 32), "message" => ""]);'
        + 'echo json_encode(preserveLocalUpdate($root, $revision, "commit"));',
    )
    assert "atualização em andamento" in queued["error"]
    assert git(repository, "rev-parse", "HEAD") == before
    assert git(repository, "show", ":profile.txt") == "fica no índice"
    assert (repository / "draft.txt").read_text(encoding="utf-8") == "edição concorrente"
    assert not git(repository, "stash", "list")


def test_interrupted_cleanup_does_not_reapply_changes_already_committed(repository):
    ignore_local_state(repository)
    make_changes(repository)
    tree = backend(repository, REVIEW + 'echo json_encode(updateBuildLocalCommitTree($root, $head, false));')
    backup = backend(
        repository, REVIEW + '$snapshot = updateLocalSnapshot($root);'
        + 'echo json_encode(updateSaveLocalBackup($root, $branch, $head, $head, $snapshot["revision"]));',
    )
    commit = git(repository, "commit-tree", tree, "-p", backup["before"], "-m", "Alterações locais")
    backend(
        repository, '$state = updateReadLocalJournal($root);'
        + f'$state["phase"] = "committing"; $state["commitHead"] = "{commit}";'
        + 'updateWriteLocalJournal($root, $state); echo json_encode(true);',
    )
    git(repository, "merge", "--ff-only", commit)
    (repository / "profile.txt").write_text("alteração após o commit", encoding="utf-8")
    description = backend(
        repository,
        'echo json_encode(updateDescribeLocalRecovery($root, updateReadLocalJournal($root), false));',
    )
    assert description["canRestore"]
    result = backend(repository, 'echo json_encode(resumeLocalUpdate($root, ' + json.dumps(description["revision"]) + '));')
    assert "commit local foi concluído" in result
    assert backend(repository, 'echo json_encode(updateReadLocalJournal($root));') is None
    assert git(repository, "rev-parse", "HEAD") == commit
    assert git(repository, "status", "--porcelain") == "M profile.txt"
    assert (repository / "profile.txt").read_text(encoding="utf-8") == "alteração após o commit"
    assert not git(repository, "stash", "list")

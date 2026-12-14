from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from onmyoji_daemon.gitignore_policy import (
    BEGIN, END, GitignorePolicyError, prepare_gitignore_update, read_gitignore_template,
    synchronize_gitignore, validate_gitignore,
)


PROJECT = Path(__file__).resolve().parents[1]
TEMPLATE = "shikigami-template/.gitignore"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout


def policy(*rules):
    return b"\n".join((BEGIN, *rules, END)) + b"\n"


@pytest.fixture
def repository(tmp_path):
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.name", "Teste")
    git(tmp_path, "config", "user.email", "teste@example.test")
    return tmp_path


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_preserves_local_bytes_and_moves_the_managed_block_to_the_end(tmp_path):
    original = b"# Nota local \xe7\r\n!/state/\r\n"
    target = write(tmp_path, ".gitignore", original)
    template = write(tmp_path, TEMPLATE, policy(b"/state/"))
    assert synchronize_gitignore(tmp_path)
    assert target.read_bytes() == original + policy(b"/state/").replace(b"\n", b"\r\n")
    assert not synchronize_gitignore(tmp_path)

    with target.open("ab") as output:
        output.write(b"!/state/\r\n/registro-local/\r\n")
    template.write_bytes(policy(b"/state/", b"/archived_sessions/"))
    assert synchronize_gitignore(tmp_path)
    assert target.read_bytes() == (
        original + b"!/state/\r\n/registro-local/\r\n"
        + policy(b"/state/", b"/archived_sessions/").replace(b"\n", b"\r\n")
    )
    assert {path.name for path in (tmp_path / "tmp").iterdir()} == {"gitignore-policy.lock"}


def test_missing_or_legacy_source_does_not_create_local_file(tmp_path):
    assert not synchronize_gitignore(tmp_path)
    assert not synchronize_gitignore(tmp_path, template=b"/state/\n")
    assert not (tmp_path / ".gitignore").exists()
    assert synchronize_gitignore(tmp_path, template=policy(b"/state/"))
    assert (tmp_path / ".gitignore").read_bytes() == policy(b"/state/")


@pytest.mark.parametrize("invalid", [BEGIN, END + b"\n" + BEGIN, b" " + BEGIN + b"\n" + END, policy(b"/state/") * 2])
def test_rejects_ambiguous_markers_without_writing(tmp_path, invalid):
    original = "# Regra da instância\n".encode("utf-8")
    target = write(tmp_path, ".gitignore", original)
    with pytest.raises(GitignorePolicyError):
        synchronize_gitignore(tmp_path, template=invalid)
    assert target.read_bytes() == original

    target.write_bytes(invalid)
    with pytest.raises(GitignorePolicyError):
        synchronize_gitignore(tmp_path, template=policy(b"/state/"))
    assert target.read_bytes() == invalid
    assert not (tmp_path / "tmp").exists()


def test_cancellation_reverts_only_the_bytes_it_wrote(tmp_path):
    original = b"# sem quebra final"
    target = write(tmp_path, ".gitignore", original)
    update = prepare_gitignore_update(tmp_path, template=policy(b"/state/"))
    update.apply()
    assert update.revert()
    assert target.read_bytes() == original

    update.apply()
    target.write_bytes(b"# outra edicao\n")
    assert not update.revert()
    assert target.read_bytes() == b"# outra edicao\n"
    with pytest.raises(GitignorePolicyError, match="mudou"):
        update.apply()


def test_reads_only_the_template_in_the_selected_commit(repository):
    target = write(repository, TEMPLATE, policy(b"/state/"))
    git(repository, "add", TEMPLATE)
    git(repository, "commit", "-m", "Versão publicada")
    revision = git(repository, "rev-parse", "HEAD").decode("ascii").strip()
    target.write_bytes(policy(b"/alteracao-local/"))
    assert read_gitignore_template(repository, revision) == policy(b"/state/")
    with pytest.raises(GitignorePolicyError, match="revisão"):
        read_gitignore_template(repository, "HEAD")
    git(repository, "rm", "-f", TEMPLATE)
    git(repository, "commit", "-m", "Remove o template")
    revision = git(repository, "rev-parse", "HEAD").decode("ascii").strip()
    assert read_gitignore_template(repository, revision) is None


def test_validates_git_index_and_current_template_without_reading_or_listing_secrets(repository):
    official = (PROJECT / TEMPLATE).read_bytes()
    target = write(repository, TEMPLATE, official)
    write(repository, ".gitignore", official)
    marker = "state/.gitkeep"
    write(repository, marker, b"")
    verify_before = (repository / ".gitignore").read_bytes()
    git(repository, "add", "-f", marker)
    assert validate_gitignore(repository) == ()

    secret_name = "configs/mcp/secrets/nome-sensivel.json"
    write(repository, secret_name, b"conteudo-confidencial")
    git(repository, "add", "-f", secret_name)
    findings = validate_gitignore(repository)
    assert len(findings) == 1 and "1 arquivo" in findings[0]
    assert all(secret_name not in detail and "conteudo-confidencial" not in detail for detail in findings)

    target.write_bytes(
        official.replace(END, b"/futuro-runtime/\n" + END)
    )
    findings = validate_gitignore(repository)
    assert any("desatualizado" in detail for detail in findings)
    assert (repository / ".gitignore").read_bytes() == verify_before
    assert not (repository / "tmp").exists()


def test_validates_effective_ignore_even_for_already_tracked_paths(repository):
    write(repository, ".gitignore", b"/tmp/\n")
    write(repository, "archived_sessions/test.jsonl", b"")
    git(repository, "add", "archived_sessions/test.jsonl")
    findings = validate_gitignore(repository)
    assert any("archived_sessions/" in detail for detail in findings)
    assert any("1 arquivo" in detail for detail in findings)


def test_ignores_directories_without_a_local_git_repository(tmp_path):
    assert validate_gitignore(tmp_path) == ()


def test_synchronized_rules_exclude_legacy_task_dispatches(repository):
    template = (PROJECT / TEMPLATE).read_bytes()
    write(repository, ".gitignore", b"!/configs/\n!/configs/**\n")
    schedule_dir = "configs/daemon/services/task-scheduler/schedules"
    legacy = f"{schedule_dir}/onmyoji-tasks-{'a' * 32}.toml"
    email = f"{schedule_dir}/onmyoji-email-akuma.toml"
    manual = f"{schedule_dir}/relatorio.toml"
    for path in (legacy, email, manual):
        write(repository, path, b"test")

    assert synchronize_gitignore(repository, template=template)
    assert git(repository, "check-ignore", "--", legacy, email, manual).decode().splitlines() == [legacy]
    git(repository, "add", "--", schedule_dir)
    assert git(repository, "ls-files", "--", schedule_dir).decode().splitlines() == [email, manual]


def test_only_mini_app_sources_enter_git(repository):
    template = (PROJECT / TEMPLATE).read_bytes()
    write(repository, TEMPLATE, template)
    write(repository, ".gitignore", template)
    source = "shikigami-miniapps/painel"
    write(repository, f"{source}/miniapp.toml", b'kind = "static"')
    write(repository, f"{source}/app/public/index.html", b"<main>Painel</main>")
    write(repository, f"{source}/data/app.sqlite3", b"test")
    write(repository, f"{source}/tmp/preview.html", b"test")
    write(repository, f"{source}/state/backups/pending.json", b"test")
    write(repository, "shikigami-miniapps/.state/tls/ca-key.pem", b"test")
    write(repository, "shikigami-miniapps/.tmp/uploads/file.txt", b"test")
    git(repository, "add", "--", "shikigami-miniapps")
    tracked = git(repository, "ls-files", "--", "shikigami-miniapps").decode().splitlines()
    assert tracked == [f"{source}/app/public/index.html", f"{source}/miniapp.toml"]
    assert validate_gitignore(repository) == ()

    git(repository, "add", "-f", f"{source}/data/app.sqlite3", f"{source}/state/backups/pending.json",
        "shikigami-miniapps/.state/tls/ca-key.pem", "shikigami-miniapps/.tmp/uploads/file.txt")
    findings = validate_gitignore(repository)
    assert len(findings) == 1 and "4 arquivo" in findings[0]

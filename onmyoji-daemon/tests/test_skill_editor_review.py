"""Revisões no painel ficam vinculadas aos arquivos de uma skill registrada."""
import json
from pathlib import Path

import pytest

from onmyoji_daemon.skill_editor import SkillEditorError, dispatch


@pytest.fixture
def editors(tmp_path: Path):
    root = tmp_path / "instance"
    workspace = tmp_path / "workspace"
    folder = root / "shikigami-skills" / "workflow"
    folder.mkdir(parents=True)
    workspace.mkdir()
    settings = root / "configs"
    (settings / "shikigami").mkdir(parents=True)
    (settings / "onmyoji-system.toml").write_text(
        f"[codex]\nproject_directory = {json.dumps(workspace.as_posix())}\n", encoding="utf-8",
    )
    (settings / "shikigami" / "skills.toml").write_text(
        'schema_version = 1\n[skills.workflow]\nenabled = false\nmode = "managed_copy"\n',
        encoding="utf-8",
    )
    original = folder / "SKILL.md"
    original.write_bytes("Primeiro\r\nPonte\r\nÚltimo\r\n".encode())
    proposal = folder / "SKILL-2026-12-05.proposed.md"
    proposal.write_bytes("Primeiro editado\nPonte\nÚltimo editado\n".encode())

    def action(name: str, **inputs):
        return dispatch(root, "review-" + name, {
            "skill": "workflow", "path": original.name, "proposal": proposal.name, **inputs,
        })

    return original, proposal, action


def test_partial_review_resumes_draft_reverses_choices_and_removes_only_selected_proposal(editors):
    original, proposal, action = editors
    alternative = proposal.with_name("SKILL-2026-12-04.proposed.md")
    alternative.write_text("Outra proposta", encoding="utf-8")
    review = action("open")
    first, second = [chunk["id"] for chunk in review["chunks"]]
    draft = action("save", reviewId=review["review_id"], revision=review["revision"],
                   decisions={first: "accepted", second: "rejected"})
    assert action("open") == draft
    reversed_draft = action("save", reviewId=draft["review_id"], revision=draft["revision"],
                            decisions={first: "rejected", second: "accepted"})
    assert reversed_draft["result"] == "Primeiro\nPonte\nÚltimo editado\n"
    preview = action("preview", reviewId=draft["review_id"], revision=reversed_draft["revision"])
    assert preview["result_hash"] == reversed_draft["result_hash"]
    assert [chunk["original_start"] for chunk in preview["chunks"]] == [3]
    assert original.read_bytes() == "Primeiro\r\nPonte\r\nÚltimo\r\n".encode()
    with pytest.raises(SkillEditorError, match="Confirme") as raised:
        action("apply", reviewId=draft["review_id"], revision=reversed_draft["revision"],
               resultHash=reversed_draft["result_hash"])
    assert raised.value.code == "invalid_input"

    receipt = action("apply", reviewId=draft["review_id"], revision=reversed_draft["revision"],
                     resultHash=reversed_draft["result_hash"], confirmed=True)
    assert receipt["receipt"] == {"approval": "partial", "proposed_removed": True}
    assert original.read_bytes() == "Primeiro\r\nPonte\r\nÚltimo editado\r\n".encode()
    assert not proposal.exists()
    assert alternative.read_text(encoding="utf-8") == "Outra proposta"


def test_replaced_proposal_preserves_review_draft_and_requires_restart(editors):
    original, proposal, action = editors
    review = action("open")
    draft = action("save", reviewId=review["review_id"], revision=0,
                   decisions={chunk["id"]: "accepted" for chunk in review["chunks"]}, manualResult="Meu rascunho\n")
    proposal.write_text("Nova proposta\n", encoding="utf-8")
    conflict = action("status", reviewId=review["review_id"])
    assert conflict["status"] == "conflict"
    assert conflict["result"] == "Meu rascunho\n"
    with pytest.raises(SkillEditorError) as raised:
        action("apply", reviewId=draft["review_id"], revision=draft["revision"],
               resultHash=draft["result_hash"], confirmed=True)
    assert raised.value.details["reviewError"] == "source_conflict"
    fresh = action("open", restart=True, reviewId=review["review_id"])
    assert fresh["review_id"] != review["review_id"]
    assert fresh["proposed"] == "Nova proposta\n"
    assert original.read_bytes() == "Primeiro\r\nPonte\r\nÚltimo\r\n".encode()


def test_discard_preserves_original_and_retries_failed_cleanup(editors, monkeypatch):
    original, proposal, action = editors
    review = action("open")
    original_stat = original.stat()
    unlink = Path.unlink

    def refuse_proposal(path, *args, **kwargs):
        if path == proposal:
            raise PermissionError("locked for testing")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse_proposal)
        outcome = action("discard", reviewId=review["review_id"], revision=0, confirmed=True)
    assert outcome["receipt"]["disposition"] == "discarded"
    assert not outcome["receipt"]["proposed_removed"]
    assert proposal.is_file()

    cleaned = action("cleanup", reviewId=review["review_id"], confirmed=True)
    assert cleaned["receipt"]["proposed_removed"]
    assert not proposal.exists()
    assert original.stat().st_ino == original_stat.st_ino
    assert original.stat().st_mtime_ns == original_stat.st_mtime_ns


def test_review_id_cannot_be_reused_for_another_pair_or_nonmatching_proposal(editors):
    original, proposal, action = editors
    review = action("open")
    other = proposal.with_name("Outra-2026-12-05.proposed.md")
    other.write_bytes(b"Proposta sem original")
    with pytest.raises(SkillEditorError) as raised:
        action("open", proposal=other.name)
    assert raised.value.code == "not_found"
    with pytest.raises(SkillEditorError) as raised:
        action("status", proposal=other.name, reviewId=review["review_id"])
    assert raised.value.code == "stale_revision"
    with pytest.raises(SkillEditorError) as raised:
        action("open", proposal=f"../{proposal.name}")
    assert raised.value.code == "unsafe_path"
    assert original.is_file() and proposal.is_file()


def test_cleanup_preserves_proposal_created_at_same_path_after_application(editors, monkeypatch):
    original, proposal, action = editors
    review = action("open")
    draft = action("save", reviewId=review["review_id"], revision=0,
                   decisions={chunk["id"]: "accepted" for chunk in review["chunks"]})
    unlink = Path.unlink

    def refuse_proposal(path, *args, **kwargs):
        if path == proposal:
            raise PermissionError("locked for testing")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse_proposal)
        result = action("apply", reviewId=review["review_id"], revision=draft["revision"],
                        resultHash=draft["result_hash"], confirmed=True)
    assert not result["receipt"]["proposed_removed"]
    proposal.write_bytes(b"Outra proposta feita depois")

    receipt = action("cleanup", reviewId=review["review_id"], confirmed=True)["receipt"]
    assert receipt["cleanup_code"] == "proposal_changed"
    assert not receipt["proposed_removed"]
    assert proposal.read_bytes() == b"Outra proposta feita depois"
    assert original.read_bytes() == "Primeiro editado\r\nPonte\r\nÚltimo editado\r\n".encode()

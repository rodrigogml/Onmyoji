"""Revisões no painel ficam vinculadas aos arquivos de uma skill registrada."""
import hashlib
import json
from pathlib import Path

import pytest

from onmyoji_daemon.file_review import FileReviewService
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


def test_new_review_keeps_indexes_in_state_and_content_in_workspace(editors):
    original, proposal, action = editors
    root = original.parents[2]
    workspace = root.parent / "workspace"
    review = action("open")
    review_id = review["review_id"]
    first, second = [chunk["id"] for chunk in review["chunks"]]
    draft = action("save", reviewId=review_id, revision=review["revision"],
                   decisions={first: "accepted", second: "rejected"})

    indexes = root / "state" / "shikigami" / "skill-editor-reviews"
    snapshot = workspace / "file-reviews" / review_id
    assert indexes.is_dir()
    pairs = list(indexes.glob("pair-*.json"))
    assert len(pairs) == 1
    pair = pairs[0]
    registry = indexes / f"{review_id}.json"
    assert set(indexes.iterdir()) == {registry, pair}
    assert json.loads(registry.read_text(encoding="utf-8")) == {"directory": str(snapshot.resolve())}
    assert json.loads(pair.read_text(encoding="utf-8")) == {"review_id": review_id}
    assert (snapshot / "original.bin").read_bytes() == original.read_bytes()
    assert (snapshot / "proposed.bin").read_bytes() == proposal.read_bytes()
    stored = json.loads((snapshot / "review.json").read_text(encoding="utf-8"))
    assert stored["result"] == draft["result"]
    assert stored["revision"] == draft["revision"]
    assert not (root / "configs" / "shikigami" / "skill-editor-reviews").exists()


def test_legacy_review_resumes_with_same_draft_after_indexes_move_to_state(editors):
    original, proposal, action = editors
    root = original.parents[2]
    workspace = root.parent / "workspace"
    legacy = root / "configs" / "shikigami" / "skill-editor-reviews"
    service = FileReviewService(root, workspace, legacy)
    review = service.create(str(original), str(proposal))
    review_id = review["review_id"]
    first, second = [chunk["id"] for chunk in review["chunks"]]
    decisions = {first: "accepted", second: "rejected"}
    saved = service.decision_draft(review_id, review["revision"], decisions, "Meu rascunho legado\n")
    binding = json.dumps([str(workspace.resolve()), "workflow", str(original.resolve()), str(proposal.resolve())])
    pair = legacy / f"pair-{hashlib.sha256(binding.encode()).hexdigest()}.json"
    pair.write_text(json.dumps({"review_id": review_id}), encoding="utf-8")
    legacy_indexes = {path.name: path.read_bytes() for path in legacy.iterdir()}
    snapshot = workspace / "file-reviews" / review_id
    legacy_content = {path.name: path.read_bytes() for path in snapshot.iterdir()}

    resumed = action("open")

    assert resumed["review_id"] == review_id
    assert resumed["revision"] == saved["revision"]
    assert resumed["result_hash"] == saved["result_hash"]
    assert resumed["result"] == "Meu rascunho legado\n"
    assert {chunk["id"]: chunk["decision"] for chunk in resumed["chunks"]} == decisions
    assert action("status", reviewId=review_id) == resumed
    assert not legacy.exists()
    migrated = root / "state" / "shikigami" / "skill-editor-reviews"
    assert {path.name: path.read_bytes() for path in migrated.iterdir()} == legacy_indexes
    assert {path.name: path.read_bytes() for path in snapshot.iterdir()} == legacy_content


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


def test_checkpoint_keeps_the_proposal_and_finalizes_the_saved_result_without_replacing_it(editors, monkeypatch):
    original, proposal, action = editors
    proposed_bytes = proposal.read_bytes()
    review = action("open")
    review_id = review["review_id"]
    first, second = [chunk["id"] for chunk in review["chunks"]]
    draft = action("save", reviewId=review_id, revision=review["revision"],
                   decisions={first: "accepted", second: "pending"})
    inputs = {"reviewId": review_id, "revision": draft["revision"], "resultHash": draft["result_hash"], "confirmed": True}

    saved = action("apply", **inputs, finalize=False)
    assert saved["status"] == "editing"
    assert saved["revision"] == draft["revision"] + 1
    assert saved["saved_result_hash"] == draft["result_hash"]
    assert saved["pending"] == 1
    assert saved["receipt"] == {"approval": "partial", "proposed_removed": False, "disposition": "saved"}
    assert proposal.read_bytes() == proposed_bytes
    assert original.read_bytes() == "Primeiro editado\r\nPonte\r\nÚltimo\r\n".encode()
    assert action("open") == saved
    assert action("apply", **inputs, finalize=False) == saved

    preview = action("preview", reviewId=review_id, revision=saved["revision"])
    assert preview["original"] == saved["result"]
    assert preview["chunks"] == []
    inputs["revision"] = saved["revision"]
    with pytest.raises(SkillEditorError) as raised:
        action("apply", **inputs, finalize=True)
    assert raised.value.details["reviewError"] == "pending_decisions"
    assert proposal.read_bytes() == proposed_bytes

    resolved = action("save", reviewId=review_id, revision=saved["revision"],
                      decisions={first: "accepted", second: "rejected"})
    inputs["revision"] = resolved["revision"]

    def unexpected_replace(*_args):
        pytest.fail("Concluir um resultado já salvo não deve regravar o original.")

    monkeypatch.setattr(FileReviewService, "_replace_original", unexpected_replace)
    finished = action("apply", **inputs, finalize=True)
    assert finished["status"] == "applied"
    assert finished["receipt"] == {"approval": "partial", "proposed_removed": True}
    assert original.read_bytes() == "Primeiro editado\r\nPonte\r\nÚltimo\r\n".encode()
    assert not proposal.exists()


def test_checkpoint_allows_manual_changes_then_revises_the_effective_original(editors):
    original, proposal, action = editors
    review = action("open")
    review_id = review["review_id"]
    first, second = [chunk["id"] for chunk in review["chunks"]]
    manual = action("save", reviewId=review_id, revision=0,
                    decisions={first: "pending", second: "pending"}, manualResult="Edição manual\n")
    saved = action("apply", reviewId=review_id, revision=manual["revision"], resultHash=manual["result_hash"],
                   confirmed=True, finalize=False)
    assert saved["pending"] == 2
    assert original.read_bytes() == "Edição manual\r\n".encode()

    composed = action("save", reviewId=review_id, revision=saved["revision"],
                      decisions={first: "accepted", second: "accepted"})
    preview = action("preview", reviewId=review_id, revision=composed["revision"])
    assert preview["original"] == "Edição manual\n"
    assert preview["chunks"][0]["original_end"] == 2
    revised = action("apply", reviewId=review_id, revision=composed["revision"], resultHash=composed["result_hash"],
                     confirmed=True, finalize=False)
    assert revised["receipt"] == {"approval": "full", "proposed_removed": False, "disposition": "saved"}
    assert original.read_bytes() == "Primeiro editado\r\nPonte\r\nÚltimo editado\r\n".encode()
    assert proposal.is_file()
    assert action("preview", reviewId=review_id, revision=revised["revision"])["chunks"] == []


@pytest.mark.parametrize("changed_source", [0, 1], ids=["original", "proposal"])
def test_checkpoint_detects_external_changes_before_finalization(editors, changed_source):
    original, proposal, action = editors
    review = action("open")
    review_id = review["review_id"]
    draft = action("save", reviewId=review_id, revision=0,
                   decisions={chunk["id"]: "accepted" for chunk in review["chunks"]})
    saved = action("apply", reviewId=review_id, revision=draft["revision"], resultHash=draft["result_hash"],
                   confirmed=True, finalize=False)
    changed = (original, proposal)[changed_source]
    changed.write_bytes(b"Mudanca de outro editor")
    with pytest.raises(SkillEditorError) as raised:
        action("apply", reviewId=review_id, revision=saved["revision"], resultHash=saved["result_hash"],
               confirmed=True, finalize=True)
    assert raised.value.details["reviewError"] == "source_conflict"
    assert changed.read_bytes() == b"Mudanca de outro editor"
    assert proposal.is_file()


def test_checkpoint_recovers_when_persisting_its_receipt_was_interrupted(editors, monkeypatch):
    original, proposal, action = editors
    review = action("open")
    draft = action("save", reviewId=review["review_id"], revision=0,
                   decisions={chunk["id"]: "accepted" for chunk in review["chunks"]})
    inputs = {"reviewId": review["review_id"], "revision": draft["revision"], "resultHash": draft["result_hash"],
              "confirmed": True, "finalize": False}
    persist = FileReviewService._persist

    def interrupt_receipt(self, directory, data):
        if data.get("receipt", {}).get("disposition") == "saved":
            raise OSError("interrupted before receipt")
        return persist(self, directory, data)

    with monkeypatch.context() as patch:
        patch.setattr(FileReviewService, "_persist", interrupt_receipt)
        with pytest.raises(SkillEditorError) as raised:
            action("apply", **inputs)
        assert raised.value.code == "storage_failed"
    assert original.read_bytes() == "Primeiro editado\r\nPonte\r\nÚltimo editado\r\n".encode()
    recovered = action("status", reviewId=review["review_id"])
    assert recovered["status"] == "editing"
    assert recovered["receipt"]["disposition"] == "saved"
    assert recovered == action("apply", **inputs)
    assert proposal.is_file()

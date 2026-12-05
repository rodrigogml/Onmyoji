"""Revisa propostas selecionadas dentro de uma skill, pela sessão do painel."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .file_review import FileReviewError, FileReviewService, build_chunks
from .file_review.service import _decode, _no_links
from .setup_initial import load_system, workspace_directory
from .skill_editor import (
    _MARKDOWN, SkillEditorError, is_proposal, proposal_candidates, read_file_bytes,
    resolve_entry, resolve_skill, skill_editor_lock,
)
from .state_layout import StateLayoutError, migrate_skill_editor_reviews, skill_editor_reviews_path


_MAX_REVIEW_LINES = 10_000
_REVIEW_ID = re.compile(r"[0-9a-f]{32}")
_ERROR_CODES = {
    400: "invalid_input", 403: "unsafe_path", 404: "not_found", 409: "stale_revision",
    413: "too_large", 415: "unsupported_file",
}
_FORMATS = {"unsupported_encoding", "mixed_newlines", "binary_file"}


def _review_service(root: Path) -> FileReviewService:
    try:
        data = load_system(root)
        workspace = workspace_directory(data)
        configured = Path(str(data["project_directory"])).expanduser()
    except (OSError, ValueError, AttributeError) as error:
        raise SkillEditorError("invalid_input", "O workspace configurado está indisponível.") from error
    if workspace is None or not configured.is_absolute() or not workspace.is_dir() or workspace.is_relative_to(root):
        raise SkillEditorError("invalid_input", "Configure um workspace externo para salvar a revisão.")
    migrate_skill_editor_reviews(root)
    return FileReviewService(root, configured, skill_editor_reviews_path(root), skill_lock_held=True)


def _read_pointer(pointer: Path) -> str | None:
    _no_links(pointer)
    try:
        value = json.loads(pointer.read_text(encoding="utf-8"))["review_id"]
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, KeyError) as error:
        raise SkillEditorError("storage_failed", "O índice local de revisão está inválido.") from error
    if not isinstance(value, str) or _REVIEW_ID.fullmatch(value) is None:
        raise SkillEditorError("storage_failed", "O índice local de revisão está inválido.")
    return value


def _public(view: dict[str, Any]) -> dict[str, Any]:
    public = {key: view[key] for key in ("review_id", "status", "revision", "result_hash", "pending")}
    if "saved_result_hash" in view:
        public["saved_result_hash"] = view["saved_result_hash"]
    if receipt := view.get("receipt"):
        public["receipt"] = {key: receipt[key] for key in (
            "approval", "proposed_removed", "cleanup_warning", "cleanup_code", "disposition",
        ) if key in receipt}
    if view["status"] in {"editing", "conflict"}:
        public.update({key: view[key] for key in ("original", "proposed", "result")})
        public["chunks"] = _compact_chunks(view["chunks"])
    return public


def _compact_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: chunk[key] for key in (
        "id", "tag", "original_start", "original_end", "proposed_start", "proposed_end", "decision",
    )} for chunk in chunks]


def _inspect(service: FileReviewService, review_id: str, original: Path, proposal: Path) -> dict[str, Any]:
    return service.inspect_sources(review_id, original_path=original, proposed_path=proposal)


def _open(
    service: FileReviewService, skill_root: Path, original: Path, proposal: Path,
    pointer: Path, current: str | None, payload: dict[str, Any],
) -> dict[str, Any]:
    restart = payload.get("restart", False)
    if type(restart) is not bool:
        raise SkillEditorError("invalid_input", "Informe se uma nova revisão deve ser aberta.")
    if current is not None:
        former = _inspect(service, current, original, proposal)
        if restart and (payload.get("reviewId") != current or former["status"] == "editing"):
            raise SkillEditorError("stale_revision", "Atualize a revisão antes de iniciar outra.")
        if not restart and (former["status"] in {"editing", "conflict"} or (
            former["status"] == "applied" and not former["receipt"]["proposed_removed"]
        )):
            return _public(former)
    if proposal not in proposal_candidates(skill_root, original):
        raise SkillEditorError("not_found", "A proposta selecionada está indisponível para este arquivo.")
    for path in (original, proposal):
        content, _ = _decode(read_file_bytes(path))
        if len(content.splitlines()) > _MAX_REVIEW_LINES:
            raise SkillEditorError("too_large", "Cada documento pode ter até 10.000 linhas para revisão.")
    result = service.create(str(original), str(proposal))
    service._write_json(pointer, {"review_id": result["review_id"]})
    return _public(result)


def handle_review(root: Path, skill_id: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Executa os comandos de revisão autorizados pelo adaptador HTTP do painel."""
    root = root.resolve()
    try:
        with skill_editor_lock(root):
            skill_root = resolve_skill(root, skill_id)
            original = resolve_entry(skill_root, payload.get("path"), must_exist=False)
            proposal = resolve_entry(skill_root, payload.get("proposal"), must_exist=False)
            if (original.parent != proposal.parent or original.suffix.casefold() not in _MARKDOWN
                    or is_proposal(original) or not is_proposal(proposal)):
                raise SkillEditorError("invalid_input", "Selecione um Markdown e sua proposta no mesmo diretório.")
            service = _review_service(root)
            binding = json.dumps([str(service.workspace), skill_id, str(original), str(proposal)])
            pointer = service.state_dir / f"pair-{hashlib.sha256(binding.encode()).hexdigest()}.json"
            current = _read_pointer(pointer)
            if action == "review-open":
                return _open(service, skill_root, original, proposal, pointer, current, payload)
            if current is None or payload.get("reviewId") != current:
                raise SkillEditorError("stale_revision", "A revisão foi substituída. Abra a proposta novamente.")
            review = _inspect(service, current, original, proposal)
            if action == "review-status":
                return _public(review)
            if review["status"] == "conflict":
                raise FileReviewError("source_conflict", "Original ou proposta mudou. Abra uma nova revisão.", 409)
            revision = payload.get("revision")
            if action == "review-preview":
                if review["status"] != "editing" or type(revision) is not int or review["revision"] != revision:
                    raise SkillEditorError("stale_revision", "O resultado mudou. Confira a revisão salva.")
                visible_original = review.get("current_original", review["original"])
                return {
                    "revision": revision, "result_hash": review["result_hash"], "original": visible_original,
                    "chunks": _compact_chunks(build_chunks(visible_original, review["result"])),
                }
            if action == "review-save":
                manual_result = payload.get("manualResult")
                if isinstance(manual_result, str) and len(manual_result.splitlines()) > _MAX_REVIEW_LINES:
                    raise SkillEditorError("too_large", "O resultado pode ter até 10.000 linhas.")
                return _public(service.decision_draft(current, revision, payload.get("decisions"), manual_result))
            if action not in {"review-apply", "review-discard", "review-cleanup"} or payload.get("confirmed") is not True:
                raise SkillEditorError("invalid_input", "Confirme a operação no painel de revisão.")
            if action == "review-apply":
                finalize = payload.get("finalize", True)
                if type(finalize) is not bool:
                    raise SkillEditorError("invalid_input", "Informe se a proposta deve ser concluída.")
                service.apply(
                    current, revision, payload.get("resultHash"), discard_remaining=finalize,
                    preserve_unchanged=True, keep_review_open=not finalize,
                )
            elif action == "review-discard":
                service.discard_proposal(current, revision)
            else:
                service.retry_cleanup(current)
            return _public(service.view(current))
    except FileReviewError as error:
        code = "unsupported_file" if error.code in _FORMATS else _ERROR_CODES.get(error.status, "storage_failed")
        raise SkillEditorError(code, str(error), {"reviewError": error.code}) from error
    except StateLayoutError as error:
        raise SkillEditorError("storage_failed", str(error)) from error
    except OSError as error:
        raise SkillEditorError("storage_failed", "O armazenamento local das revisões está indisponível.") from error

"""Diagnóstico administrativo sob demanda, sem abrir documentos ou iniciar o Office."""
from __future__ import annotations

from ..configuration import McpConfiguration
from ..excel.service import execution
from ..ocr import runtime as ocr


def _row(label: str, value: str, ok: bool | None = None) -> dict:
    return {"label": label, "value": value, "ok": ok}


def _available(label: str, ok: bool) -> dict:
    return _row(label, "Disponível" if ok else "Indisponível", ok)


def _excel(profile: dict | None) -> tuple[list, list]:
    capabilities = execution.get_capabilities(profile)
    native = capabilities["native"]
    rows = [
        _row("Leitura direta OOXML", "Somente leitura, sem recálculo", capabilities["direct"]["available"]),
        _row("Plataforma", f'{capabilities["platform"]} · Python {capabilities["python"]}'),
        _available("Requisitos do Excel nativo", native["available"]),
    ]
    guidance = ["O diagnóstico não abre o Excel. A ativação e os recursos nativos são verificados pelo excel.native_probe ou durante o uso."]
    if native["supported"]:
        rows.extend([
            _available("pywin32", native["pywin32"]),
            _available("Registro do Excel", native["registered"]),
            _available("Sessão de usuário", native["session_id"] not in {None, 0}),
        ])
        if native["installed_build"]:
            rows.append(_row("Office", " · ".join(filter(None, [native["installed_build"], native["architecture"]]))))
    else:
        guidance.append("A automação nativa requer Windows com o Excel desktop instalado em uma sessão de usuário.")
    return rows, guidance


def _documents(config: McpConfiguration, namespace: str, profile: dict) -> tuple[list, list]:
    rows, guidance = [], []
    if linked := profile.get("ocr_profile"):
        try:
            selected = config.ocr()["profiles"].get(linked)
        except (ValueError, OSError):
            selected = None
        active = bool(selected and selected["enabled"])
        rows.append(_row("Perfil OCR", linked if active else f"{linked} (indisponível)", active))
        if active:
            profile = {**profile, **selected}
        else:
            guidance.append("Confira o vínculo com o perfil OCR. O diagnóstico usa os padrões da instância para OCR.")

    capabilities = ocr.get_capabilities(config.root, profile)
    rows.append(_available("Python da instância", capabilities["runtime_ready"]))
    for package, details in capabilities["packages"].items():
        version = details["installed"]
        expected = details["supported"].split("==")[-1]
        value = version or "Ausente"
        if version != expected:
            value += f" (prevista {expected})"
        rows.append(_row(package, value, version == expected))
    tesseract = capabilities["tesseract"]
    languages = tesseract["languages"]
    rows.extend([
        _available("Tesseract", tesseract["available"]),
        _row("Idiomas do Tesseract", ", ".join(languages) or "Nenhum detectado", bool(languages)),
        _available("PaddleOCR e modelos preparados", capabilities["advanced"]["available"]),
        _available("PDF pesquisável", capabilities["searchable_pdf"]),
    ])
    if profile.get("engine") == "tesseract":
        missing = sorted(set(profile["languages"]) - set(languages))
        if missing:
            rows.append(_row("Idiomas ausentes no perfil", ", ".join(missing), False))
    if namespace == "pdf":
        rows.extend([
            _available("Ghostscript", capabilities["pdfa"]["ghostscript"]),
            _available("veraPDF", capabilities["pdfa"]["verapdf"]),
        ])
        if profile:
            rows.append(_row("Perfil ICC", "Configurado" if profile.get("icc_profile_path") else "Não configurado"))
    return rows, guidance


def diagnose(config: McpConfiguration, namespace: str, profile: dict | None) -> dict:
    """Inspeciona o ambiente padrão ou o perfil salvo, inclusive quando inativo."""
    links = {}
    if namespace == "excel":
        rows, guidance = _excel(profile)
    else:
        rows, guidance = _documents(config, namespace, profile or {})
        native = ocr.native_installation_guidance()
        guidance.extend([*native["steps"], *native["commands"]])
        links = native["links"]
    return {"message": "Diagnóstico concluído.", "diagnostics": rows, "guidance": guidance, "links": links}

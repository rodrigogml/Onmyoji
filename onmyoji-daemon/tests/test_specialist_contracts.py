"""Contrato MCP exercitado com pacotes locais, sem invocar o modelo nem depender do BigHeads instalado."""
from __future__ import annotations

import json
import sys

import pytest

from onmyoji_daemon.specialists import SpecialistCatalog, SpecialistError
from onmyoji_daemon.specialists.contracts import ContractError, get_specialist, list_specialists, prepare_call

from .test_specialist_catalog import _package, _publish


def _reviewer(directory):
    _package(directory)
    with (directory / "specialist.toml").open("a", encoding="utf-8") as stream:
        stream.write("""
[[works.outputs]]
id = "report"
description = "Parecer."
[[works]]
id = "publish"
category = "document"
description = "Publicar texto"
startup_prompt = "Publicar."
[[works.outcomes]]
id = "published"
description = "Texto publicado."
""")
    schema = {
        "type": "object", "$defs": {"text": {"type": "string", "minLength": 2}},
        "properties": {"subject": {"$ref": "#/$defs/text"}, "apply": {"type": "boolean"},
                       "path": {"type": "string"}},
        "required": ["subject"], "dependentRequired": {"apply": ["path"]}, "additionalProperties": False,
    }
    for name in ["review", "publish"]:
        (directory / f"input-schema.{name}.json").write_text(json.dumps(schema), encoding="utf-8")
    output = {
        "type": "object", "required": ["summary", "result"],
        "properties": {
            "summary": {"type": "string"},
            "result": {"anyOf": [
                {"type": "object", "required": ["status"], "properties": {
                    "status": {"enum": ["failed", "continue", "needs_creator"]}}},
                {"type": "object", "required": ["status", "outcome"], "properties": {
                    "status": {"const": "completed"}, "outcome": {"enum": ["approved", "published"]},
                    "outputs": {"type": "object", "properties": {"report": {"type": "string"}}}}},
            ]},
        },
    }
    (directory / "output-schema.json").write_text(json.dumps(output), encoding="utf-8")
    return directory


@pytest.fixture
def reviewer(tmp_path):
    directory = _reviewer(tmp_path / "catalog" / "reviewer")
    catalog = SpecialistCatalog(tmp_path / "instance")
    assert _publish(catalog, directory.parent)["diagnostics"] == []
    return catalog, directory


def test_source_is_exact_and_bound_to_visible_catalog(reviewer, tmp_path):
    catalog, directory = reviewer
    project_dir = _reviewer(tmp_path / "project" / "reviewer")
    project = {"id": "p" * 16, "workspace": str(tmp_path), "specialists_folder": "project"}
    listed = list_specialists(catalog, project)["specialists"]
    assert [item["source_id"] for item in listed] == ["global", project["id"]]
    assert [item["description"] for item in listed] == ["Revisa textos.", "Revisa textos."]
    assert "works" not in listed[0] and str(directory) not in str(listed)
    details = get_specialist(catalog, "reviewer", project["id"], project)
    review, publish = details["works"]
    assert review["delegatable"] and publish["delegatable"]
    assert review["input_schema"]["dependentRequired"] == {"apply": ["path"]}
    assert review["outcomes"] == {"approved": "Texto aprovado."}
    assert review["outputs"] == {"report": "Parecer."}
    assert "prompt" not in str(details) and str(project_dir) not in str(details)
    call = prepare_call(catalog, "reviewer", project["id"], "review", {"subject": "Ação"}, project)
    assert call.specialist.metadata()["specialist_project_id"] == project["id"]
    assert str(project_dir) in call.instructions and "O trabalho é em linguagem natural" not in call.instructions
    assert "approve" in call.instructions and "dependentRequired" in call.instructions
    assert call.input_schema == review["input_schema"] and call.output_schema == review["output_schema"]
    with pytest.raises(ContractError) as error:
        get_specialist(catalog, "reviewer", "other", project)
    assert error.value.field == "source_id"
    same = {**project, "specialists_folder": "catalog"}
    assert list_specialists(catalog, same)["specialists"] == listed[:1]
    with pytest.raises(ContractError):
        get_specialist(catalog, "reviewer", project["id"], same)
    project_dir.rename(tmp_path / "retirado")
    with pytest.raises(ContractError):
        prepare_call(catalog, "reviewer", project["id"], "review", {"subject": "Ação"}, project)
    with pytest.raises(ContractError) as error:
        prepare_call(catalog, "reviewer", "global", None, {})
    assert error.value.field == "work_id"
    _publish(catalog, directory.parent, enabled=False)
    assert list_specialists(catalog, project) == {"enabled": False, "specialists": []}
    with pytest.raises(ContractError):
        get_specialist(catalog, "reviewer", "global")


@pytest.mark.parametrize(("inputs", "field", "rule"), [
    (None, "$", "json"), ([], "$", "json"), ({1: "não é chave de JSON"}, "$", "json"),
    ({"subject": float("nan")}, "$", "json"), ({"subject": ("texto",)}, "$", "json"),
    ({}, "$.subject", "required"), ({"subject": None}, "$.subject", "type"),
    ({"subject": "a"}, "$.subject", "minLength"),
    ({"subject": "segredo", "apply": False}, "$", "dependentRequired"),
    ({"subject": "segredo", "excesso": 0}, "$", "additionalProperties"),
])
def test_input_rejected_by_complete_schema_without_echoing_values(reviewer, inputs, field, rule):
    with pytest.raises(ContractError) as caught:
        prepare_call(reviewer[0], "reviewer", "global", "review", inputs)
    error = caught.value
    assert (error.code, error.field, error.rule) == ("invalid_input", field, rule)
    assert "segredo" not in str(error)


@pytest.mark.parametrize("raw", [
    None, "null", "{", "[]", "{}\n{}", '({"x":false})', '{"a":NaN}', '{"a":1e999}',
    '{"summary":"A","summary":"B","result":{"status":"continue"}}',
    '{"summary":"A","result":{"status":"failed","status":"continue"}}',
])
def test_non_json_or_ambiguous_response_is_never_repaired(reviewer, raw):
    call = prepare_call(reviewer[0], "reviewer", "global", "review", {"subject": "Rever"})
    with pytest.raises(ContractError) as caught:
        call.validate_output(raw)
    assert caught.value.code == "invalid_output" and caught.value.rule == "json"


def test_shared_output_schema_and_contract_bound_to_round(reviewer):
    catalog, directory = reviewer
    call = prepare_call(catalog, "reviewer", "global", "review", {"subject": "Rever"})
    assert "specialist_project_id" not in call.specialist.metadata()
    for result in ({"status": "completed", "outcome": "approved", "outputs": {"report": "Preservar"}},
                   {"status": "continue"}, {"status": "failed", "reason": "Sem acesso"},
                   {"status": "needs_creator", "message_to_creator": "Confirma?"}):
        value = {"summary": "Sem alterações", "result": result}
        assert call.validate_output(json.dumps(value)) == value
    for result, rule in [
        ({"status": "completed", "outcome": "published"}, "outcomes"),
        ({"status": "completed", "outcome": "approved", "outputs": {"other": True}}, "outputs"),
        ({"status": "needs_creator"}, "required"),
        ({"status": "completed"}, "anyOf"),
    ]:
        with pytest.raises(ContractError) as error:
            call.validate_output(json.dumps({"summary": "Etapa", "result": result}))
        assert error.value.code == "invalid_output" and error.value.rule == rule
    with pytest.raises(ContractError) as error:
        call.validate_output('{"summary":" ","result":{"status":"continue"}}')
    assert error.value.field == "$.summary"
    (directory / "output-schema.json").write_text('{"type":"object"}', encoding="utf-8")
    raw = '{"summary":"Final","result":{"status":"completed","outcome":"approved"}}'
    assert call.validate_output(raw) == json.loads(raw)
    with pytest.raises(ContractError) as error:
        prepare_call(catalog, "reviewer", "global", "review", {"subject": "Rever"})
    assert error.value.code == "manual_only"
    assert catalog.resolve("reviewer", "review").work_id == "review"


@pytest.mark.parametrize("invalid", [
    '{"type":"object"}',
    '{"type":"object","properties":{"path":{"$ref":"https://example.invalid/schema"}}}',
    '{"type":"object","properties":{"path":{"$ref":"file:///test"}}}',
    '{"type":"object","properties":{"path":{"$ref":"#/$defs/missing"}}}',
    '{"type":"object","properties":{"path":{"$ref":"#/type"}}}',
    '{"type":"object","properties":{"path":{"$dynamicRef":"#node"}}}',
    '{"type":"object","properties":{},"properties":{"a":true}}',
])
def test_manual_only_is_limited_to_affected_work_and_no_external_references(reviewer, invalid):
    catalog, directory = reviewer
    (directory / "input-schema.review.json").write_text(invalid, encoding="utf-8")
    diagnostic, = catalog.settings()["diagnostics"]
    assert diagnostic["code"] == "manual_only" and "review" in diagnostic["message"]
    review, publish = get_specialist(catalog, "reviewer", "global")["works"]
    assert not review["delegatable"] and "Somente uso manual" in review["manual_reason"]
    assert publish["delegatable"] and catalog.resolve("reviewer", "review")
    with pytest.raises(ContractError, match="Somente uso manual"):
        prepare_call(catalog, "reviewer", "global", "review", {})
    call = prepare_call(catalog, "reviewer", "global", "publish", {"subject": "Publicar"})
    raw = '{"summary":"Publicado","result":{"status":"completed","outcome":"published"}}'
    assert call.validate_output(raw) == json.loads(raw)


def test_shared_output_must_permit_the_selected_work(reviewer):
    catalog, directory = reviewer
    path = directory / "output-schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    completed = schema["properties"]["result"]["anyOf"][-1]
    completed["properties"]["outcome"] = {"const": "approved"}
    path.write_text(json.dumps(schema), encoding="utf-8")
    review, publish = get_specialist(catalog, "reviewer", "global")["works"]
    assert review["delegatable"] and not publish["delegatable"]
    completed["properties"]["outcome"] = {"type": "string"}
    completed["properties"]["outputs"]["required"] = ["report"]
    path.write_text(json.dumps(schema), encoding="utf-8")
    review, publish = get_specialist(catalog, "reviewer", "global")["works"]
    assert review["delegatable"] and not publish["delegatable"]


def test_unknown_status_or_absent_status_cannot_complete_work(reviewer):
    catalog, directory = reviewer
    path = directory / "output-schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    result = schema["properties"]["result"]
    result.clear()
    result.update({"type": "object", "required": ["status"], "properties": {
        "status": {"type": "string"}, "outcome": {"type": "string"}}})
    path.write_text(json.dumps(schema), encoding="utf-8")
    call = prepare_call(catalog, "reviewer", "global", "review", {"subject": "texto"})
    with pytest.raises(ContractError) as caught:
        call.validate_output('{"summary":"Sem decisão","result":{"status":"unknown"}}')
    assert caught.value.field == "$.result.status"
    result["required"] = []
    path.write_text(json.dumps(schema), encoding="utf-8")
    assert not get_specialist(catalog, "reviewer", "global")["works"][0]["delegatable"]


def test_unresolvable_input_is_rejected_before_start(reviewer):
    catalog, directory = reviewer
    path = directory / "input-schema.review.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    schema["$defs"]["text"] = {"$ref": "#/$defs/text"}
    path.write_text(json.dumps(schema), encoding="utf-8")
    with pytest.raises(ContractError) as caught:
        prepare_call(catalog, "reviewer", "global", "review", {"subject": "texto"})
    assert caught.value.rule == "schema" and caught.value.code == "invalid_input"


def test_references_in_older_validator_installations_are_manual_only(reviewer, monkeypatch):
    catalog, _ = reviewer
    monkeypatch.setitem(sys.modules, "referencing", None)
    with pytest.raises(ContractError) as caught:
        prepare_call(catalog, "reviewer", "global", "review", {"subject": "texto"})
    assert caught.value.code == "manual_only"
    assert catalog.resolve("reviewer", "review").work_id == "review"


def test_delegation_settings_defaults_preview_save_and_legacy_clients(tmp_path):
    catalog = SpecialistCatalog(tmp_path / "instance")
    defaults = {"max_depth": 3, "max_calls": 16, "protection": "off"}
    assert catalog.delegation_settings() == defaults
    initial = _publish(catalog)
    assert catalog.enabled() and catalog.delegation_settings() == defaults
    for depth, calls, protection in ((1, 1, "sensitive"), (32, 1000, "hidden"), (3, 16, "off")):
        settings = {"max_depth": depth, "max_calls": calls, "protection": protection}
        preview = catalog.validate({"roots": [], **settings})
        assert all(preview[key] == value for key, value in settings.items())
        assert catalog.settings() == initial
        saved = catalog.save({"enabled": True, "roots": [], "revision": initial["revision"], **settings})
        assert saved["revision"] != initial["revision"]
        assert SpecialistCatalog(catalog.root).delegation_settings() == settings
        initial = _publish(catalog)
        assert catalog.delegation_settings() == settings


@pytest.mark.parametrize("invalid", [
    {"max_depth": None}, {"max_depth": 0}, {"max_depth": 33}, {"max_depth": False},
    {"max_calls": 0}, {"max_calls": 1001}, {"max_calls": 1.5}, {"max_calls": True},
    {"protection": None}, {"protection": 1}, {"protection": "other"},
])
def test_invalid_limits_and_protection_do_not_change_preferences(tmp_path, invalid):
    catalog = SpecialistCatalog(tmp_path / "instance")
    original = catalog.settings()
    for operation in (catalog.validate, catalog.save):
        with pytest.raises(SpecialistError) as caught:
            operation({"enabled": True, "roots": [], "revision": original["revision"], **invalid})
        assert caught.value.code == "invalid_request" and not catalog.path.exists()


def test_publication_failure_preserves_level_and_linked_configuration_is_refused(tmp_path, monkeypatch):
    catalog = SpecialistCatalog(tmp_path / "instance")
    previous = catalog.save({"enabled": True, "roots": [], "revision": catalog.settings()["revision"],
                             "protection": "hidden"})

    def unavailable(*args):
        raise PermissionError

    monkeypatch.setattr("onmyoji_daemon.specialists.catalog.publish_configuration", unavailable)
    with pytest.raises(SpecialistError) as failure:
        catalog.save({"enabled": True, "roots": [], "revision": previous["revision"], "protection": "off"})
    assert failure.value.code == "specialist_settings_unavailable" and catalog.settings() == previous
    with pytest.raises(SpecialistError):
        catalog.validate(None)
    monkeypatch.setattr(type(catalog.path), "is_symlink", lambda path: path == catalog.path)
    with pytest.raises(SpecialistError) as failure:
        catalog.delegation_settings()
    assert failure.value.code == "invalid_specialist_settings"

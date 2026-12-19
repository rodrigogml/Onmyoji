"""Cobre a publicação coordenada do catálogo e das políticas de áudio."""
from __future__ import annotations

import json

import pytest

from onmyoji_daemon.execution_gateway import media_web
from onmyoji_daemon.execution_gateway.media_policy import MediaPolicyError, policy_path, read_policy
from onmyoji_daemon.instance import telegram_configuration_path
from onmyoji_daemon.mcp.configuration import McpConfiguration, ProfileCatalogConflict, profile_catalog_revision
from onmyoji_daemon.mcp.eccovox.service import EccoVoxError, EccoVoxService
from onmyoji_daemon.mcp.eccovox.web import execute as catalog


@pytest.fixture
def installation(tmp_path):
    root = tmp_path / "instance"
    work = tmp_path / "work"
    work.mkdir()
    (root / "configs/daemon").mkdir(parents=True)
    (root / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled = true\n", encoding="utf-8")
    (root / "configs/onmyoji-system.toml").write_text(
        f"[codex]\nproject_directory = {json.dumps(work.as_posix())}\n", encoding="utf-8",
    )
    return root, work


def candidate(work):
    return {
        "name": "voz", "description": "Áudio", "base_url": "http://127.0.0.1:8870",
        "readable_roots": str(work / "origem"), "writable_roots": str(work / "destino"),
    }


def save_profile(root, operation, fields):
    revision = profile_catalog_revision(McpConfiguration(root).eccovox())
    return catalog(root, operation, {"revision": revision, **fields})


def test_profile_can_be_saved_offline_and_tested_before_activation(installation, monkeypatch):
    root, work = installation
    config = McpConfiguration(root)
    fields = candidate(work)
    initial = catalog(root, "status", {})["revision"]

    def offline(*_args, **_kwargs):
        raise EccoVoxError("runtime_unavailable", "EccoVox indisponível.")

    monkeypatch.setattr(EccoVoxService, "health_at", offline)
    save_profile(root, "create", fields)
    assert config.eccovox()["profiles"]["voz"]["enabled"] is False
    assert not (work / "destino/.onmyoji/eccovox/output").exists()
    with pytest.raises(ProfileCatalogConflict):
        catalog(root, "enable", {"name": "voz", "revision": initial})
    for operation in ("test", "enable"):
        with pytest.raises(EccoVoxError, match="indisponível"):
            save_profile(root, operation, {"name": "voz"})
    assert config.eccovox()["profiles"]["voz"]["enabled"] is False

    monkeypatch.setattr(EccoVoxService, "health_at", lambda *_args, **_kwargs: {"status": "ok", "version": "1.0"})
    monkeypatch.setattr(EccoVoxService, "capabilities_at", lambda *_args, **_kwargs: {
        "capabilities": {"tts": {"status": "ready", "voices": [{"id": "voz1"}], "languages": []}},
    })
    assert "versão 1.0" in catalog(root, "test", {"name": "voz"})["message"]
    with pytest.raises(EccoVoxError, match="Escolha"):
        save_profile(root, "edit", fields | {"voice": "inexistente"})
    save_profile(root, "edit", fields | {"voice": "voz1"})
    save_profile(root, "enable", {"name": "voz"})
    assert config.eccovox()["profiles"]["voz"]["enabled"] is True
    save_profile(root, "remove", {"name": "voz", "confirm": "1"})
    assert config.eccovox()["profiles"] == {}


@pytest.mark.parametrize("endpoint", ["http://example.test:8870", "http://127.0.0.1:65536", "http://127.0.0.1:8870/extra"])
def test_candidate_endpoint_is_rejected_before_contact(installation, endpoint):
    root, work = installation
    with pytest.raises(EccoVoxError) as error:
        save_profile(root, "create", candidate(work) | {"base_url": endpoint})
    assert error.value.code == "invalid_endpoint"


def test_candidate_cannot_authorize_paths_outside_work(installation):
    root, work = installation
    with pytest.raises(ValueError, match="dentro do Work"):
        save_profile(root, "create", candidate(work) | {"writable_roots": str(work.parent / "outside")})
    assert not McpConfiguration(root).eccovox_path.exists()


def voice_form(root, channel, profile):
    status = media_web.execute(root, "read", {"page": "eccovox"})
    form = next(form for form in status["forms"] if form["id"] == channel + "_audio")
    fields = {
        item["name"]: ("1" if item["value"] else "") if item["kind"] == "switch" else str(item["value"])
        for item in form["fields"]
    }
    return {
        "page": "eccovox", "block": form["id"], "revision": form["revision"],
        "catalog_revision": status["catalog_revision"], "fields": fields | {"voice_profile": profile},
        "staging_path": status["staging"][channel]["path"],
    }


def seed_profiles(root, work):
    config = McpConfiguration(root)
    document = config.eccovox()
    for name in ("site", "bot"):
        directory = work / name
        directory.mkdir()
        document["profiles"][name] = {
            "enabled": True, "description": name, "base_url": "http://127.0.0.1:8870",
            "readable_roots": [str(directory)], "writable_roots": [str(directory)],
        }
    config.save_eccovox(document)
    return config


def test_channels_share_catalog_and_only_grant_their_own_staging(installation):
    root, work = installation
    config = seed_profiles(root, work)
    form = voice_form(root, "web", "site")
    with pytest.raises(MediaPolicyError) as error:
        media_web.execute(root, "save", form)
    assert error.value.code == "staging_confirmation_required"
    assert not policy_path(root).exists()

    with pytest.raises(MediaPolicyError) as error:
        media_web.execute(root, "save", form | {"confirm_staging": "1", "staging_path": str(work / "antigo")})
    assert error.value.code == "revision_conflict"
    media_web.execute(root, "save", form | {"confirm_staging": "1"})
    with pytest.raises(MediaPolicyError) as error:
        media_web.execute(root, "save", form | {"confirm_staging": "1"})
    assert error.value.code == "revision_conflict"
    media_web.execute(root, "save", voice_form(root, "telegram", "bot") | {"confirm_staging": "1"})
    assert media_web.saved_voice_profiles(root) == {"web": "site", "telegram": "bot"}
    saved = config.eccovox()["profiles"]
    web_staging = str(work / ".onmyoji/web/staging")
    telegram_staging = str(work / ".onmyoji/telegram/staging")
    assert saved["site"]["readable_roots"] == [str(work / "site"), web_staging]
    assert saved["site"]["writable_roots"] == [str(work / "site")]
    assert saved["bot"]["readable_roots"] == [str(work / "bot"), telegram_staging]
    assert saved["bot"]["writable_roots"] == [str(work / "bot"), telegram_staging]
    assert "audio_in_bytes" not in read_policy(root)["web_audio"]
    with pytest.raises(MediaPolicyError, match="Gateway \\(Web\\)"):
        save_profile(root, "disable", {"name": "site"})

    media_web.execute(root, "save", voice_form(root, "web", ""))
    save_profile(root, "disable", {"name": "site"})
    assert media_web.saved_voice_profiles(root) == {"web": "", "telegram": "bot"}


def test_failed_channel_publication_reverts_the_new_grant(installation, monkeypatch):
    root, work = installation
    config = seed_profiles(root, work)
    before = config.eccovox_path.read_bytes()
    form = voice_form(root, "telegram", "bot") | {"confirm_staging": "1"}

    def fail(*_args, **_kwargs):
        raise OSError("falha simulada de publicação")

    monkeypatch.setattr(media_web, "write_instance_text", fail)
    with pytest.raises(OSError, match="falha simulada"):
        media_web.execute(root, "save", form)
    assert config.eccovox_path.read_bytes() == before
    assert read_policy(root) == {}


def test_setup_updates_effective_telegram_settings_and_preserves_legacy(installation):
    root, work = installation
    seed_profiles(root, work)
    legacy = telegram_configuration_path(root)
    legacy.parent.mkdir(parents=True)
    legacy.write_text('schema_version = 2\n[voice_reply]\neccovox_profile = "bot"\nvoice = "legada"\n', encoding="utf-8")
    original = legacy.read_bytes()
    media = policy_path(root)
    media.parent.mkdir(parents=True)
    media.write_text(json.dumps({"telegram_audio": {"voice_name": "do-portal", "voice_speed": 1.25}}), encoding="utf-8")

    settings, seen = media_web.read_setup_voice_reply(root)
    assert settings["voice_profile"] == "bot" and settings["voice_name"] == "do-portal"
    media_web.save_setup_voice_reply(root, {"voice_language": "pt-BR"}, seen)
    observed, _ = media_web.read_setup_voice_reply(root)
    assert observed["voice_language"] == "pt-BR"
    assert observed["voice_name"] == "do-portal" and observed["voice_speed"] == 1.25
    assert legacy.read_bytes() == original
    assert media_web.saved_voice_profiles(root) == {"web": "bot", "telegram": "bot"}
    with pytest.raises(MediaPolicyError, match="configuração mudou"):
        media_web.save_setup_voice_reply(root, {"voice_language": "en"}, seen)

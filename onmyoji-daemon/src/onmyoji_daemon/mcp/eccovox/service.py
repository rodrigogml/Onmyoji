"""Cliente seguro do runtime EccoVox usado pelo MCP e pelos gateways."""
from __future__ import annotations

import json
from http.client import HTTPException
import mimetypes
from ipaddress import ip_address, ip_network
from pathlib import Path
import secrets
import tomllib
from typing import Any, Mapping
from urllib import error, parse, request

from ..artifacts import workspace


ALLOWED_AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".mp4", ".aac", ".ogg", ".opus", ".webm", ".flac"}
ALLOWED_TTS_FORMATS = {"mp3", "wav", "opus", "flac"}
CONTENT_TYPES = {"mp3": {"audio/mpeg", "audio/mp3"}, "wav": {"audio/wav", "audio/x-wav"}, "opus": {"audio/ogg", "audio/opus"}, "flac": {"audio/flac"}}
PRIVATE_NETWORKS = tuple(ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def valid_base_url(value: object, *, allow_private_network: bool = False) -> bool:
    """Aceita loopback ou, quando autorizado, IP literal de rede privada."""
    if not isinstance(value, str):
        return False
    if any(ord(char) < 33 or ord(char) == 127 for char in value.strip()):
        return False
    try:
        parsed = parse.urlsplit(value.strip())
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "http" or not parsed.hostname or not port or parsed.path not in {"", "/"} or parsed.query or parsed.fragment or parsed.username is not None or parsed.password is not None:
        return False
    if parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return True
    if not allow_private_network:
        return False
    try:
        host = ip_address(parsed.hostname)
    except ValueError:
        return False
    return any(host in network for network in PRIVATE_NETWORKS)


class EccoVoxError(ValueError):
    """Erro sanitizado com código estável e status HTTP, quando disponível."""

    def __init__(self, code: str, message: str, *, http_status: int | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, _req, _fp, _code, _msg, _headers, _newurl):
        raise EccoVoxError("runtime_error", "EccoVox retornou um redirecionamento inesperado.")


class EccoVoxService:
    """Executa STT e TTS contra loopback ou rede privada explicitamente autorizada."""

    def __init__(self, onmyoji_root: Path):
        self.root = onmyoji_root.resolve()
        self.path = self.root / "configs" / "mcp" / "eccovox.toml"

    def health(self, profile_name: str) -> dict[str, Any]:
        config = self._profile(profile_name)
        payload = self._json(config, "/v1/health", None, None)
        return {key: payload[key] for key in ("status", "version", "capabilities") if key in payload}

    def capabilities(self, profile_name: str) -> dict[str, Any]:
        """Consulta o catálogo público anunciado pelo runtime do perfil."""
        config = self._profile(profile_name)
        return self.capabilities_at(config["base_url"], config["timeout"], config["allow_private_network"])

    def health_at(self, base_url: str, timeout: int, *, allow_private_network: bool = False) -> dict[str, Any]:
        """Consulta o estado de um endpoint candidato sem depender da ativação de um perfil."""
        if not valid_base_url(base_url, allow_private_network=allow_private_network):
            raise EccoVoxError("invalid_config", "Endpoint EccoVox inválido.")
        return self._json({"base_url": base_url.rstrip("/"), "timeout": timeout}, "/v1/health", None, None)

    @classmethod
    def capabilities_at(cls, base_url: str, timeout: int = 15, allow_private_network: bool = False) -> dict[str, Any]:
        """Consulta capacidades antes que um perfil MCP tenha sido salvo."""
        if not valid_base_url(base_url, allow_private_network=allow_private_network):
            raise EccoVoxError("invalid_config", "Endpoint EccoVox inválido.")
        raw, content_type = cls._request({"base_url": base_url.rstrip("/"), "timeout": timeout}, "/v1/capabilities", None, None)
        if content_type != "application/json":
            raise EccoVoxError("runtime_error", "EccoVox retornou capacidades inválidas.")
        try:
            payload = json.loads(raw.decode("utf-8"))
            tts = payload["capabilities"]["tts"]
            if not isinstance(payload, dict) or not isinstance(tts, dict) or not isinstance(tts.get("status"), str) or not isinstance(tts.get("voices"), list) or not isinstance(tts.get("languages"), list):
                raise ValueError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise EccoVoxError("runtime_error", "EccoVox retornou capacidades inválidas.") from exc
        return payload

    def transcribe(self, profile_name: str, audio_path: str, *, language: str | None = None, runtime_profile: str | None = None) -> dict[str, Any]:
        """Transcreve áudio autorizado ou informa a indisponibilidade pelo código.

        ``transcription_unsupported`` indica HTTP 404, 405 ou 501 no endpoint
        de transcrição; os demais erros HTTP preservam ``runtime_error``.
        """
        config = self._profile(profile_name)
        audio = self._contained(audio_path, config["readable_roots"], "audio_path", True)
        if audio.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES:
            raise EccoVoxError("invalid_request", "O formato do áudio não é suportado.")
        if audio.stat().st_size > config["max_audio_bytes"]:
            raise EccoVoxError("invalid_request", "O áudio excede o limite configurado.")
        fields = {"responseFormat": "json"}
        for key, value in (("language", language), ("profile", runtime_profile)):
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise EccoVoxError("invalid_request", f"{key} deve ser informado quando usado.")
                fields[key] = value
        body, content_type = self._multipart(audio, fields)
        payload = self._json(config, "/v1/audio/transcriptions", body, content_type)
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip():
            raise EccoVoxError("empty_transcription", "EccoVox não produziu uma transcrição utilizável.")
        result = {"text": text}
        for source, target in (("language", "language"), ("confidence", "confidence"), ("durationMillis", "duration_millis"), ("metadata", "metadata")):
            if source in payload:
                result[target] = payload[source]
        return result

    def synthesize(self, profile_name: str, text: str, output_path: str = "", response_format: str | None = None, *, voice: str | None = None, language: str | None = None, speed: float | int | None = None, runtime_profile: str | None = None) -> dict[str, Any]:
        config = self._profile(profile_name)
        media_format = response_format or (Path(output_path).suffix.lower().lstrip(".") if output_path else "mp3")
        output = self._contained(output_path, config["writable_roots"], "output_path", False) if output_path else self._default_output(config, media_format)
        if media_format not in ALLOWED_TTS_FORMATS or output.suffix.lower() != f".{media_format}":
            raise EccoVoxError("invalid_request", "A extensão do arquivo deve corresponder a um formato de áudio suportado.")
        audio, content_type = self._speech(config, text, media_format, voice, language, speed, runtime_profile)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(audio)
        return {"output_path": str(output), "content_type": content_type, "bytes": len(audio)}

    def speech_bytes(self, profile_name: str, text: str, media_format: str, *, voice: str | None,
                     language: str | None, speed: float) -> bytes:
        """Entrega a fala ao canal autenticado para que ele aplique a própria retenção."""
        audio, _ = self._speech(self._profile(profile_name), text, media_format, voice, language, speed, None)
        return audio

    def _speech(self, config, text, media_format, voice, language, speed, runtime_profile):
        if not isinstance(text, str) or not text.strip() or len(text) > config["max_text_characters"] or media_format not in ALLOWED_TTS_FORMATS:
            raise EccoVoxError("invalid_request", "Texto ou formato de síntese inválido para o perfil.")
        payload: dict[str, Any] = {"input": text, "responseFormat": media_format}
        effective_voice, effective_language = voice if voice is not None else config["voice"], language if language is not None else config["language"]
        for key, value in (("voice", effective_voice), ("language", effective_language), ("profile", runtime_profile)):
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise EccoVoxError("invalid_request", f"{key} deve ser informado quando usado.")
                payload[key] = value
        if speed is not None:
            if not isinstance(speed, (int, float)) or isinstance(speed, bool):
                raise EccoVoxError("invalid_request", "speed deve ser numérico.")
            payload["speed"] = speed
        audio, content_type = self._request(config, "/v1/audio/speech", json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")
        if not audio or content_type not in CONTENT_TYPES[media_format]:
            raise EccoVoxError("runtime_error", "EccoVox retornou um áudio inválido.")
        return audio, content_type

    def _profile(self, name: str) -> dict[str, Any]:
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
            profiles = data.get("profiles", {})
            defaults = data.get("defaults", {})
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise EccoVoxError("invalid_config", "Configuração MCP do EccoVox indisponível.") from exc
        if not isinstance(profiles, dict) or not isinstance(defaults, dict):
            raise EccoVoxError("invalid_config", "Configuração MCP do EccoVox inválida.")
        profile = profiles.get(name)
        if not isinstance(profile, dict) or profile.get("enabled") is not True:
            raise EccoVoxError("profile_unavailable", "Perfil EccoVox indisponível.")
        try:
            base_url = str(profile["base_url"]).strip()
            allow_private_network = profile.get("allow_private_network", False)
            if type(allow_private_network) is not bool or not valid_base_url(base_url, allow_private_network=allow_private_network):
                raise ValueError
            timeout, max_audio, max_text = int(defaults["request_timeout_seconds"]), int(defaults["max_audio_bytes"]), int(defaults["max_text_characters"])
            readable = self._roots(profile["readable_roots"]); writable = self._roots(profile["writable_roots"])
            if not 1 <= timeout <= 300 or not 1 <= max_audio <= 104857600 or not 1 <= max_text <= 100000:
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError, OverflowError, RuntimeError) as exc:
            raise EccoVoxError("invalid_config", "Perfil EccoVox inválido.") from exc
        voice = profile.get("voice", "")
        if not isinstance(voice, str) or len(voice) > 120:
            raise EccoVoxError("invalid_config", "Perfil EccoVox inválido.")
        language = profile.get("language", "")
        if not isinstance(language, str) or len(language) > 40:
            raise EccoVoxError("invalid_config", "Perfil EccoVox inválido.")
        output_value = profile.get("default_output_directory", "")
        if not isinstance(output_value, str):
            raise EccoVoxError("invalid_config", "Perfil EccoVox inválido.")
        try:
            if output_value.strip():
                output_directory = Path(output_value).expanduser().resolve()
            else:
                if not writable:
                    raise ValueError
                output_directory = workspace(self.root) / ".onmyoji" / "eccovox" / "output"
                if not any(output_directory.is_relative_to(root) for root in writable):
                    output_directory = writable[0] / ".onmyoji" / "eccovox" / "output"
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            raise EccoVoxError("invalid_config", "Pasta padrão de saída do EccoVox inválida.") from exc
        if not any(output_directory.is_relative_to(root) for root in writable):
            raise EccoVoxError("invalid_config", "A pasta padrão de saída do EccoVox não está autorizada para escrita.")
        return {"base_url": base_url.rstrip("/"), "timeout": timeout, "max_audio_bytes": max_audio, "max_text_characters": max_text, "allow_private_network": allow_private_network, "voice": voice.strip() or None, "language": language.strip() or None, "default_output_directory": output_directory, "readable_roots": readable, "writable_roots": writable}

    def _default_output(self, config: dict[str, Any], media_format: str) -> Path:
        directory = config["default_output_directory"]
        directory.mkdir(parents=True, exist_ok=True)
        return self._contained(str(directory / f"speech-{secrets.token_hex(8)}.{media_format}"), config["writable_roots"], "output_path", False)

    @staticmethod
    def _roots(values: Any) -> tuple[Path, ...]:
        if not isinstance(values, list):
            raise ValueError
        roots = tuple(Path(value).expanduser().resolve() for value in values if isinstance(value, str) and value.strip())
        if len(roots) != len(values) or any(not root.is_dir() for root in roots):
            raise ValueError
        return roots

    @staticmethod
    def _contained(value: str, roots: tuple[Path, ...], field: str, must_exist: bool) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise EccoVoxError("invalid_request", f"{field} é obrigatório.")
        if not must_exist and Path(value).is_symlink():
            raise EccoVoxError("path_not_allowed", f"{field} não pode ser um link simbólico.")
        path = Path(value).resolve()
        if must_exist and not path.is_file():
            raise EccoVoxError("file_not_found", f"{field} deve identificar um arquivo existente.")
        if not roots or not any(path.is_relative_to(root) for root in roots):
            raise EccoVoxError("path_not_allowed", f"{field} está fora das raízes autorizadas.")
        return path

    @staticmethod
    def _multipart(audio: Path, fields: Mapping[str, str]) -> tuple[bytes, str]:
        boundary = "----EccoVox" + secrets.token_hex(16); chunks: list[bytes] = []
        for key, value in fields.items():
            chunks.extend((f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(), value.encode(), b"\r\n"))
        audio_types = {".webm": "audio/webm", ".m4a": "audio/mp4", ".aac": "audio/aac"}
        mime = audio_types.get(audio.suffix.lower()) or mimetypes.guess_type(audio.name)[0] or "application/octet-stream"
        chunks.extend((f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="file"; filename="{audio.name}"\r\n'.encode(), f"Content-Type: {mime}\r\n\r\n".encode(), audio.read_bytes(), b"\r\n", f"--{boundary}--\r\n".encode()))
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    def _json(self, config: dict[str, Any], endpoint: str, body: bytes | None, content_type: str | None) -> dict[str, Any]:
        raw, response_type = self._request(config, endpoint, body, content_type)
        if response_type != "application/json":
            raise EccoVoxError("runtime_error", "EccoVox retornou uma resposta inesperada.")
        try: payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc: raise EccoVoxError("runtime_error", "EccoVox retornou JSON inválido.") from exc
        if not isinstance(payload, dict): raise EccoVoxError("runtime_error", "EccoVox retornou uma resposta inválida.")
        return payload

    @staticmethod
    def _request(config: dict[str, Any], endpoint: str, body: bytes | None, content_type: str | None) -> tuple[bytes, str]:
        headers = {"Accept": "application/json"}
        if content_type: headers["Content-Type"] = content_type
        query = request.Request(config["base_url"] + endpoint, data=body, headers=headers, method="POST" if body is not None else "GET")
        try:
            with request.build_opener(request.ProxyHandler({}), _NoRedirect).open(query, timeout=config["timeout"]) as response:
                if endpoint == "/v1/audio/speech":
                    maximum = config["max_audio_bytes"]
                    audio = response.read(maximum + 1)
                    if len(audio) > maximum:
                        raise EccoVoxError("audio_too_large", "A fala gerada excede o limite do perfil.")
                    return audio, response.headers.get_content_type()
                metadata = response.read(1024 * 1024 + 1)
                if len(metadata) > 1024 * 1024:
                    raise EccoVoxError("runtime_error", "A resposta do EccoVox excedeu o limite de metadados.")
                return metadata, response.headers.get_content_type()
        except error.HTTPError as exc:
            if endpoint == "/v1/audio/transcriptions" and exc.code in {404, 405, 501}:
                raise EccoVoxError("transcription_unsupported", "O runtime EccoVox não oferece suporte à transcrição de áudio.", http_status=exc.code) from exc
            raise EccoVoxError("runtime_error", f"EccoVox rejeitou a solicitação ({exc.code}).", http_status=exc.code) from exc
        except error.URLError as exc: raise EccoVoxError("runtime_unavailable", "EccoVox está indisponível.") from exc
        except TimeoutError as exc: raise EccoVoxError("timeout", "A solicitação ao EccoVox excedeu o tempo limite.") from exc
        except HTTPException as exc: raise EccoVoxError("runtime_error", "O EccoVox interrompeu a resposta.") from exc

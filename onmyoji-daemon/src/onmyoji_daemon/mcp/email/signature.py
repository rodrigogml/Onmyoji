"""Configuração e ativos privados da assinatura SMTP de uma conta."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import time

from ...config_publication import write_instance_bytes
from .contracts import EmailError, require


LIMITS = {"max_width": (600, 1200), "max_height": (200, 600), "max_kib": (120, 256)}
MAX_UPLOAD = 1024 * 1024
MAX_SOURCE_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 20_000_000
MAX_SIGNATURE_IMAGES = 100
PREVIEW_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class SignatureImage:
    data: bytes
    subtype: str
    width: int
    height: int

    def metadata(self) -> dict:
        return {"sha256": sha256(self.data).hexdigest(), "type": self.subtype,
                "width": self.width, "height": self.height, "bytes": len(self.data)}


def signature_image_limits() -> dict[str, int]:
    """Fornece os limites do sistema para preparar e gravar imagens novas."""
    return {name: limits[0] for name, limits in LIMITS.items()}


def signature_defaults() -> dict:
    return {"text": "", **signature_image_limits()}


def signature_images(signature: dict) -> list[dict]:
    """Lê imagens na ordem do editor, inclusive no formato anterior de uma imagem."""
    if "images" in signature:
        return signature["images"]
    if "image" in signature:
        return [{**signature["image"], "offset": signature.get("image_offset")}]
    return []


def validate_signature(value: dict) -> None:
    """Valida os limites e a referência interna sem aceitar caminhos fornecidos pela interface."""
    require(isinstance(value, dict) and set(value) <= {"text", "image", "image_offset", "images", *LIMITS},
            "invalid_signature", "Configuração de assinatura inválida.")
    content = value.get("text", "")
    require(isinstance(content, str) and len(content) <= 4000 and all(c in "\n\t" or 32 <= ord(c) != 127 for c in content),
            "invalid_signature", "Use até 4.000 caracteres de texto na assinatura.")
    if "image_offset" in value:
        offset = value["image_offset"]
        require("image" in value and type(offset) is int and 0 <= offset <= len(content),
                "invalid_signature", "A posição da imagem está fora do texto da assinatura.")
    for name, (default, maximum) in LIMITS.items():
        limit = value.get(name, default)
        minimum = 16 if name == "max_kib" else 32
        require(type(limit) is int and minimum <= limit <= maximum, "invalid_signature_limit",
                f"Informe um limite entre {minimum} e {maximum} para a dimensão ou o tamanho da imagem.")
    if "images" in value:
        images = value["images"]
        require("image" not in value and isinstance(images, list) and len(images) <= MAX_SIGNATURE_IMAGES,
                "invalid_signature", "Lista de imagens da assinatura inválida.")
    if "image" in value:
        require(isinstance(value["image"], dict) and set(value["image"]) == {"sha256", "type", "width", "height", "bytes"},
                "invalid_signature", "Referência da imagem de assinatura inválida.")
    previous_offset = 0
    for image in signature_images(value):
        require(isinstance(image, dict) and set(image) == {"offset", "sha256", "type", "width", "height", "bytes"}
                and isinstance(image["sha256"], str) and bool(re.fullmatch(r"[a-f0-9]{64}", image["sha256"]))
                and image["type"] in ("jpeg", "png"), "invalid_signature", "Referência da imagem de assinatura inválida.")
        offset = image["offset"]
        if "images" in value:
            require(type(offset) is int and previous_offset <= offset <= len(content), "invalid_signature",
                    "A posição de uma imagem ficou fora do texto. Reinsira a imagem antes de salvar.")
            previous_offset = offset
        for key, limit in (("width", "max_width"), ("height", "max_height"), ("bytes", "max_kib")):
            cap = value.get(limit, LIMITS[limit][0]) * (1024 if key == "bytes" else 1)
            require(type(image[key]) is int and 0 < image[key] <= cap, "invalid_signature", "Imagem de assinatura fora dos limites configurados.")


def normalize_image(data: bytes, limits: dict, crop: dict | None = None) -> SignatureImage:
    """Redimensiona proporcionalmente e regrava os pixels sem metadados ou conteúdo ativo."""
    require(bool(data), "invalid_signature_image", "O arquivo está vazio. Selecione outra imagem.")
    require(len(data) <= MAX_SOURCE_BYTES, "signature_image_too_large", "A imagem original ultrapassa 12 MiB. Escolha um arquivo menor ou exporte uma cópia compactada.")
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as error:
        raise EmailError("runtime_not_ready", "Prepare o runtime MCP para instalar Pillow e salvar a imagem.") from error
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as source:
            require(source.width * source.height <= MAX_PIXELS and getattr(source, "n_frames", 1) == 1,
                    "invalid_signature_image", "A imagem é animada ou excede 20 megapixels. Exporte uma imagem estática menor e tente novamente.")
            image = ImageOps.exif_transpose(source)
            transparent = "A" in image.getbands() or "transparency" in image.info
            if crop is not None:
                x, y, width, height = (crop[key] for key in ("x", "y", "width", "height"))
                require(0 <= x < x + width <= image.width and 0 <= y < y + height <= image.height,
                        "invalid_signature_crop", "O recorte saiu dos limites da imagem. Use Selecionar tudo ou ajuste as alças.")
                image = image.crop((x, y, x + width, y + height))
            image = image.convert("RGBA" if transparent else "RGB")
            image.info.clear()
    except Image.DecompressionBombError as error:
        raise EmailError("invalid_signature_image", "A resolução original é alta demais. Exporte uma cópia de até 20 megapixels.") from error
    except (UnidentifiedImageError, OSError) as error:
        raise EmailError("invalid_signature_image", "Não foi possível abrir a imagem. O arquivo está incompleto, corrompido ou em outro formato. Exporte uma cópia PNG, JPEG ou WebP e tente novamente.") from error
    image.thumbnail((limits["max_width"], limits["max_height"]), Image.Resampling.LANCZOS)
    subtype = "png" if transparent else "jpeg"
    options = {"optimize": True} if transparent else {"optimize": True, "quality": 85}
    while True:
        output = BytesIO()
        try:
            image.save(output, format=subtype.upper(), **options)
        except (OSError, ValueError) as error:
            raise EmailError("signature_encoding_failed", "O servidor não conseguiu codificar o recorte. Exporte o original em PNG ou JPEG e tente novamente.") from error
        if output.tell() <= limits["max_kib"] * 1024:
            return SignatureImage(output.getvalue(), subtype, image.width, image.height)
        image.thumbnail((max(1, int(image.width * 0.8)), max(1, int(image.height * 0.8))), Image.Resampling.LANCZOS)


def _asset_path(root: Path, metadata: dict) -> Path:
    suffix = "jpg" if metadata["type"] == "jpeg" else "png"
    directory = root / "configs" / "mcp" / "email" / "signatures"
    path = directory / f"{metadata['sha256']}.{suffix}"
    require(path.resolve() == path, "invalid_signature_image", "A assinatura deve ficar na pasta privada de configurações.")
    return path


def store_image(root: Path, image: SignatureImage) -> dict:
    """Publica um ativo imutável antes de atualizar sua referência na conta."""
    metadata = image.metadata()
    write_instance_bytes(root, _asset_path(root, metadata), image.data)
    return metadata


def read_image(root: Path, metadata: dict) -> SignatureImage:
    """Carrega somente a imagem referenciada e confirma sua integridade antes de usá-la."""
    try:
        with _asset_path(root, metadata).open("rb") as stream:
            data = stream.read(metadata["bytes"] + 1)
    except OSError as error:
        raise EmailError("signature_image_missing", "Imagem de assinatura indisponível. Confira a assinatura da conta no painel.") from error
    require(len(data) == metadata["bytes"] and sha256(data).hexdigest() == metadata["sha256"],
            "invalid_signature_image", "A imagem de assinatura foi alterada. Salve-a novamente no painel.")
    return SignatureImage(data, metadata["type"], metadata["width"], metadata["height"])


def stage_preview(root: Path, name: str, scope: str, image: SignatureImage) -> tuple[str, dict]:
    """Salva os pixels definitivos e registra uma referência curta para o editor autenticado."""
    assets = root / "tmp" / "web-ui"
    now = time.time()
    for path in assets.glob("email-signature-preview-*"):
        try:
            if now - path.stat().st_mtime > PREVIEW_SECONDS:
                path.unlink()
        except OSError:
            continue
    metadata = image.metadata()
    ticket = secrets.token_hex(16)
    path = assets / f"email-signature-preview-{ticket}"
    header = json.dumps({"account": name, "scope": scope, "image": metadata}).encode()
    write_instance_bytes(root, path, header + b"\n" + image.data)
    return ticket, metadata


def read_preview(root: Path, name: str, scope: str, ticket: str) -> SignatureImage:
    message = "A prévia expirou ou pertence a outra sessão. Selecione e recorte a imagem novamente."
    require(isinstance(ticket, str) and re.fullmatch(r"[a-f0-9]{32}", ticket) is not None, "invalid_signature_preview", message)
    path = root / "tmp" / "web-ui" / f"email-signature-preview-{ticket}"
    try:
        if path.is_symlink() or time.time() - path.stat().st_mtime > PREVIEW_SECONDS:
            raise OSError()
        with path.open("rb") as stream:
            value = json.loads(stream.readline(1024))
            data = stream.read(signature_image_limits()["max_kib"] * 1024 + 1)
    except (OSError, ValueError) as error:
        raise EmailError("invalid_signature_preview", message) from error
    require(value["account"] == name and value["scope"] == scope, "invalid_signature_preview", message)
    metadata = value["image"]
    validate_signature({"image": metadata})
    image = SignatureImage(data, metadata["type"], metadata["width"], metadata["height"])
    require(image.metadata() == metadata, "invalid_signature_preview", message)
    return image

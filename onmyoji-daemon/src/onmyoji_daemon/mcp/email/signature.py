"""Configuração e ativos privados da assinatura SMTP de uma conta."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re

from ...config_publication import write_instance_bytes
from .contracts import EmailError, require


LIMITS = {"max_width": (600, 1200), "max_height": (200, 600), "max_kib": (120, 256)}
MAX_UPLOAD = 1024 * 1024
MAX_PIXELS = 20_000_000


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


def validate_signature(value: dict) -> None:
    """Valida os limites e a referência interna sem aceitar caminhos fornecidos pela interface."""
    require(isinstance(value, dict) and set(value) <= {"text", "image", "image_offset", *LIMITS},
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
    if "image" in value:
        image = value["image"]
        require(isinstance(image, dict) and set(image) == {"sha256", "type", "width", "height", "bytes"}
                and isinstance(image["sha256"], str) and bool(re.fullmatch(r"[a-f0-9]{64}", image["sha256"]))
                and image["type"] in ("jpeg", "png"), "invalid_signature", "Referência da imagem de assinatura inválida.")
        for key, limit in (("width", "max_width"), ("height", "max_height"), ("bytes", "max_kib")):
            cap = value.get(limit, LIMITS[limit][0]) * (1024 if key == "bytes" else 1)
            require(type(image[key]) is int and 0 < image[key] <= cap, "invalid_signature", "Imagem de assinatura fora dos limites configurados.")


def normalize_image(data: bytes, limits: dict) -> SignatureImage:
    """Redimensiona proporcionalmente e regrava os pixels sem metadados ou conteúdo ativo."""
    require(0 < len(data) <= MAX_UPLOAD, "signature_image_too_large", "A imagem preparada para envio deve ter até 1 MiB.")
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as error:
        raise EmailError("runtime_not_ready", "Prepare o runtime MCP para instalar Pillow e salvar a imagem.") from error
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as source:
            require(source.width * source.height <= MAX_PIXELS and getattr(source, "n_frames", 1) == 1,
                    "invalid_signature_image", "Use uma imagem estática de até 20 megapixels.")
            image = ImageOps.exif_transpose(source)
            transparent = "A" in image.getbands() or "transparency" in image.info
            image = image.convert("RGBA" if transparent else "RGB")
            image.info.clear()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        raise EmailError("invalid_signature_image", "Não foi possível abrir a imagem. Use PNG, JPEG ou WebP.") from error
    image.thumbnail((limits["max_width"], limits["max_height"]), Image.Resampling.LANCZOS)
    subtype = "png" if transparent else "jpeg"
    options = {"optimize": True} if transparent else {"optimize": True, "quality": 85}
    while True:
        output = BytesIO()
        image.save(output, format=subtype.upper(), **options)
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

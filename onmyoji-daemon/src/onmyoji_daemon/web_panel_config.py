"""Configuração da escuta HTTPS do painel supervisionado."""

from dataclasses import dataclass
from pathlib import Path
import tomllib


@dataclass(frozen=True)
class PanelServiceConfig:
    """Define a porta de loopback e o par PEM opcional da origem HTTPS."""

    port: int = 39394
    certificate: Path | None = None
    key: Path | None = None

    @classmethod
    def load(cls, root: Path) -> "PanelServiceConfig":
        """Lê config.toml. Configuração inválida impede a partida do painel."""
        path = root / "configs/daemon/services/web-ui/config.toml"
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        port = values.get("port", cls.port)
        certificate, key = values.get("certificate"), values.get("key")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Informe uma porta HTTPS válida em configs/daemon/services/web-ui/config.toml.")
        if certificate is None and key is None:
            return cls(port)
        if not all(isinstance(value, str) and value.strip() for value in (certificate, key)):
            raise ValueError("Configure certificate e key juntos no painel HTTPS.")
        return cls(port, root / certificate, root / key)

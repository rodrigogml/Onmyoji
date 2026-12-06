"""Erros operacionais do catálogo de hosts."""


class PublicHostError(ValueError):
    """Expõe um código estável para os consumidores do catálogo."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

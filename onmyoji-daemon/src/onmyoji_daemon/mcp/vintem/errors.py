"""Erros da integração Vintém que podem ser publicados pelo MCP e portal."""


class VintemError(ValueError):
    """Informa uma falha com mensagem segura e dados úteis para recuperação."""

    def __init__(self, code: str, message: str, *, status: int | None = None, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}

    def as_dict(self) -> dict:
        result = {"code": self.code, "message": str(self)}
        if self.status is not None:
            result["status"] = self.status
        if self.details:
            result["details"] = self.details
        return result

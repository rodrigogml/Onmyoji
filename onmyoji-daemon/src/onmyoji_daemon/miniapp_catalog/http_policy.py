"""Política de origem aplicada no serviço Mini Apps e pelo proxy da Web UI."""

APP_CSP = (
    "sandbox allow-scripts allow-forms; default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; frame-src 'none'; "
    "object-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'self'"
)
DEDICATED_APP_MOUNT = "/hosted-app"

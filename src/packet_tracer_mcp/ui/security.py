"""Token, Host, Origin, and response-header policy for the local UI."""

from __future__ import annotations

import hmac
from dataclasses import dataclass

TOKEN_HEADER = "X-UI-Token"

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "connect-src 'self'; "
        "img-src 'self' data:; "
        "frame-ancestors 'none'; "
        "base-uri 'none'; "
        "form-action 'self'"
    ),
}


@dataclass(frozen=True)
class UISecurity:
    """Strict local-only policy for a single UI server instance."""

    host: str
    port: int
    token: str

    @property
    def allowed_hosts(self) -> set[str]:
        return {
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
        }

    @property
    def allowed_origins(self) -> set[str]:
        return {
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
        }

    def host_allowed(self, host: str | None) -> bool:
        if not host:
            return False
        return host.strip().lower() in self.allowed_hosts

    def origin_allowed(self, origin: str | None) -> bool:
        if origin is None:
            return True
        normalized = origin.strip().lower().rstrip("/")
        return normalized in self.allowed_origins

    def token_matches(self, provided: str | None) -> bool:
        if not provided:
            return False
        return hmac.compare_digest(provided, self.token)

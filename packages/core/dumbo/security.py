"""Local API security for the Dumbo sidecar.

"localhost is not a boundary": any web page open in the user's browser can
send requests to ``127.0.0.1`` (CSRF), and DNS rebinding lets a hostile page
read the replies. Anything on the machine can also just connect. The sidecar
can read memories and, soon, act on the user's behalf, so every request must
prove it came from Dumbo's own shell.

Three independent checks (defence in depth, all fail closed):

1. **Host allow-list** — defeats DNS rebinding (the browser sends the
   attacker's hostname in ``Host``).
2. **Origin allow-list** — a browser-initiated request always carries
   ``Origin``; only Dumbo's own webview origins are accepted. Non-browser
   clients (Rust ``reqwest``, Flutter ``http``, curl) send none.
3. **Per-launch bearer token** — random, handed to the sidecar by the process
   that launched it, required on every route except the health probe.

Implemented as a *pure ASGI* middleware so streaming responses (SSE) are
never buffered.
"""

from __future__ import annotations

import hmac
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})

# Origins of Dumbo's own webviews (Tauri on macOS/Linux and Windows, Vite dev server).
DEFAULT_ALLOWED_ORIGINS = frozenset(
    {
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }
)

# Reachable without a token: a liveness probe that reveals nothing sensitive.
PUBLIC_ROUTES = frozenset({("GET", "/api/health")})

MIN_TOKEN_LENGTH = 16
TOKEN_FILE_NAME = "sidecar.token"


@dataclass
class SecuritySettings:
    token: str
    allowed_hosts: set[str] = field(default_factory=lambda: set(LOOPBACK_HOSTS))
    allowed_origins: set[str] = field(default_factory=lambda: set(DEFAULT_ALLOWED_ORIGINS))

    def __post_init__(self) -> None:
        if len(self.token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"API token must be at least {MIN_TOKEN_LENGTH} characters")


def host_only(host_header: str) -> str:
    """``"127.0.0.1:8765"`` → ``"127.0.0.1"``; ``"[::1]:8765"`` → ``"[::1]"``."""
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    return host.split(":", 1)[0]


def load_or_create_token(data_dir: Path) -> tuple[str, str]:
    """Return ``(token, source)``.

    ``DUMBO_API_TOKEN`` wins (the desktop shell sets it per launch and keeps it
    in memory only). Otherwise — e.g. a developer running the sidecar by hand —
    a random token is generated and written to ``<data_dir>/sidecar.token``
    with owner-only permissions so local tools can read it.
    """
    env_token = os.getenv("DUMBO_API_TOKEN", "").strip()
    if env_token:
        return env_token, "env"

    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / TOKEN_FILE_NAME
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)
    os.chmod(path, 0o600)  # in case the file pre-existed with looser permissions
    return token, str(path)


def settings_from_env(data_dir: Path) -> tuple[SecuritySettings, str]:
    token, source = load_or_create_token(data_dir)
    settings = SecuritySettings(token=token)
    extra_hosts = os.getenv("DUMBO_ALLOWED_HOSTS", "")
    settings.allowed_hosts |= {h.strip().lower() for h in extra_hosts.split(",") if h.strip()}
    extra_origins = os.getenv("DUMBO_ALLOWED_ORIGINS", "")
    settings.allowed_origins |= {o.strip() for o in extra_origins.split(",") if o.strip()}
    return settings, source


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key == name:
            return value.decode("latin-1")
    return None


def extract_token(scope: Scope) -> str | None:
    auth = _header(scope, b"authorization")
    if auth and auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return _header(scope, b"x-dumbo-token")


async def _deny(scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str) -> None:
    response = JSONResponse({"error": {"code": code, "message": message}}, status_code=status)
    await response(scope, receive, send)


class LocalGuardMiddleware:
    """Reject requests that don't come from Dumbo's own shell."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return

        settings: SecuritySettings | None = getattr(scope["app"].state, "security", None)
        if scope["type"] != "http" or settings is None:
            # Fail closed: no settings configured, or an unsupported protocol (websocket).
            if scope["type"] == "http":
                await _deny(scope, receive, send, 503, "not_configured", "Security is not configured")
            else:
                await send({"type": "websocket.close", "code": 1008})
            return

        host = _header(scope, b"host")
        if not host or host_only(host) not in settings.allowed_hosts:
            await _deny(scope, receive, send, 403, "bad_host", "Host not allowed")
            return

        origin = _header(scope, b"origin")
        if origin is not None and origin not in settings.allowed_origins:
            await _deny(scope, receive, send, 403, "bad_origin", "Origin not allowed")
            return

        if (scope["method"], scope["path"]) not in PUBLIC_ROUTES:
            provided = extract_token(scope)
            if not provided or not hmac.compare_digest(provided.encode(), settings.token.encode()):
                await _deny(scope, receive, send, 401, "unauthorized", "Missing or invalid token")
                return

        await self.app(scope, receive, send)

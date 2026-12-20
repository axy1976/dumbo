"""Phone access: opt-in, pinned TLS, one revocable token per device.

The main API never leaves loopback. Turning phone access on starts a *second* listener that
serves the same app through a narrow window:

* **TLS only**, with a self-signed certificate that lives in Dumbo's data dir. Nobody is asked to
  trust a CA: the phone *pins* the certificate's SHA-256 fingerprint when it pairs.
* **A short-lived, single-use pairing code** shown on the desktop. Its last 8 characters are the
  first 40 bits of the certificate's fingerprint, so a phone that types the code checks that it
  reached *this* computer before it sends the secret half. Five wrong guesses burn the code.
* **One token per device**, random, stored only as a SHA-256 hash, revocable at any time (takes
  effect on the very next request).
* **An allow-list of routes.** A phone can chat, read the history, and use reminders and the
  brief. It cannot reach approvals, actions, memories, documents, settings, or this module's own
  desktop-only routes; those answer 404 whatever token is presented.
* The phone's credentials never reach the main app: the gateway removes the phone's
  ``Authorization``/``Host``/``Origin``/cookies and substitutes the app's own loopback identity
  before handing the request over, in-process (no proxy hop, so streaming is untouched).

Everything here fails closed. Off by default (``DUMBO_PHONE=1`` or the desktop switch turns it on
for the session). Plain HTTP on the phone port is not served at all.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_DEVICES = 8
NAME_MAX = 40
CODE_LEN = 8
PIN_LEN = 8
CODE_TTL_SECONDS = 180
CODE_MAX_FAILURES = 5
LAST_SEEN_EVERY = 60  # seconds: don't write the database on every request
MAX_BODY = 64 * 1024
MAX_PAIR_BODY = 4 * 1024
DEFAULT_PORT = 8766
# Forward-secret AEAD suites only (what an EC certificate can serve). uvicorn's own default is the
# legacy-sounding "TLSv1" selector, so the policy is stated here instead of inherited.
TLS12_CIPHERS = "ECDHE+AESGCM:ECDHE+CHACHA20"
TOKEN_PREFIX = "dmb_"

# Crockford base32: no I, L, O, U (so nothing is mistaken for 1 or 0 when read off a screen).
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DIGITS = re.compile(r"[0-9]+")


class PhoneError(RuntimeError):
    """Phone access can't do that; the message is meant for the person."""


# ── Device tokens ────────────────────────────────────────────────────────


@dataclass
class Device:
    id: str
    name: str
    created_at: float
    last_seen: float | None

    def as_dict(self) -> dict:
        iso = lambda t: None if t is None else datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        return {"id": self.id, "name": self.name, "created_at": iso(self.created_at), "last_seen": iso(self.last_seen)}


def clean_name(name: str | None) -> str:
    n = re.sub(r"\s+", " ", _CTRL_RE.sub(" ", name or "")).strip()
    return n[:NAME_MAX].strip() or "Phone"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class DeviceStore:
    """Paired phones. A token is shown once, at pairing, and kept only as a hash."""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        os.chmod(self.path, 0o600)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, name TEXT NOT NULL, "
                "token_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, last_seen REAL)"
            )
            self.conn.commit()

    def add(self, name: str | None) -> tuple[Device, str]:
        """Create a device; returns it with its token (the only time the token exists in the clear)."""
        with self._lock:
            if self.conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] >= MAX_DEVICES:
                raise PhoneError(f"{MAX_DEVICES} phones are already paired. Remove one first.")
            token = TOKEN_PREFIX + secrets.token_urlsafe(32)
            dev = Device("dev_" + secrets.token_hex(6), clean_name(name), self.clock(), None)
            self.conn.execute(
                "INSERT INTO devices (id, name, token_hash, created_at, last_seen) VALUES (?, ?, ?, ?, NULL)",
                (dev.id, dev.name, _hash(token), dev.created_at),
            )
            self.conn.commit()
            return dev, token

    def authenticate(self, token: str | None) -> Device | None:
        if not token or len(token) > 200:
            return None
        h = _hash(token)
        with self._lock:
            row = self.conn.execute("SELECT * FROM devices WHERE token_hash = ?", (h,)).fetchone()
            if row is None or not hmac.compare_digest(row["token_hash"], h):
                return None
            now = self.clock()
            if row["last_seen"] is None or now - row["last_seen"] >= LAST_SEEN_EVERY:
                self.conn.execute("UPDATE devices SET last_seen = ? WHERE id = ?", (now, row["id"]))
                self.conn.commit()
                seen = now
            else:
                seen = row["last_seen"]
            return Device(row["id"], row["name"], row["created_at"], seen)

    def list(self) -> list[Device]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM devices ORDER BY created_at ASC").fetchall()
        return [Device(r["id"], r["name"], r["created_at"], r["last_seen"]) for r in rows]

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            n = self.conn.execute("DELETE FROM devices WHERE id = ?", (device_id,)).rowcount
            self.conn.commit()
        return n > 0

    def close(self) -> None:
        with self._lock:
            self.conn.close()


# ── Pairing codes ────────────────────────────────────────────────────────


def normalise_code(text: str | None) -> str:
    """What was typed → the canonical form (case, dashes and spaces don't matter; O→0, I/L→1)."""
    t = re.sub(r"[^0-9A-Za-z]", "", text or "").upper()
    return t.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))


def _b32(data: bytes, length: int) -> str:
    n = int.from_bytes(data, "big")
    bits = len(data) * 8
    out = []
    for i in range(length):
        shift = bits - 5 * (i + 1)
        out.append(ALPHABET[(n >> shift) & 31])
    return "".join(out)


def pin_of(fingerprint_hex: str) -> str:
    """The first 40 bits of the certificate's SHA-256, as 8 characters of the pairing code."""
    return _b32(bytes.fromhex(fingerprint_hex)[:5], PIN_LEN)


def format_pairing_code(code: str, fingerprint_hex: str) -> str:
    raw = code + pin_of(fingerprint_hex)
    return "-".join(raw[i : i + 4] for i in range(0, len(raw), 4))


class PairingCodes:
    """At most one live code. Single use, short life, five wrong guesses and it is gone."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._code: str | None = None
        self._expires = 0.0
        self._failures = 0
        self._lock = threading.Lock()

    def new(self) -> str:
        with self._lock:
            self._code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            self._expires = self.clock() + CODE_TTL_SECONDS
            self._failures = 0
            return self._code

    def expires_in(self) -> int:
        with self._lock:
            if self._code is None:
                return 0
            return max(0, int(self._expires - self.clock()))

    def clear(self) -> None:
        with self._lock:
            self._code = None

    def redeem(self, given: str | None) -> bool:
        with self._lock:
            if self._code is None or self.clock() >= self._expires:
                self._code = None
                return False
            if not hmac.compare_digest(normalise_code(given)[:CODE_LEN].ljust(CODE_LEN, "#"), self._code):
                self._failures += 1
                if self._failures >= CODE_MAX_FAILURES:
                    self._code = None
                return False
            self._code = None  # single use
            return True


# ── The certificate ──────────────────────────────────────────────────────


def ensure_cert(directory: Path) -> tuple[Path, Path, str]:
    """``(cert.pem, key.pem, sha256-hex of the DER certificate)``; created once, then reused so the
    fingerprint a phone has pinned stays valid across launches."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError:  # pragma: no cover - depends on the install
        raise PhoneError("Phone access needs the 'cryptography' package (pip install 'dumbo-core[phone]').") from None

    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    if cert_path.exists() and key_path.exists():
        try:
            cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
            if cert.not_valid_after_utc > datetime.now(timezone.utc) + timedelta(days=30):
                return cert_path, key_path, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
        except ValueError:
            pass  # unreadable or expiring: make a new one (phones must pair again)

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Dumbo")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    for path, data in (
        (key_path, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())),
        (cert_path, cert.public_bytes(serialization.Encoding.PEM)),
    ):
        fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)
    return cert_path, key_path, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def lan_addresses() -> list[str]:
    """Addresses a phone on the same network could try (for display only)."""
    found: list[str] = []

    def add(ip: str) -> None:
        if ip and not ip.startswith(("127.", "169.254.", "0.")) and ip not in found:
            found.append(ip)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # a documentation address; connecting a UDP socket sends nothing
            add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except OSError:
        pass
    return found


WILDCARD_HOSTS = ("", "0.0.0.0", "::")  # noqa: S104 - listed only to recognise them


def reachable_addresses(host: str) -> list[str]:
    """What to show a person as "type this on your phone", given what the listener is bound to.

    Bound to every interface: this computer's network addresses. Bound to one address (including
    loopback, which only this computer can reach): that address, and nothing it can't actually be
    reached at. Showing a Wi-Fi address for a listener that only answers on 127.0.0.1 would send the
    person off to type something that can never work.
    """
    host = (host or "").strip()
    if host in WILDCARD_HOSTS:
        return lan_addresses()
    return [host]


# ── The gateway ──────────────────────────────────────────────────────────

# What a paired phone may call. Everything else is a 404 whatever token it carries.
_RID = r"rem_[a-z0-9]{1,40}"
PHONE_ROUTES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (m, re.compile(p))
    for m, p in (
        ("POST", r"/api/chat"),
        ("POST", r"/api/chat/stream"),
        ("GET", r"/api/history"),
        ("GET", r"/api/brief"),
        ("GET", r"/api/reminders"),
        ("GET", r"/api/reminders/due"),
        ("POST", r"/api/reminders/parse"),
        ("POST", r"/api/reminders"),
        ("POST", rf"/api/reminders/{_RID}/done"),
        ("POST", rf"/api/reminders/{_RID}/snooze"),
        ("DELETE", rf"/api/reminders/{_RID}"),
    )
)
PUBLIC_PHONE_ROUTES = frozenset({("GET", "/api/health")})
_STRIP_HEADERS = frozenset({b"authorization", b"host", b"origin", b"cookie", b"forwarded", b"x-forwarded-for",
                            b"x-forwarded-host", b"x-forwarded-proto", b"x-real-ip"})


def _header(scope: Scope, name: bytes) -> str | None:
    for k, v in scope["headers"]:
        if k.lower() == name:
            return v.decode("latin-1")
    return None


def _bearer(scope: Scope) -> str | None:
    value = _header(scope, b"authorization")
    if value and value[:7].lower() == "bearer ":
        return value[7:].strip()
    return None  # never from the query string: URLs end up in logs


class _Limiter:
    """Too many bad attempts from one address → refuse everything from it for a while."""

    def __init__(self, max_failures: int = 10, window: float = 60.0, clock: Callable[[], float] = time.time) -> None:
        self.max, self.window, self.clock = max_failures, window, clock
        self._fails: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str) -> deque[float]:
        q = self._fails.setdefault(key, deque())
        cutoff = self.clock() - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key)) >= self.max

    def fail(self, key: str) -> None:
        with self._lock:
            if len(self._fails) > 2048:  # an address-scan must not grow this without bound
                self._fails.clear()
            self._prune(key).append(self.clock())


async def _reply(scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str) -> None:
    await JSONResponse({"error": {"code": code, "message": message}}, status_code=status)(scope, receive, send)


class _Capped:
    """Receive wrapper that ends the request (as a disconnect) once the body is over the limit."""

    def __init__(self, receive: Receive, limit: int) -> None:
        self.receive, self.limit, self.total = receive, limit, 0

    async def __call__(self) -> Message:
        msg = await self.receive()
        if msg["type"] == "http.request":
            self.total += len(msg.get("body", b""))
            if self.total > self.limit:
                return {"type": "http.disconnect"}
        return msg


class PhoneGateway:
    """ASGI wrapper served on the phone port. See the module docstring."""

    def __init__(
        self,
        app: ASGIApp,
        devices: DeviceStore,
        codes: PairingCodes,
        launch_token: Callable[[], str],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.app, self.devices, self.codes, self.launch_token = app, devices, codes, launch_token
        self.limiter = _Limiter(clock=clock)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return

        method, path = scope["method"], scope["path"]
        client = (scope.get("client") or ("?", 0))[0]

        if _header(scope, b"origin") is not None:  # a web page, not the Dumbo app
            await _reply(scope, receive, send, 403, "bad_origin", "Not allowed")
            return
        if self.limiter.blocked(client):
            await _reply(scope, receive, send, 429, "slow_down", "Too many attempts. Try again in a minute.")
            return

        if (method, path) == ("POST", "/api/pair"):
            await self._pair(scope, receive, send, client)
            return

        if (method, path) not in PUBLIC_PHONE_ROUTES:
            if not any(m == method and p.fullmatch(path) for m, p in PHONE_ROUTES):
                await _reply(scope, receive, send, 404, "not_found", "Not found")
                return
            if self.devices.authenticate(_bearer(scope)) is None:
                self.limiter.fail(client)
                await _reply(scope, receive, send, 401, "unauthorized", "Missing or invalid token")
                return
            declared = _header(scope, b"content-length")
            if declared is not None and (not _DIGITS.fullmatch(declared) or int(declared) > MAX_BODY):
                await _reply(scope, receive, send, 413, "too_large", "Request too large")
                return
            receive = _Capped(receive, MAX_BODY)

        headers = [(k, v) for k, v in scope["headers"] if k.lower() not in _STRIP_HEADERS]
        headers.append((b"host", b"127.0.0.1"))
        if (method, path) not in PUBLIC_PHONE_ROUTES:
            headers.append((b"authorization", b"Bearer " + self.launch_token().encode()))
        await self.app({**scope, "headers": headers}, receive, send)

    async def _pair(self, scope: Scope, receive: Receive, send: Send, client: str) -> None:
        declared = _header(scope, b"content-length")
        if declared is not None and (not _DIGITS.fullmatch(declared) or int(declared) > MAX_PAIR_BODY):
            await _reply(scope, receive, send, 413, "too_large", "Request too large")
            return
        body = b""
        while True:
            msg = await receive()
            if msg["type"] != "http.request":
                return
            body += msg.get("body", b"")
            if len(body) > MAX_PAIR_BODY:
                await _reply(scope, receive, send, 413, "too_large", "Request too large")
                return
            if not msg.get("more_body"):
                break
        try:
            data = json.loads(body or b"null")
        except ValueError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("code"), str):
            await _reply(scope, receive, send, 400, "bad_request", "Send the pairing code.")
            return
        name = data.get("name")
        if not self.codes.redeem(data["code"]):
            self.limiter.fail(client)
            await _reply(scope, receive, send, 403, "bad_code", "That code didn't work. Make a new one on the computer.")
            return
        try:
            device, token = self.devices.add(name if isinstance(name, str) else None)
        except PhoneError as exc:
            await _reply(scope, receive, send, 409, "full", str(exc))
            return
        await JSONResponse({"token": token, "device": device.as_dict()}, status_code=201)(scope, receive, send)


# ── Running it ───────────────────────────────────────────────────────────


class PhoneAccess:
    """Owns the devices, the pairing code and (while enabled) the listener."""

    def __init__(self, data_dir: Path, app: ASGIApp, launch_token: Callable[[], str]) -> None:
        self.dir = Path(data_dir) / "phone"
        self.app, self.launch_token = app, launch_token
        self.codes = PairingCodes()
        self._devices: DeviceStore | None = None
        self._server = None
        self._thread: threading.Thread | None = None
        self.port: int | None = None
        self.host: str | None = None
        self.fingerprint: str | None = None
        self._lock = threading.Lock()
        self._op = threading.Lock()  # one enable/disable at a time

    @property
    def devices(self) -> DeviceStore:
        with self._lock:
            if self._devices is None:
                self.dir.mkdir(parents=True, exist_ok=True)
                os.chmod(self.dir, 0o700)
                self._devices = DeviceStore(self.dir / "devices.db")
            return self._devices

    @property
    def enabled(self) -> bool:
        return self._server is not None

    def enable(self, host: str = "0.0.0.0", port: int = DEFAULT_PORT) -> None:  # noqa: S104 - the whole point, opt-in
        import uvicorn

        with self._op:
            self._enable(uvicorn, host, port)

    def _enable(self, uvicorn, host: str, port: int) -> None:
        if self._server is not None:
            return
        cert, key, fp = ensure_cert(self.dir)
        gateway = PhoneGateway(self.app, self.devices, self.codes, self.launch_token)
        config = uvicorn.Config(
            gateway, host=host, port=port, ssl_certfile=str(cert), ssl_keyfile=str(key),
            log_level="warning", lifespan="off", access_log=False, server_header=False,
            timeout_graceful_shutdown=2,
            ssl_ciphers=TLS12_CIPHERS,  # TLS 1.3 suites are always on; this is the TLS 1.2 fallback list
        )
        server = uvicorn.Server(config)
        def serve() -> None:
            try:
                server.run()
            except SystemExit:  # uvicorn exits (rather than raises) when it can't bind
                pass

        thread = threading.Thread(target=serve, daemon=True, name="phone-gateway")
        thread.start()
        deadline = time.time() + 10
        while not server.started and thread.is_alive() and time.time() < deadline:
            time.sleep(0.02)
        if not server.started:
            server.should_exit = True
            raise PhoneError(f"Couldn't start phone access on port {port} (is something else using it?).")
        with self._lock:
            self._server, self._thread, self.fingerprint = server, thread, fp
            self.port = server.servers[0].sockets[0].getsockname()[1]
            self.host = host

    def disable(self) -> None:
        with self._op:
            self._disable()

    def _disable(self) -> None:
        with self._lock:
            server, thread = self._server, self._thread
            self._server = self._thread = None
            self.port = None
            self.host = None
        self.codes.clear()
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(10)

    def new_pairing(self) -> dict:
        if not self.enabled or self.fingerprint is None:
            raise PhoneError("Turn on phone access first.")
        return {
            "code": format_pairing_code(self.codes.new(), self.fingerprint),
            "expires_in": CODE_TTL_SECONDS,
            "port": self.port,
            "addresses": reachable_addresses(self.host or ""),
        }

    def status(self) -> dict:
        try:
            import cryptography  # noqa: F401

            available = True
        except ImportError:  # pragma: no cover
            available = False
        return {
            "available": available,
            "enabled": self.enabled,
            "port": self.port,
            "addresses": reachable_addresses(self.host or "") if self.enabled else [],
            "fingerprint": self.fingerprint if self.enabled else None,
            "pairing_expires_in": self.codes.expires_in(),
            "devices": [d.as_dict() for d in self.devices.list()],
        }

    def close(self) -> None:
        self.disable()
        with self._lock:
            if self._devices is not None:
                self._devices.close()
                self._devices = None

"""Password protection, signed media links and login throttling.

With SEMAR_PASSWORD unset the app is open (fine for 127.0.0.1). With it set,
every /api call needs `Authorization: Bearer <password>`, and media under
/files, /uploads and /factory needs a signed, expiring link that the API hands out.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

PASSWORD = os.environ.get("SEMAR_PASSWORD", "")
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("SEMAR_ALLOWED_ORIGINS", "").split(",") if o.strip()]
LINK_TTL = 6 * 3600  # signed media links stay valid for 6 hours

_SIGN_KEY = hashlib.sha256(b"semar-media:" + PASSWORD.encode()).digest() if PASSWORD else secrets.token_bytes(32)
PUBLIC_API = {"/api/health"}
MEDIA_PREFIXES = ("/files/", "/uploads/", "/factory/")

# Login throttling: at most MAX_FAILS wrong passwords per client per window.
MAX_FAILS, WINDOW = 10, 600
_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()


def auth_enabled() -> bool:
    return bool(PASSWORD)


def sign(path: str) -> str:
    """Return `path` with an expiring signature (unchanged when auth is off)."""
    if not PASSWORD or not path:
        return path
    exp = int(time.time()) + LINK_TTL
    sig = hmac.new(_SIGN_KEY, f"{path}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{path}?{urlencode({'exp': exp, 'sig': sig})}"


def _valid_signature(path: str, query: str) -> bool:
    q = parse_qs(query)
    try:
        exp = int(q.get("exp", ["0"])[0])
    except ValueError:
        return False
    sig = q.get("sig", [""])[0]
    if exp < time.time():
        return False
    good = hmac.new(_SIGN_KEY, f"{path}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, good)


def _client(request: Request) -> str:
    # Behind a Cloudflare Tunnel every request comes from cloudflared; Cloudflare
    # sets the real visitor address in this header.
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


def _throttled(client: str) -> bool:
    now = time.time()
    with _fails_lock:
        recent = [t for t in _fails.get(client, []) if now - t < WINDOW]
        _fails[client] = recent
        return len(recent) >= MAX_FAILS


def _record_fail(client: str) -> None:
    with _fails_lock:
        _fails.setdefault(client, []).append(time.time())


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not PASSWORD or request.method == "OPTIONS" or path in PUBLIC_API:
            return await call_next(request)

        if path.startswith(MEDIA_PREFIXES):
            if _valid_signature(path, request.url.query):
                return await call_next(request)
            return JSONResponse({"detail": "Link expired or invalid"}, status_code=403)

        if path.startswith("/api/"):
            client = _client(request)
            if _throttled(client):
                return JSONResponse({"detail": "Too many wrong passwords. Try again in 10 minutes."}, status_code=429)
            header = request.headers.get("authorization", "")
            token = header[7:] if header.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(token.encode(), PASSWORD.encode()):
                if token:  # count only real guesses, not a page loading before login
                    _record_fail(client)
                return JSONResponse({"detail": "Password required"}, status_code=401)

        return await call_next(request)

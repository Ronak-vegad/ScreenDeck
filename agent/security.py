"""Host/origin and Tailscale-network guards for remote API phases."""

from __future__ import annotations

import ipaddress
import os
import hashlib
import secrets
from collections import defaultdict, deque
from datetime import datetime, timezone
from threading import Lock
from urllib.parse import urlsplit

from fastapi import HTTPException, Request


TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def _allowed_hosts() -> set[str]:
    configured = os.environ.get("SCREENDECK_ALLOWED_HOSTS", "")
    return {host.strip().lower() for host in configured.split(",") if host.strip()}


def validate_host_origin(request: object) -> None:
    """Reject DNS-rebinding/cross-origin requests; configure tailnet host in env."""
    headers = request.headers
    host_header = headers.get("host", "").lower()
    try:
        hostname = urlsplit(f"//{host_header}").hostname or ""
    except ValueError:
        hostname = ""
    allowed = _allowed_hosts()
    client = request.client
    client_ip = client.host if client else ""
    loopback = client_ip in {"127.0.0.1", "::1", "testclient"}
    if not host_header or (hostname not in allowed and not (loopback and hostname in {"localhost", "127.0.0.1", "::1"})):
        raise HTTPException(status_code=403, detail="Host header is not allow-listed.")
    origin = headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        origin_host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"https", "http"} or origin_host not in allowed | {"localhost", "127.0.0.1"}:
            raise HTTPException(status_code=403, detail="Origin header is not allow-listed.")


def validate_client_network(request: object) -> None:
    if os.environ.get("SCREENDECK_ALLOW_REMOTE") != "1":
        return
    client = request.client
    client_ip = client.host if client else ""
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Client address could not be validated.") from exc
    if not address.is_loopback and address not in TAILSCALE_NET:
        raise HTTPException(status_code=403, detail="Only loopback or Tailscale clients are allowed.")


class RateLimiter:
    """Small in-memory per-client fixed-window limiter (single-process agent)."""

    def __init__(self, limit: int = 120, window_seconds: int = 60) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._requests: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, identity: str) -> None:
        now = datetime.now(timezone.utc).timestamp()
        with self._lock:
            entries = self._requests[identity]
            while entries and now - entries[0] >= self.window_seconds:
                entries.popleft()
            if len(entries) >= self.limit:
                raise HTTPException(status_code=429, detail="Rate limit exceeded.")
            entries.append(now)


def _credentials():
    try:
        import keyring

        return keyring
    except ImportError:
        return None


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def store_device_token(device_id: str, token: str) -> None:
    credentials = _credentials()
    if credentials is None:
        raise RuntimeError("keyring is required for device-token storage; install project dependencies.")
    credentials.set_password("ScreenDeck", f"device:{device_id}", token)


def get_device_token(device_id: str) -> str | None:
    credentials = _credentials()
    return credentials.get_password("ScreenDeck", f"device:{device_id}") if credentials else None


def delete_device_token(device_id: str) -> None:
    credentials = _credentials()
    if credentials:
        try:
            credentials.delete_password("ScreenDeck", f"device:{device_id}")
        except Exception:
            pass


def new_token() -> str:
    return secrets.token_urlsafe(32)
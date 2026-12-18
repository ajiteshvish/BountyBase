import http.client
import os
import socket
import time
import urllib.error
from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import urlparse

import certifi
from algosdk.error import AlgodHTTPError
from algosdk.v2client import algod
from app.config import (
    ALGOD_FALLBACK_SERVERS,
    ALGOD_PORT,
    ALGOD_SERVER,
    ALGOD_TOKEN,
    ALGOD_USER_AGENT,
)

T = TypeVar("T")

TRANSIENT_ALGOD_ERRORS = (
    http.client.RemoteDisconnected,
    TimeoutError,
    ConnectionResetError,
    socket.timeout,
    urllib.error.URLError,
)

FALLBACK_HTTP_STATUS_CODES = {403, 408, 429, 500, 502, 503, 504}
RETRYABLE_HTTP_STATUS_CODES = {408, 429, 500, 502, 503, 504}


def _format_algod_address(server: str, port: str) -> str:
    address = server.strip().rstrip("/")
    if not port:
        return address

    parsed = urlparse(address)
    if parsed.port is not None:
        return address

    if (parsed.scheme == "https" and port == "443") or (parsed.scheme == "http" and port == "80"):
        return address

    if "://" in address:
        return f"{address}:{port}"
    return address


def _build_algod_headers() -> dict[str, str]:
    return {
        "User-Agent": ALGOD_USER_AGENT,
        "Accept": "application/json",
    }


def _should_fallback_on_error(exc: Exception) -> bool:
    if isinstance(exc, TRANSIENT_ALGOD_ERRORS):
        return True
    if isinstance(exc, AlgodHTTPError):
        code = getattr(exc, "code", None)
        if code in FALLBACK_HTTP_STATUS_CODES:
            return True
        lowered = str(exc).lower()
        return "403" in lowered or "forbidden" in lowered
    return False


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, TRANSIENT_ALGOD_ERRORS):
        return True
    if isinstance(exc, AlgodHTTPError):
        return getattr(exc, "code", None) in RETRYABLE_HTTP_STATUS_CODES
    return False


class FallbackAlgodClient:
    """Proxy around AlgodClient that adds browser-safe headers and falls back across nodes on 403/5xx."""

    def __init__(self, clients: list[algod.AlgodClient]):
        if not clients:
            raise ValueError("At least one AlgodClient must be configured")
        self._clients = clients

    def __getattr__(self, name: str) -> Any:
        primary_attr = getattr(self._clients[0], name)
        if not callable(primary_attr):
            return primary_attr

        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            last_error: Exception | None = None
            for idx, client in enumerate(self._clients):
                method = getattr(client, name)
                try:
                    return method(*args, **kwargs)
                except Exception as exc:
                    last_error = exc
                    has_next = idx < len(self._clients) - 1
                    if has_next and _should_fallback_on_error(exc):
                        continue
                    raise

            assert last_error is not None
            raise last_error

        return _wrapped


def get_algod_client() -> FallbackAlgodClient:
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    headers = _build_algod_headers()

    seen_addresses: set[str] = set()
    clients: list[algod.AlgodClient] = []
    for raw_server in [ALGOD_SERVER, *ALGOD_FALLBACK_SERVERS]:
        if not raw_server:
            continue
        address = _format_algod_address(raw_server, ALGOD_PORT)
        if address in seen_addresses:
            continue
        seen_addresses.add(address)
        token = ALGOD_TOKEN if raw_server == ALGOD_SERVER else ""
        clients.append(algod.AlgodClient(token, address, headers=headers))

    return FallbackAlgodClient(clients)


algod_client = get_algod_client()


def algod_call_with_retry(
    operation_name: str,
    fn: Callable[[], T],
    attempts: int = 3,
    base_delay_seconds: float = 0.6,
) -> T:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:
            if not _is_retryable_error(exc):
                raise
            last_error = exc
            if attempt == attempts:
                break
            time.sleep(base_delay_seconds * attempt)

    assert last_error is not None
    raise RuntimeError(
        f"Algorand node request failed during {operation_name} after {attempts} attempts: {last_error}"
    ) from last_error

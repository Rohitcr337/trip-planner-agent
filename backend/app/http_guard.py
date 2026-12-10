"""Per-client request guards for public endpoints."""
from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Deque

from starlette.types import ASGIApp, Receive, Scope, Send

MAX_BODY_BYTES = 256 * 1024
RATE_LIMIT_WINDOW_SECONDS = 60 * 60
MAX_TRACKED_CLIENTS = 10_000
_PRUNE_EVERY_REQUESTS = 128

_RATE_LIMITS = {
    "/auth/register": ("register", "RATE_LIMIT_REGISTER_PER_HOUR", 5),
    "/auth/login": ("login", "RATE_LIMIT_LOGIN_PER_HOUR", 20),
    "/parse-trip": ("text", "RATE_LIMIT_TEXT_PER_HOUR", 60),
    "/ask": ("text", "RATE_LIMIT_TEXT_PER_HOUR", 60),
    "/plan": ("plan", "RATE_LIMIT_PLAN_PER_HOUR", 30),
    "/plan/intake": ("plan", "RATE_LIMIT_PLAN_PER_HOUR", 30),
}


def _limit_from_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def _header(scope: Scope, name: bytes) -> str | None:
    for header_name, header_value in scope.get("headers", []):
        if header_name.lower() == name:
            return header_value.decode("latin-1")
    return None


def client_address(scope: Scope) -> str:
    """Return the connection client, or the first proxy hop when explicitly trusted."""
    if os.getenv("TRUST_PROXY") == "1":
        forwarded = _header(scope, b"x-forwarded-for")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first
    client = scope.get("client")
    return client[0] if client else "unknown"


class SlidingWindowRateLimiter:
    """In-memory sliding-window counters bounded by client count and age."""

    def __init__(
        self,
        window_seconds: int = RATE_LIMIT_WINDOW_SECONDS,
        max_clients: int = MAX_TRACKED_CLIENTS,
        clock=time.monotonic,
    ) -> None:
        self._window_seconds = window_seconds
        self._max_clients = max_clients
        self._clock = clock
        self._lock = threading.Lock()
        self._clients: OrderedDict[str, Deque[float]] = OrderedDict()
        self._requests_since_prune = 0

    def check(self, key: str, limit: int) -> tuple[bool, int]:
        """Record one allowed request; return (allowed, retry_after_seconds)."""
        now = self._clock()
        with self._lock:
            self._requests_since_prune += 1
            if (
                self._requests_since_prune >= _PRUNE_EVERY_REQUESTS
                or len(self._clients) >= self._max_clients
            ):
                self._prune_expired(now)
                self._requests_since_prune = 0

            timestamps = self._clients.get(key)
            if timestamps is not None:
                self._clients.move_to_end(key)
                cutoff = now - self._window_seconds
                while timestamps and timestamps[0] <= cutoff:
                    timestamps.popleft()
                if not timestamps:
                    del self._clients[key]
                    timestamps = None

            if timestamps is None:
                if len(self._clients) >= self._max_clients:
                    self._evict_oldest(1)
                timestamps = deque()
                self._clients[key] = timestamps

            if len(timestamps) >= limit:
                retry_after = max(
                    1,
                    math.ceil(timestamps[0] + self._window_seconds - now),
                )
                return False, retry_after

            timestamps.append(now)
            return True, 0

    def _prune_expired(self, now: float) -> None:
        cutoff = now - self._window_seconds
        for key, timestamps in list(self._clients.items()):
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                del self._clients[key]

    def _evict_oldest(self, count: int) -> None:
        for _ in range(count):
            if not self._clients:
                return
            self._clients.popitem(last=False)

    def reset(self) -> None:
        with self._lock:
            self._clients.clear()
            self._requests_since_prune = 0

    def size(self) -> int:
        with self._lock:
            return len(self._clients)


_LIMITER = SlidingWindowRateLimiter()


def reset_rate_limiter() -> None:
    _LIMITER.reset()


def _retry_hint(seconds: int) -> str:
    if seconds < 60:
        return "less than a minute"
    minutes = math.ceil(seconds / 60)
    return f"about {minutes} minute" if minutes == 1 else f"about {minutes} minutes"


def _content_length(scope: Scope) -> int | None:
    raw = _header(scope, b"content-length")
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


class RequestGuardMiddleware:
    """ASGI middleware for rate limits and the global request body cap."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        rate_decision = self._rate_limit_decision(scope)
        if rate_decision is not None:
            allowed, retry_after = rate_decision
            if not allowed:
                await self._json(
                    send,
                    429,
                    f"Too many requests. Please try again in {_retry_hint(retry_after)}.",
                    headers={"Retry-After": str(retry_after)},
                )
                return

        content_length = _content_length(scope)
        if content_length is not None and content_length > MAX_BODY_BYTES:
            await self._body_too_large(send)
            return

        messages = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            total += len(message.get("body", b""))
            if total > MAX_BODY_BYTES:
                await self._body_too_large(send)
                return
            messages.append(message)
            if not message.get("more_body"):
                break

        index = 0

        async def replay_receive() -> dict:
            nonlocal index
            if index < len(messages):
                message = messages[index]
                index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)

    def _rate_limit_decision(self, scope: Scope) -> tuple[bool, int] | None:
        if scope.get("method") != "POST":
            return None
        rule = _RATE_LIMITS.get(scope.get("path", ""))
        if rule is None:
            return None
        bucket, env_name, default = rule
        limit = _limit_from_env(env_name, default)
        key = f"{bucket}:{client_address(scope)}"
        return _LIMITER.check(key, limit)

    async def _json(
        self,
        send: Send,
        status_code: int,
        detail: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps({"detail": detail}, separators=(",", ":")).encode("utf-8")
        raw_headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ]
        for name, value in (headers or {}).items():
            raw_headers.append((name.lower().encode("ascii"), str(value).encode("ascii")))
        await send({"type": "http.response.start", "status": status_code, "headers": raw_headers})
        await send({"type": "http.response.body", "body": body})

    async def _body_too_large(self, send: Send) -> None:
        await self._json(
            send,
            413,
            "Request body is too large. Please send less than 256 KB.",
        )

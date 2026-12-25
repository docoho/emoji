from __future__ import annotations

import heapq
import logging
import time
from collections import defaultdict
from functools import lru_cache
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)
from threading import Lock
from typing import Any, Optional, Union

from fastapi import HTTPException, Request, status

from .config import settings
from .redis_client import create_redis_client

logger = logging.getLogger(__name__)

DEFAULT_LIMIT_DETAIL = "Too many requests. Please try again later."


def _parse_ip(value: str) -> Optional[Union[IPv4Address, IPv6Address]]:
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    # Dual-stack sockets report IPv4 peers as ::ffff:a.b.c.d.
    return getattr(address, "ipv4_mapped", None) or address


@lru_cache(maxsize=8)
def _parse_networks(entries: tuple[str, ...]) -> tuple[Union[IPv4Network, IPv6Network], ...]:
    return tuple(ip_network(entry, strict=False) for entry in entries)


def _is_trusted_proxy(address: Union[IPv4Address, IPv6Address]) -> bool:
    # Read at call time so changing the setting doesn't require new limiters.
    return any(address in network for network in _parse_networks(tuple(settings.trusted_proxy_ips)))


class RateLimiter:
    """Rate limiter keyed by client IP or any other string, in memory or Redis."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: int,
        max_entries: int = 10_000,
        cleanup_interval: int = 100,
        name: str = "default",
        redis_url: Optional[str] = None,
        redis_client: Any = None,
        detail: str = DEFAULT_LIMIT_DETAIL,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_entries = max_entries
        self.cleanup_interval = cleanup_interval
        self.name = name
        self.detail = detail
        self._redis_url = settings.redis_url if redis_url is None else redis_url
        self._redis_client = redis_client
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._check_count: int = 0
        self._lock = Lock()

    @property
    def uses_redis(self) -> bool:
        return bool(self._redis_url or self._redis_client is not None)

    def _get_redis_client(self) -> Any:
        if self._redis_client is None:
            self._redis_client = create_redis_client(self._redis_url)
        return self._redis_client

    def _client_ip(self, request: Request) -> str:
        """Resolve the nearest client address that isn't one of our own proxies.

        Each proxy appends the peer it saw to X-Forwarded-For, so only the right
        end is trustworthy; anything further left may be forged by the client.
        """
        peer = (request.client.host if request.client else None) or "unknown"
        client = _parse_ip(peer)
        if client is None:
            return peer
        if not _is_trusted_proxy(client):
            return str(client)

        # Some proxies append to the header, others add another header line.
        forwarded_for = ",".join(
            value for name, value in request.headers.items() if name.lower() == "x-forwarded-for"
        )
        for hop in reversed(forwarded_for.split(",")):
            address = _parse_ip(hop)
            if address is None:
                break
            client = address
            if not _is_trusted_proxy(address):
                break
        return str(client)

    def _cleanup_stale(self) -> None:
        """Remove keys with no recent hits within the current window."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        stale_keys = [
            key for key, hits in self._hits.items()
            if not hits or max(hits) < cutoff
        ]
        for key in stale_keys:
            del self._hits[key]

    def _evict_if_full(self) -> None:
        """Drop the oldest entries beyond max_entries."""
        excess = len(self._hits) - self.max_entries
        if excess <= 0:
            return
        oldest_keys = heapq.nsmallest(
            excess,
            self._hits,
            key=lambda key: min(self._hits[key]) if self._hits[key] else float("inf"),
        )
        for key in oldest_keys:
            del self._hits[key]

    def _too_many_requests(self) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=self.detail,
        )

    def _redis_key(self, key: str) -> str:
        bucket = int(time.time() // self.window_seconds)
        return f"emoji:rate:{self.name}:{key}:{bucket}"

    def _hit_redis(self, key: str) -> None:
        client = self._get_redis_client()
        if client is None:
            return
        redis_key = self._redis_key(key)
        count = int(client.incr(redis_key))
        if count == 1:
            client.expire(redis_key, self.window_seconds * 2)
        if count > self.max_requests:
            raise self._too_many_requests()

    def check(self, request: Request) -> None:
        """Count one request against the caller's IP."""
        self.hit(self._client_ip(request))

    def hit(self, key: str) -> None:
        """Count one attempt for ``key``, raising 429 once its window is full."""
        if self.uses_redis:
            self._hit_redis(key)
            return

        now = time.monotonic()
        cutoff = now - self.window_seconds

        # Endpoints run in a thread pool, so counting must be atomic.
        with self._lock:
            # Prune expired entries for this key
            self._hits[key] = [t for t in self._hits[key] if t > cutoff]

            if len(self._hits[key]) >= self.max_requests:
                raise self._too_many_requests()

            self._hits[key].append(now)

            # Periodic cleanup to prevent unbounded growth
            self._check_count += 1
            if self._check_count >= self.cleanup_interval:
                self._check_count = 0
                self._cleanup_stale()
                self._evict_if_full()

    def clear(self, key: str) -> None:
        """Forget the attempts recorded for ``key`` in the current window."""
        if self.uses_redis:
            client = self._get_redis_client()
            if client is not None:
                client.delete(self._redis_key(key))
            return
        with self._lock:
            self._hits.pop(key, None)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._check_count = 0


# Pre-configured limiters for auth endpoints
login_limiter = RateLimiter(max_requests=5, window_seconds=60, name="login")
# Keyed by account rather than IP, to stop guessing spread across many addresses.
# Cleared on success, so in effect it counts consecutive failures.
login_account_limiter = RateLimiter(
    max_requests=10,
    window_seconds=15 * 60,
    name="login_account",
    detail=(
        "Too many failed login attempts for this account. "
        "Try again in 15 minutes or reset your password."
    ),
)
register_limiter = RateLimiter(max_requests=3, window_seconds=60, name="register")
password_reset_limiter = RateLimiter(
    max_requests=3,
    window_seconds=60,
    name="password_reset",
)

# Rate limiters for content creation endpoints
content_create_limiter = RateLimiter(max_requests=10, window_seconds=60, name="content_create")
comment_limiter = RateLimiter(max_requests=10, window_seconds=60, name="comment")
report_limiter = RateLimiter(max_requests=5, window_seconds=60, name="report")
like_limiter = RateLimiter(max_requests=30, window_seconds=60, name="like")


__all__ = [
    "RateLimiter",
    "comment_limiter",
    "content_create_limiter",
    "like_limiter",
    "login_account_limiter",
    "login_limiter",
    "password_reset_limiter",
    "register_limiter",
    "report_limiter",
]

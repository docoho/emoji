"""Brute-force and account-enumeration defenses around password login."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Optional

import bcrypt
import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.datastructures import Headers

from app.api.endpoints import auth as auth_module
from app.core import security
from app.core.config import Settings, settings
from app.core.ratelimit import RateLimiter, login_limiter
from app.models import User
from app.schemas.auth import PasswordResetRequest
from tests.helpers import test_session as db_session
from tests.test_infra_hardening import FakeRedis

PASSWORD = "SecretPwd123!"
MAX_ACCOUNT_FAILURES = 10


@pytest.fixture(autouse=True)
def _cheap_password_hashing(monkeypatch: pytest.MonkeyPatch) -> None:
    # These tests log in dozens of times; the bcrypt cost is irrelevant to them.
    gensalt = bcrypt.gensalt
    monkeypatch.setattr(bcrypt, "gensalt", lambda: gensalt(rounds=4))
    security._dummy_password_hash.cache_clear()


def register(client: TestClient, email: str) -> None:
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201


def login(client: TestClient, email: str, password: str = "Wrong-password1"):
    """Attempt a login as if from a fresh IP, so only account limits apply."""
    login_limiter.reset()
    return client.post("/api/auth/login", json={"email": email, "password": password})


def proxied_request(peer: Optional[str], *forwarded_for: str) -> SimpleNamespace:
    raw = [(b"x-forwarded-for", value.encode()) for value in forwarded_for]
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=Headers(raw=raw))


# --- Client IP resolution ---


@pytest.mark.parametrize(
    ("peer", "forwarded_for", "expected"),
    [
        pytest.param("10.0.0.5", ["9.9.9.9, 203.0.113.7"], "203.0.113.7", id="spoofed-prefix"),
        pytest.param(
            "10.0.0.5",
            ["9.9.9.9, 203.0.113.7, 172.16.4.2"],
            "203.0.113.7",
            id="skips-trusted-network-hop",
        ),
        pytest.param(
            "10.0.0.5", ["9.9.9.9", "203.0.113.7"], "203.0.113.7", id="proxy-adds-own-header-line"
        ),
        pytest.param("::ffff:10.0.0.5", ["203.0.113.7"], "203.0.113.7", id="ipv4-mapped-peer"),
        pytest.param("10.0.0.5", ["2001:db8::7"], "2001:db8::7", id="ipv6-client"),
        pytest.param("10.0.0.5", ["172.16.4.2"], "172.16.4.2", id="internal-client"),
        pytest.param("10.0.0.5", [], "10.0.0.5", id="no-header"),
        pytest.param("10.0.0.5", ["203.0.113.7, garbage"], "10.0.0.5", id="malformed-hop"),
        pytest.param("198.51.100.4", ["203.0.113.7"], "198.51.100.4", id="untrusted-peer"),
        pytest.param(None, ["203.0.113.7"], "unknown", id="missing-peer"),
    ],
)
def test_client_ip_is_the_nearest_untrusted_hop(
    monkeypatch: pytest.MonkeyPatch,
    peer: Optional[str],
    forwarded_for: list[str],
    expected: str,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_ips", ["10.0.0.5", "172.16.0.0/12"])
    limiter = RateLimiter(max_requests=1, window_seconds=60, redis_url="")

    assert limiter._client_ip(proxied_request(peer, *forwarded_for)) == expected


def test_rotating_spoofed_addresses_does_not_reset_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "trusted_proxy_ips", ["10.0.0.5"])
    limiter = RateLimiter(max_requests=3, window_seconds=60, redis_url="")
    for attempt in range(3):
        limiter.check(proxied_request("10.0.0.5", f"9.9.9.{attempt}, 203.0.113.7"))

    with pytest.raises(HTTPException) as exc_info:
        limiter.check(proxied_request("10.0.0.5", "9.9.9.99, 203.0.113.7"))

    assert exc_info.value.status_code == 429


def test_settings_reject_malformed_trusted_proxies() -> None:
    assert Settings(trusted_proxy_ips=["10.0.0.0/8", "::1"]).trusted_proxy_ips

    with pytest.raises(ValidationError, match="trusted_proxy_ips"):
        Settings(trusted_proxy_ips=["10.0.0.0/99"])


# --- Per-account limit ---


def test_account_locks_after_repeated_failures_from_many_addresses(client: TestClient) -> None:
    register(client, "target@example.com")
    register(client, "bystander@example.com")

    failures = [login(client, "target@example.com") for _ in range(MAX_ACCOUNT_FAILURES)]
    assert {response.status_code for response in failures} == {401}

    # Even the right password must wait, or the 429 would confirm a correct guess.
    assert login(client, "target@example.com", PASSWORD).status_code == 429
    assert login(client, "TARGET@example.com").status_code == 429
    assert login(client, "bystander@example.com", PASSWORD).status_code == 200


def test_account_lock_does_not_reveal_whether_the_account_exists(client: TestClient) -> None:
    register(client, "real@example.com")

    def responses(email: str) -> list[tuple[int, dict]]:
        attempts = [login(client, email) for _ in range(MAX_ACCOUNT_FAILURES + 1)]
        return [(response.status_code, response.json()) for response in attempts]

    real = responses("real@example.com")
    assert real[-1][0] == 429
    assert real == responses("missing@example.com")


def test_successful_login_clears_earlier_failures(client: TestClient) -> None:
    register(client, "typo@example.com")

    for _ in range(2):
        for _ in range(MAX_ACCOUNT_FAILURES - 1):
            assert login(client, "typo@example.com").status_code == 401
        assert login(client, "typo@example.com", PASSWORD).status_code == 200


def test_password_reset_unlocks_the_account(
    client: TestClient, sent_reset_emails: list[tuple[str, str]]
) -> None:
    register(client, "locked@example.com")
    for _ in range(MAX_ACCOUNT_FAILURES + 1):
        locked = login(client, "locked@example.com")
    assert locked.status_code == 429

    client.post("/api/auth/password-reset/request", json={"email": "locked@example.com"})
    [(recipient, token)] = sent_reset_emails
    assert recipient == "locked@example.com"
    confirmed = client.post(
        "/api/auth/password-reset/confirm",
        json={"token": token, "new_password": "BrandNewPwd1!"},
    )
    assert confirmed.status_code == 200

    assert login(client, "locked@example.com", "BrandNewPwd1!").status_code == 200


def test_requests_blocked_by_ip_do_not_count_against_the_account(client: TestClient) -> None:
    """One noisy address must not be able to lock an account by itself in a burst."""
    register(client, "noisy@example.com")
    login_limiter.reset()
    codes = [
        client.post(
            "/api/auth/login", json={"email": "noisy@example.com", "password": "Wrong-password1"}
        ).status_code
        for _ in range(MAX_ACCOUNT_FAILURES + 5)
    ]
    assert codes.count(401) == 5

    assert login(client, "noisy@example.com", PASSWORD).status_code == 200


# --- Enumeration through timing ---


def test_every_failed_login_costs_the_same_hashing_work(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(client, "password@example.com")
    with db_session(client) as session:
        session.add(User(email="google@example.com", hashed_password=None, google_id="g-1"))
        session.commit()

    checks: list[bytes] = []
    checkpw = bcrypt.checkpw

    def counting_checkpw(password: bytes, hashed: bytes) -> bool:
        checks.append(hashed)
        return checkpw(password, hashed)

    monkeypatch.setattr(bcrypt, "checkpw", counting_checkpw)

    work = {}
    for email in ("password@example.com", "google@example.com", "missing@example.com"):
        checks.clear()
        assert login(client, email).status_code == 401
        work[email] = len(checks)

    assert work["password@example.com"] > 0
    assert len(set(work.values())) == 1, work


def test_reset_email_is_sent_after_the_response(
    client: TestClient, sent_reset_emails: list[tuple[str, str]]
) -> None:
    register(client, "background@example.com")
    background_tasks = BackgroundTasks()

    with db_session(client) as session:
        response = auth_module.request_password_reset(
            PasswordResetRequest(email="background@example.com"),
            proxied_request("203.0.113.7"),
            background_tasks,
            session,
        )

    assert "If the email exists" in response.message
    assert sent_reset_emails == []
    assert len(background_tasks.tasks) == 1


def test_reset_request_survives_mail_provider_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    register(client, "outage@example.com")

    def failing_send(to_email: str, reset_token: str) -> None:
        raise RuntimeError("provider down")

    monkeypatch.setattr(auth_module, "send_reset_email", failing_send)

    response = client.post(
        "/api/auth/password-reset/request", json={"email": "outage@example.com"}
    )

    assert response.status_code == 200
    assert "Failed to send reset email" in caplog.text


# --- Limiter storage ---


@pytest.mark.parametrize("redis_client", [None, FakeRedis()], ids=["memory", "redis"])
def test_limiter_tracks_and_clears_individual_keys(redis_client: Optional[FakeRedis]) -> None:
    limiter = RateLimiter(
        max_requests=2, window_seconds=60, name="keyed", redis_url="", redis_client=redis_client
    )
    for _ in range(2):
        limiter.hit("a")
    with pytest.raises(HTTPException):
        limiter.hit("a")
    limiter.hit("b")

    limiter.clear("a")

    limiter.hit("a")


def test_memory_limiter_stays_bounded_between_cleanups() -> None:
    limiter = RateLimiter(
        max_requests=5, window_seconds=60, max_entries=10, cleanup_interval=50, redis_url=""
    )

    for index in range(500):
        limiter.hit(f"key-{index}")

    assert len(limiter._hits) == 10
    assert "key-499" in limiter._hits

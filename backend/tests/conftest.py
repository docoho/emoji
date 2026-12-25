from __future__ import annotations

import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlalchemy.pool import StaticPool

# Must be set before anything imports app settings: environment variables win over
# backend/.env, so no test can reach the real app.db, Redis, or mail account.
os.environ.update(
    ENVIRONMENT="development",
    DATABASE_URL="sqlite://",
    REDIS_URL="",
    MAILERSEND_API_KEY="",
)

from app.core.ratelimit import (
    comment_limiter,
    content_create_limiter,
    like_limiter,
    login_account_limiter,
    login_limiter,
    password_reset_limiter,
    register_limiter,
    report_limiter,
)
from app.db import get_session
from app.main import app as fastapi_app

import app.models  # noqa: F401


@pytest.fixture(autouse=True)
def _reset_rate_limiters() -> None:
    login_limiter.reset()
    login_account_limiter.reset()
    register_limiter.reset()
    password_reset_limiter.reset()
    content_create_limiter.reset()
    comment_limiter.reset()
    report_limiter.reset()
    like_limiter.reset()


@pytest.fixture(autouse=True)
def sent_reset_emails(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Capture (recipient, token) pairs instead of calling the mail provider."""
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.api.endpoints.auth.send_reset_email",
        lambda to_email, reset_token: sent.append((to_email, reset_token)),
    )
    return sent


@pytest.fixture()
def engine() -> Generator:
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(test_engine)
    yield test_engine


@pytest.fixture()
def client(engine) -> Generator[TestClient, None, None]:
    def get_test_session() -> Generator[Session, None, None]:
        with Session(engine) as session:
            yield session

    fastapi_app.dependency_overrides[get_session] = get_test_session
    test_client = TestClient(fastapi_app)
    yield test_client
    fastapi_app.dependency_overrides.clear()

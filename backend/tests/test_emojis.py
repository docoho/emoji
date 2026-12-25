import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.api.helpers import commit_emoji_change
from app.models import EmojiSubmission
from tests.helpers import test_session as db_session


def auth_headers(client: TestClient, email: str = "emoji@example.com") -> dict[str, str]:
    register_payload = {
        "email": email,
        "password": "SecretPwd123!",
        "display_name": "Emoji Tester",
    }
    client.post("/api/auth/register", json=register_payload)
    login_response = client.post(
        "/api/auth/login",
        json={"email": email, "password": "SecretPwd123!"},
    )
    token = login_response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_list_emojis(client: TestClient) -> None:
    response = client.get("/api/emojis")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, dict)
    assert "items" in data
    assert "total" in data
    assert "limit" in data
    assert "offset" in data
    assert isinstance(data["items"], list)
    # Test database starts empty, so just verify format is correct
    assert data["total"] >= 0
    assert data["limit"] == 50
    assert data["offset"] == 0


def test_submit_emoji(client: TestClient) -> None:
    headers = auth_headers(client)
    payload = {
        "symbol": "🧪",
        "title": "Lab Test",
        "description": "Represents experimentation and science.",
        "category": "Objects",
        "keywords": ["lab", "science", "experiment"],
    }

    response = client.post("/api/emojis", json=payload, headers=headers)
    assert response.status_code == 201
    body = response.json()
    assert body["symbol"] == payload["symbol"]
    assert body["keywords"] == sorted(payload["keywords"])
    assert "submitter_email" not in body
    assert body["id"] >= 1
    assert body["can_delete"] is True
    assert body["moderation_status"] == "pending"

    list_response = client.get("/api/emojis", headers=headers)
    items = list_response.json()["items"]
    assert all(item["title"] != payload["title"] for item in items)


def test_duplicate_submission_rejected(client: TestClient) -> None:
    headers = auth_headers(client)
    payload = {
        "symbol": "🧊",
        "title": "Ice Cube",
        "keywords": ["cold"],
    }

    assert client.post("/api/emojis", json=payload, headers=headers).status_code == 201
    duplicate = client.post("/api/emojis", json=payload, headers=headers)
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"] == "Emoji already exists"


def test_emoji_commit_rolls_back_and_normalizes_unique_constraint_races() -> None:
    class FailingSession:
        rolled_back = False

        def commit(self) -> None:
            raise IntegrityError("insert", {}, Exception("unique constraint"))

        def rollback(self) -> None:
            self.rolled_back = True

    session = FailingSession()
    with pytest.raises(HTTPException) as exc_info:
        commit_emoji_change(session)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Emoji already exists"
    assert session.rolled_back is True


def test_delete_requires_owner(client: TestClient) -> None:
    owner_headers = auth_headers(client, email="owner@example.com")
    other_headers = auth_headers(client, email="other@example.com")

    create_response = client.post(
        "/api/emojis",
        headers=owner_headers,
        json={"symbol": "🧵", "title": "Thread", "keywords": ["text"]},
    )
    emoji_id = create_response.json()["id"]

    forbidden = client.delete(f"/api/emojis/{emoji_id}", headers=other_headers)
    assert forbidden.status_code == 403

    delete_response = client.delete(f"/api/emojis/{emoji_id}", headers=owner_headers)
    assert delete_response.status_code == 204

    follow_up = client.get("/api/emojis", headers=owner_headers)
    items = follow_up.json()["items"]
    assert all(item["id"] != emoji_id for item in items)


def test_matching_email_does_not_grant_ownership_of_legacy_entries(client: TestClient) -> None:
    """Registration doesn't verify emails, so an address must not prove ownership."""
    with db_session(client) as session:
        legacy = EmojiSubmission(
            symbol="🧠",
            title="Brain",
            submitter_email="victim@example.com",
            submitter_id=None,
            moderation_status="approved",
        )
        session.add(legacy)
        session.commit()
        emoji_id = legacy.id

    headers = auth_headers(client, email="victim@example.com")
    payload = {"title": "Hijacked"}

    assert client.put(f"/api/emojis/{emoji_id}", json=payload, headers=headers).status_code == 403
    assert client.delete(f"/api/emojis/{emoji_id}", headers=headers).status_code == 403
    creator_url = f"/api/creator/emojis/{emoji_id}"
    assert client.put(creator_url, json=payload, headers=headers).status_code == 404
    assert client.post(f"{creator_url}/submit", headers=headers).status_code == 404
    assert client.post(f"{creator_url}/duplicate", headers=headers).status_code == 404
    assert client.get("/api/creator/emojis", headers=headers).json()["total"] == 0
    assert client.get("/api/creator/analytics", headers=headers).json()["approved_count"] == 0

    [item] = client.get("/api/emojis", headers=headers).json()["items"]
    assert (item["title"], item["can_delete"]) == ("Brain", False)

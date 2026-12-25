"""Update semantics, response accuracy, and input limits for emoji submissions."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.models import EmojiSubmission
from tests.helpers import approve_emoji, test_session as db_session

UPDATE_PATHS = ["/api/emojis", "/api/creator/emojis"]


def register_and_login(
    client: TestClient, email: str, *, display_name: str = "Creator"
) -> tuple[dict[str, str], int]:
    credentials = {"email": email, "password": "SecretPwd123!"}
    user_id = client.post(
        "/api/auth/register", json={**credentials, "display_name": display_name}
    ).json()["id"]
    token = client.post("/api/auth/login", json=credentials).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, user_id


def create_approved_emoji(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    response = client.post(
        "/api/emojis",
        json={
            "symbol": "🧪",
            "title": "Lab",
            "description": "Science",
            "category": "Objects",
            "keywords": ["lab", "test"],
        },
        headers=headers,
    )
    assert response.status_code == 201
    emoji = response.json()
    approve_emoji(client, emoji["id"])
    return emoji


@pytest.mark.parametrize("path", UPDATE_PATHS)
def test_explicit_null_clears_optional_fields(client: TestClient, path: str) -> None:
    headers, _ = register_and_login(client, "clear@example.com")
    emoji = create_approved_emoji(client, headers)

    response = client.put(
        f"{path}/{emoji['id']}",
        json={"description": None, "category": None, "keywords": []},
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["description"] is None
    assert body["category"] is None
    assert body["keywords"] == []
    assert body["title"] == "Lab"
    # Removing visible content is still an edit, so it must be reviewed again.
    assert body["moderation_status"] == "pending"


@pytest.mark.parametrize("path", UPDATE_PATHS)
def test_clearing_one_field_alone_triggers_moderation(client: TestClient, path: str) -> None:
    headers, _ = register_and_login(client, "clear-one@example.com")
    emoji = create_approved_emoji(client, headers)

    body = client.put(
        f"{path}/{emoji['id']}", json={"description": None}, headers=headers
    ).json()

    assert body["description"] is None
    assert body["category"] == "Objects"
    assert body["moderation_status"] == "pending"


@pytest.mark.parametrize("path", UPDATE_PATHS)
def test_omitted_fields_are_left_untouched(client: TestClient, path: str) -> None:
    headers, _ = register_and_login(client, "omit@example.com")
    emoji = create_approved_emoji(client, headers)

    body = client.put(
        f"{path}/{emoji['id']}", json={"title": "Lab v2"}, headers=headers
    ).json()

    assert body["title"] == "Lab v2"
    assert body["description"] == "Science"
    assert body["category"] == "Objects"
    assert body["keywords"] == ["lab", "test"]


@pytest.mark.parametrize("path", UPDATE_PATHS)
def test_null_for_required_fields_is_ignored(client: TestClient, path: str) -> None:
    headers, _ = register_and_login(client, "required@example.com")
    emoji = create_approved_emoji(client, headers)

    response = client.put(
        f"{path}/{emoji['id']}",
        json={"symbol": None, "title": None, "keywords": None},
        headers=headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["symbol"], body["title"], body["keywords"]) == ("🧪", "Lab", ["lab", "test"])
    assert body["moderation_status"] == "approved"


@pytest.mark.parametrize("path", UPDATE_PATHS)
def test_update_response_matches_stored_engagement(client: TestClient, path: str) -> None:
    owner_headers, owner_id = register_and_login(client, "stats@example.com", display_name="Owner")
    fan_headers, _ = register_and_login(client, "fan@example.com", display_name="Fan")
    emoji = create_approved_emoji(client, owner_headers)
    for headers in (owner_headers, fan_headers):
        assert client.post(f"/api/emojis/{emoji['id']}/like", headers=headers).status_code == 201
    client.post(
        f"/api/emojis/{emoji['id']}/comments", json={"body": "Nice"}, headers=fan_headers
    )
    before = client.get("/api/emojis", headers=owner_headers).json()["items"][0]

    body = client.put(
        f"{path}/{emoji['id']}", json={"title": "Lab v2"}, headers=owner_headers
    ).json()

    assert body["like_count"] == 2
    assert body["is_liked"] is True
    assert body["comment_count"] == 1
    assert body["submitter_id"] == owner_id
    assert body["submitter_name"] == "Owner"
    # Everything except the edit itself must agree with what the gallery showed.
    assert body == {**before, "title": "Lab v2", "moderation_status": "pending"}


INVALID_INPUTS = [
    pytest.param({"title": ""}, id="empty-title"),
    pytest.param({"title": "   "}, id="blank-title"),
    pytest.param({"symbol": "  "}, id="blank-symbol"),
    pytest.param({"keywords": [f"k{i}" for i in range(31)]}, id="too-many-keywords"),
    pytest.param({"keywords": ["x" * 51]}, id="keyword-too-long"),
    pytest.param({"keywords": [f"{i:050d}" for i in range(11)]}, id="keywords-exceed-column"),
]


@pytest.mark.parametrize("path", UPDATE_PATHS)
@pytest.mark.parametrize("invalid", INVALID_INPUTS)
def test_invalid_input_is_rejected(
    client: TestClient, path: str, invalid: dict[str, Any]
) -> None:
    headers, _ = register_and_login(client, "invalid@example.com")
    emoji = create_approved_emoji(client, headers)

    created = client.post(
        path, json={"symbol": "🆕", "title": "New", **invalid}, headers=headers
    )
    updated = client.put(f"{path}/{emoji['id']}", json=invalid, headers=headers)

    assert created.status_code == 422
    assert updated.status_code == 422
    # A rejected edit must not touch the live entry.
    item = client.get("/api/emojis").json()["items"][0]
    assert (item["title"], item["keywords"]) == ("Lab", ["lab", "test"])


@pytest.mark.parametrize("path", UPDATE_PATHS)
@pytest.mark.parametrize(
    "keywords",
    [
        pytest.param([f"k{i:02d}" for i in range(30)], id="max-count"),
        pytest.param([f"{i:050d}" for i in range(10)], id="max-length"),
    ],
)
def test_keywords_at_the_limit_are_accepted(
    client: TestClient, path: str, keywords: list[str]
) -> None:
    headers, _ = register_and_login(client, "limit@example.com")

    response = client.post(
        path,
        json={"symbol": "🆕", "title": "  Padded  ", "keywords": keywords},
        headers=headers,
    )

    assert response.status_code == 201
    assert response.json()["title"] == "Padded"
    assert response.json()["keywords"] == keywords


def test_rows_predating_the_limits_still_list(client: TestClient) -> None:
    """Input limits must not leak into responses, or one old row breaks the gallery."""
    keywords = [f"legacy{i:03d}" for i in range(100)]
    with db_session(client) as session:
        session.add(
            EmojiSubmission(
                symbol="🏛️",
                title="",
                keywords=",".join(keywords),
                moderation_status="approved",
            )
        )
        session.commit()

    response = client.get("/api/emojis")

    assert response.status_code == 200
    assert response.json()["items"][0]["keywords"] == keywords

"""Mocked integration tests for the read-only GitHubClient and GitHub API routes."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from tests.conftest import make_test_db

from incidentiq.core.config import Settings
from incidentiq.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ExternalServiceError,
    NotFoundError,
    RateLimitError,
)
from incidentiq.core.security import REDACTED_VALUE
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.main import create_app


def _make_client(
    handler: object,
    *,
    allowed_repos: list[str] | None = None,
    max_response_bytes: int = 262_144,
    max_diff_chars: int = 20_000,
    read_token: str | None = "ghp_1234567890abcdefghijklmnop",
) -> GitHubClient:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return GitHubClient(
        read_token=read_token,
        allowed_repos=allowed_repos,
        max_response_bytes=max_response_bytes,
        max_diff_chars=max_diff_chars,
        transport=transport,
    )


async def test_list_recent_commits_and_redaction() -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "sha": "abc1234567890",
                    "html_url": "https://github.com/acme/shop/commit/abc1234567890",
                    "commit": {
                        "message": "Update client token=ghp_1234567890abcdefghijklmnop",
                        "author": {"name": "Alice", "date": "2026-12-05T14:00:00Z"},
                    },
                }
            ],
        )

    client = _make_client(handler)
    commits = await client.list_recent_commits("acme/shop", path="src/payment_client.py", limit=5)

    assert len(commits) == 1
    assert commits[0].sha == "abc1234567890"
    assert commits[0].author == "Alice"
    assert "ghp_1234567890" not in commits[0].message
    assert REDACTED_VALUE in commits[0].message
    assert seen_requests[0].method == "GET"
    assert seen_requests[0].url.params["path"] == "src/payment_client.py"
    assert seen_requests[0].headers["Authorization"].startswith("Bearer ")


async def test_get_commit_detail_truncates_and_redacts_diff() -> None:
    long_patch = "@@ -1 +1 @@\n-old=1\n+api_key=mysecretvalue123\n" + ("+x\n" * 200)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "sha": "abc1234",
                "html_url": "https://github.com/acme/shop/commit/abc1234",
                "commit": {
                    "message": "Change payment URL",
                    "author": {"name": "Bob", "date": "2026-12-05T14:00:00Z"},
                },
                "stats": {"additions": 201, "deletions": 1},
                "files": [
                    {
                        "filename": "payment_client.py",
                        "status": "modified",
                        "additions": 201,
                        "deletions": 1,
                        "changes": 202,
                        "patch": long_patch,
                    }
                ],
            },
        )

    client = _make_client(handler, max_diff_chars=80)
    detail = await client.get_commit_detail("acme/shop", "ABC1234")

    assert detail.truncated is True
    assert detail.files[0].patch_truncated is True
    assert detail.files[0].patch is not None
    assert "mysecretvalue123" not in detail.files[0].patch
    assert len(detail.files[0].patch) == 80


async def test_failed_workflow_runs_and_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={
                    "workflow_runs": [
                        {
                            "id": 999,
                            "name": "CI",
                            "status": "completed",
                            "conclusion": "failure",
                            "head_sha": "abc1234",
                            "head_branch": "main",
                            "event": "push",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/actions/runs/999"):
            return httpx.Response(
                200,
                json={"id": 999, "name": "CI", "status": "completed", "conclusion": "failure"},
            )
        if request.url.path.endswith("/actions/runs/999/jobs"):
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 42,
                            "name": "pytest",
                            "status": "completed",
                            "conclusion": "failure",
                            "steps": [
                                {"name": "Checkout", "conclusion": "success"},
                                {"name": "Run pytest", "conclusion": "failure"},
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    client = _make_client(handler)
    runs = await client.list_failed_workflow_runs("acme/shop", limit=3)
    assert len(runs) == 1
    assert runs[0].run_id == 999

    detail = await client.get_workflow_run_detail("acme/shop", 999)
    assert detail.run.conclusion == "failure"
    assert detail.jobs[0].failed_steps == ["Run pytest"]


async def test_get_file_content_decodes_and_redacts() -> None:
    encoded = base64.b64encode(b"URL='https://pay.test'\napi_key=supersecret999\n").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"type": "file", "encoding": "base64", "size": 40, "content": encoded},
        )

    client = _make_client(handler)
    content = await client.get_file_content("acme/shop", "src/payment_client.py", ref="abc1234")

    assert "https://pay.test" in content.content
    assert "supersecret999" not in content.content
    assert REDACTED_VALUE in content.content

    with pytest.raises(ValueError, match="traversal"):
        await client.get_file_content("acme/shop", "../.env")


async def test_repo_allowlist_and_invalid_inputs() -> None:
    client = _make_client(lambda _: httpx.Response(200, json=[]), allowed_repos=["acme/shop"])

    with pytest.raises(AuthorizationError, match="allowlist"):
        await client.list_recent_commits("other/repo")

    with pytest.raises(ValueError, match="owner/repo"):
        await client.list_recent_commits("../evil")

    with pytest.raises(ValueError, match="hexadecimal"):
        await client.get_commit_detail("acme/shop", "not-a-sha")

    with pytest.raises(ValueError, match="positive integer"):
        await client.get_workflow_run_detail("acme/shop", "abc")


@pytest.mark.parametrize(
    ("status_code", "headers", "body", "expected_exc"),
    [
        (401, {}, {"message": "Bad credentials"}, AuthenticationError),
        (403, {}, {"message": "Forbidden"}, AuthorizationError),
        (403, {"X-RateLimit-Remaining": "0", "Retry-After": "60"}, {}, RateLimitError),
        (429, {"Retry-After": "30"}, {}, RateLimitError),
        (404, {}, {"message": "Not Found"}, NotFoundError),
        (500, {}, {"message": "Server Error"}, ExternalServiceError),
    ],
)
async def test_http_error_mapping(
    status_code: int,
    headers: dict[str, str],
    body: dict[str, str],
    expected_exc: type[Exception],
) -> None:
    client = _make_client(lambda _: httpx.Response(status_code, headers=headers, json=body))
    with pytest.raises(expected_exc):
        await client.list_recent_commits("acme/shop")


async def test_timeout_malformed_json_and_oversized_response() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_client = _make_client(timeout_handler)
    with pytest.raises(ExternalServiceError, match="timed out") as exc_info:
        await timeout_client.list_recent_commits("acme/shop")
    assert exc_info.value.status_code == 504

    malformed_client = _make_client(lambda _: httpx.Response(200, content=b"{not json"))
    with pytest.raises(ExternalServiceError, match="malformed JSON"):
        await malformed_client.list_recent_commits("acme/shop")

    huge_client = _make_client(
        lambda _: httpx.Response(200, content=json.dumps([{"sha": "a" * 5000}]).encode()),
        max_response_bytes=1024,
    )
    with pytest.raises(ExternalServiceError, match="exceeded"):
        await huge_client.list_recent_commits("acme/shop")


async def test_investigate_incident_repo_handles_partial_missing_commit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[{"sha": "abc1234", "commit": {"message": "Recent commit"}}],
            )
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": []})
        if request.url.path.endswith("/commits/deadbeef"):
            return httpx.Response(404)
        return httpx.Response(404)

    client = _make_client(handler)
    snapshot = await client.investigate_incident_repo("acme/shop", commit_sha="deadbeef")

    assert len(snapshot.recent_commits) == 1
    assert snapshot.commit_detail is None
    assert any("deadbeef" in warning for warning in snapshot.warnings)


def test_github_api_routes_with_mocked_client(dev_settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "abc1234",
                        "commit": {"message": "Fix timeout", "author": {"name": "Alice"}},
                    }
                ],
            )
        if request.url.path.endswith("/commits/abc1234"):
            return httpx.Response(
                200,
                json={"sha": "abc1234", "commit": {"message": "Fix timeout"}, "files": []},
            )
        if request.url.path.endswith("/actions/runs"):
            return httpx.Response(
                200,
                json={"workflow_runs": [{"id": 55, "name": "CI", "conclusion": "failure"}]},
            )
        if request.url.path.endswith("/actions/runs/55"):
            return httpx.Response(200, json={"id": 55, "name": "CI", "conclusion": "failure"})
        if request.url.path.endswith("/actions/runs/55/jobs"):
            return httpx.Response(200, json={"jobs": []})
        return httpx.Response(404)

    gh_client = _make_client(handler)
    app = create_app(
        settings=dev_settings,
        github_client=gh_client,
        db_manager_override=make_test_db(),
        checkpointer_provider=InMemorySaver(),
    )

    with TestClient(app) as client:
        commits = client.get("/api/v1/github/commits?repo=acme/shop&limit=5")
        assert commits.status_code == 200
        assert commits.json()[0]["sha"] == "abc1234"

        commit = client.get("/api/v1/github/commits/abc1234?repo=acme/shop")
        assert commit.status_code == 200
        assert commit.json()["sha"] == "abc1234"

        runs = client.get("/api/v1/github/workflows/failed?repo=acme/shop")
        assert runs.status_code == 200
        assert runs.json()[0]["run_id"] == 55

        run_detail = client.get("/api/v1/github/workflows/55?repo=acme/shop")
        assert run_detail.status_code == 200
        assert run_detail.json()["run"]["run_id"] == 55

        invalid_repo = client.get("/api/v1/github/commits?repo=../bad")
        assert invalid_repo.status_code == 422

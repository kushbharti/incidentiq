"""Integration tests for FastAPI health, readiness, and incident endpoints."""

from __future__ import annotations

import hashlib
import json
import time
from uuid import uuid4

from fastapi.testclient import TestClient

from incidentiq.core.security import REDACTED_VALUE, compute_webhook_signature


def test_health_and_readiness_endpoints(client: TestClient) -> None:
    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {
        "status": "ok",
        "service": "IncidentIQ",
        "version": "0.1.0",
        "environment": "test",
    }
    assert "X-Request-ID" in health_resp.headers

    ready_resp = client.get("/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json() == {
        "status": "ready",
        "checks": {"config": "ok", "incident_store": "ok"},
    }


def test_submit_get_list_and_deduplicate_incident(client: TestClient) -> None:
    payload = {
        "source": "github_actions",
        "service": "checkout",
        "summary": "CI workflow failed in payment tests",
        "error_message": "ConnectionTimeout: payment-api",
        "raw_log": "Traceback... token=ghp_1234567890abcdefghijklmnop",
        "repo": "acme/shop",
        "commit_sha": "ABC1234",
        "run_id": "987654321",
    }

    first = client.post("/api/v1/incidents", json=payload)
    assert first.status_code == 202
    first_data = first.json()
    assert first_data["duplicate"] is False
    assert first_data["status"] == "received"
    assert first_data["service"] == "checkout"
    assert first_data["error_category"] == "unknown"
    assert first_data["parse_status"] == "partial"

    # Duplicate submission with same repo + run_id returns 200 and same incident_id
    second = client.post("/api/v1/incidents", json=payload)
    assert second.status_code == 200
    second_data = second.json()
    assert second_data["duplicate"] is True
    assert second_data["incident_id"] == first_data["incident_id"]

    # Secret in raw_log must be redacted on read and hash must match redacted evidence
    fetched = client.get(f"/api/v1/incidents/{first_data['incident_id']}")
    assert fetched.status_code == 200
    fetched_data = fetched.json()
    assert fetched_data["commit_sha"] == "abc1234"
    assert "ghp_1234567890" not in fetched_data["raw_log"]
    assert REDACTED_VALUE in fetched_data["raw_log"]
    expected_hash = hashlib.sha256(fetched_data["raw_log"].encode("utf-8")).hexdigest()
    assert fetched_data["parsed"]["raw_log_sha256"] == expected_hash

    listed = client.get("/api/v1/incidents?limit=10")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1


def test_get_unknown_incident_returns_404(client: TestClient) -> None:
    resp = client.get(f"/api/v1/incidents/{uuid4()}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_invalid_payload_and_malformed_json(client: TestClient) -> None:
    missing_fields = client.post("/api/v1/incidents", json={"source": "manual"})
    assert missing_fields.status_code == 422
    assert missing_fields.json()["error"]["code"] == "validation_error"

    bad_repo = client.post(
        "/api/v1/incidents",
        json={
            "source": "github_actions",
            "service": "checkout",
            "error_message": "boom",
            "repo": "../evil",
        },
    )
    assert bad_repo.status_code == 422

    extra_field = client.post(
        "/api/v1/incidents",
        json={
            "service": "checkout",
            "error_message": "boom",
            "unexpected": True,
        },
    )
    assert extra_field.status_code == 422

    malformed = client.post(
        "/api/v1/incidents",
        content=b"{invalid json",
        headers={"Content-Type": "application/json"},
    )
    assert malformed.status_code == 422


def test_signed_webhook_enforcement(signed_client: TestClient) -> None:
    secret = "super-secret-webhook-key-123456"
    payload = {"source": "github_actions", "service": "api", "error_message": "Build failed"}
    raw_body = json.dumps(payload).encode("utf-8")
    now = int(time.time())

    # Unsigned request rejected
    unsigned = signed_client.post(
        "/api/v1/incidents",
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )
    assert unsigned.status_code == 401
    assert unsigned.json()["error"]["code"] == "authentication_failed"

    # Valid signature accepted
    sig = compute_webhook_signature(secret=secret, timestamp=now, raw_body=raw_body)
    valid = signed_client.post(
        "/api/v1/incidents",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Signature-256": sig,
            "X-Timestamp": str(now),
        },
    )
    assert valid.status_code == 202
    assert valid.json()["service"] == "api"


def test_parse_preview_endpoint_returns_structured_incident(client: TestClient) -> None:
    raw_log = (
        "2026-12-05T14:05:00Z Traceback (most recent call last):\n"
        '2026-12-05T14:05:01Z   File "/home/runner/work/shop/shop/payment_client.py", '
        "line 42, in charge\n"
        "2026-12-05T14:05:01Z     raise TimeoutError('payment-api timeout')\n"
        "2026-12-05T14:05:02Z TimeoutError: payment-api timeout\n"
    )
    resp = client.post(
        "/api/v1/incidents/parse",
        json={"service": "checkout", "repo": "acme/shop", "raw_log": raw_log},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["parse_status"] == "parsed"
    assert data["error_category"] == "network_timeout"
    assert data["error_type"] == "TimeoutError"
    assert data["primary_file"] == "payment_client.py"
    assert data["primary_line"] == 42

    # Preview must NOT store an incident
    listed = client.get("/api/v1/incidents")
    assert listed.status_code == 200
    assert listed.json()["count"] == 0


def test_oversized_payload_rejected_with_413(client: TestClient) -> None:
    huge = b'{"service":"checkout","error_message":"' + (b"x" * 300_000) + b'"}'
    resp = client.post(
        "/api/v1/incidents",
        content=huge,
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"

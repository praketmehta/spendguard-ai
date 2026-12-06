"""FastAPI endpoint tests for CORS, POST /api/v1/feedback, and spend summary."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

from app import main as main_module
from tests.conftest import FakeAsyncCollection


@pytest.fixture
def patched_db(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake_db = SimpleNamespace(
        transactions=FakeAsyncCollection(),
        merchant_aliases=FakeAsyncCollection(),
        eval_logs=FakeAsyncCollection(),
    )
    monkeypatch.setattr(main_module, "db_manager", fake_db)
    return fake_db


async def test_cors_allows_local_vite_origin(patched_db: SimpleNamespace) -> None:
    transport = httpx.ASGITransport(app=main_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.options(
            "/api/v1/feedback",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"


async def test_feedback_persists_thumbs_rating_to_eval_logs(
    patched_db: SimpleNamespace,
) -> None:
    await patched_db.eval_logs.insert_one(
        {
            "eval_log_id": "log-abc-123",
            "run_id": "log-abc-123",
            "prompt": "Total food spend?",
            "timestamp": datetime(2026, 3, 1),
        }
    )

    transport = httpx.ASGITransport(app=main_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/feedback",
            json={
                "eval_log_id": "log-abc-123",
                "rating": "up",
                "note": "Spot-on INR total",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["eval_log_id"] == "log-abc-123"
        assert body["rating"] == "up"
        assert body["updated"] is True

        # Verify persisted onto eval_logs document
        stored = patched_db.eval_logs.docs[0]
        assert stored["feedback"]["rating"] == "up"
        assert stored["feedback"]["note"] == "Spot-on INR total"
        assert stored["feedback"]["submitted_at"] is not None

        # Unknown eval_log_id returns 404
        missing = await client.post(
            "/api/v1/feedback",
            json={"eval_log_id": "does-not-exist", "rating": "down"},
        )
        assert missing.status_code == 404

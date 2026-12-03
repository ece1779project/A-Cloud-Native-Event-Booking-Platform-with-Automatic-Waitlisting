import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.health import create_router
from app.core.metrics import HTTP_REQUESTS
from app.main import app
from tests.unit.test_worker_health import FakeEngine


def test_live_returns_ok():
    client = TestClient(app)
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_metrics_are_exposed():
    client = TestClient(app)
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "python_info" in response.text


def test_request_id_and_http_metrics_are_added():
    client = TestClient(app)
    before = HTTP_REQUESTS.labels("GET", "/health/live", "200")._value.get()
    response = client.get("/health/live", headers={"X-Request-ID": "safe-client.123"})
    after = HTTP_REQUESTS.labels("GET", "/health/live", "200")._value.get()

    assert response.headers["X-Request-ID"] == "safe-client.123"
    assert after == before + 1


def test_unsafe_request_id_is_replaced():
    response = TestClient(app).get(
        "/health/live", headers={"X-Request-ID": "unsafe value"}
    )
    assert uuid.UUID(response.headers["X-Request-ID"])


class FakeRedis:
    def __init__(self, error: Exception | None = None):
        self.error = error

    async def ping(self):
        if self.error is not None:
            raise self.error


@pytest.mark.parametrize(
    ("redis_required", "database_up", "redis_up", "code", "status"),
    [
        # The API keeps serving without Redis (TECHNICAL_DESIGN 13.3).
        (False, True, True, 200, "ok"),
        (False, True, False, 200, "degraded"),
        (False, False, True, 503, "unavailable"),
        # The gateway does not.
        (True, True, True, 200, "ok"),
        (True, True, False, 503, "unavailable"),
        (True, False, True, 503, "unavailable"),
    ],
)
def test_readiness_by_dependency(redis_required, database_up, redis_up, code, status):
    probe = FastAPI()
    probe.include_router(create_router(redis_required=redis_required))
    down = ConnectionError("down")
    probe.state.engine = FakeEngine(None if database_up else down)
    probe.state.redis = FakeRedis(None if redis_up else down)

    response = TestClient(probe).get("/health/ready")
    assert response.status_code == code
    assert response.json() == {
        "status": status,
        "checks": {
            "database": "ok" if database_up else "error: ConnectionError",
            "redis": "ok" if redis_up else "error: ConnectionError",
        },
    }

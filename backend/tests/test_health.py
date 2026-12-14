import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.resources import Resources
from app.main import create_app
from tests.conftest import new_browser


@pytest.fixture
def offline_client() -> TestClient:
    """A running app that has lost its dependencies."""
    settings = Settings(
        environment="test",
        mongo_url="mongodb://127.0.0.1:1/?directConnection=true",
        redis_url="redis://127.0.0.1:1/0",
    )
    app = create_app(settings)
    app.state.resources = Resources(settings)
    return TestClient(app)


def test_live_does_not_need_dependencies(offline_client: TestClient) -> None:
    response = offline_client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_unreachable_dependencies(offline_client: TestClient) -> None:
    response = offline_client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json() == {
        "ready": False,
        "dependencies": {"mongodb": False, "redis": False},
    }


def test_cors_rejects_unknown_origins(offline_client: TestClient) -> None:
    allowed = offline_client.get("/api/v1/health/live", headers={"Origin": "http://localhost:5173"})
    denied = offline_client.get("/api/v1/health/live", headers={"Origin": "https://evil.example"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in denied.headers


@pytest.mark.integration
async def test_ready_with_real_dependencies(running_app: FastAPI) -> None:
    response = await new_browser(running_app).get("/health/ready")
    assert response.status_code == 200
    assert response.json()["ready"] is True

import time

import pytest
from fastapi.testclient import TestClient

import config


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "HOSTED", False)
    monkeypatch.setattr(config, "UI_TOKEN", "")
    from ui.app import app
    with TestClient(app) as client:
        yield client


@pytest.mark.smoke
@pytest.mark.integration
def test_health_reads_isolated_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert config.SQLITE_PATH.exists()


@pytest.mark.smoke
@pytest.mark.integration
def test_application_shell_and_initial_state(client):
    assert 'id="account-screen"' in client.get("/").text
    state = client.get("/api/auth/me").json()
    assert state["accounts"] is False
    assert client.get("/api/sessions").json()["sessions"] == []


@pytest.mark.smoke
@pytest.mark.integration
def test_invalid_session_is_not_found(client):
    assert client.get("/api/sessions/nonexistent-session").status_code == 404


@pytest.mark.performance
@pytest.mark.integration
def test_health_warm_latency(client, record_property):
    client.get("/health")
    samples = []
    for _ in range(30):
        start = time.perf_counter()
        response = client.get("/health")
        samples.append((time.perf_counter() - start) * 1000)
        assert response.json()["database"] == "ok"
    p95 = sorted(samples)[28]
    record_property("health_p95_ms", round(p95, 3))
    assert p95 < 500, f"in-process health p95={p95:.1f}ms exceeds 500ms"

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_unknown_api_is_json_404():
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.json() == {"error": "not_found"}

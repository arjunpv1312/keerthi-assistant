import os
from types import SimpleNamespace

os.environ.setdefault("ANTHROPIC_API_KEY", "test-only-not-a-real-key")

import app as app_module


def fake_response():
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="hello")]
    )


def test_health():
    client = app_module.app.test_client()
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_whitespace_message_returns_400():
    client = app_module.app.test_client()
    response = client.post(
        "/api/chat",
        json={"message": "   ", "session_id": "test"},
    )

    assert response.status_code == 400


def test_overlong_message_returns_400():
    client = app_module.app.test_client()
    response = client.post(
        "/api/chat",
        json={"message": "x" * 2001, "session_id": "test"},
    )

    assert response.status_code == 400


def test_normal_message(monkeypatch):
    calls = []

    def fake_create(**kwargs):
        calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return fake_response()

    monkeypatch.setattr(app_module.client.messages, "create", fake_create)
    app_module.histories.clear()
    client = app_module.app.test_client()
    response = client.post(
        "/api/chat",
        json={"message": "  hi  ", "session_id": "test"},
    )

    assert response.status_code == 200
    assert response.get_json() == {"reply": "hello"}
    assert calls[0]["messages"] == [{"role": "user", "content": "hi"}]


def test_history_is_capped(monkeypatch):
    monkeypatch.setattr(
        app_module.client.messages,
        "create",
        lambda **kwargs: fake_response(),
    )
    app_module.histories.clear()
    client = app_module.app.test_client()

    for i in range(25):
        response = client.post(
            "/api/chat",
            json={"message": str(i), "session_id": "history-test"},
        )
        assert response.status_code == 200

    assert len(app_module.histories["history-test"]) == app_module.MAX_HISTORY


def test_failed_api_call_returns_500_and_clears_history(monkeypatch):
    def fake_create(**kwargs):
        raise RuntimeError("test failure")

    monkeypatch.setattr(app_module.client.messages, "create", fake_create)
    app_module.histories.clear()
    client = app_module.app.test_client()
    response = client.post(
        "/api/chat",
        json={"message": "retry", "session_id": "failure-test"},
    )

    assert response.status_code == 500
    assert response.get_json()["error"] == "RuntimeError"
    assert app_module.histories["failure-test"] == []


def test_security_headers_present_on_index_and_api():
    client = app_module.app.test_client()

    index_res = client.get("/")
    assert index_res.status_code == 200
    assert index_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert index_res.headers.get("X-Frame-Options") == "DENY"
    assert index_res.headers.get("Referrer-Policy") == "no-referrer"
    assert "default-src 'self'" in index_res.headers.get("Content-Security-Policy", "")
    assert index_res.headers.get("Cache-Control") != "no-store"

    api_res = client.get("/api/health")
    assert api_res.status_code == 200
    assert api_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert api_res.headers.get("X-Frame-Options") == "DENY"
    assert api_res.headers.get("Cache-Control") == "no-store"


def test_oversized_payload_returns_413():
    client = app_module.app.test_client()
    oversized_body = '{"message": "' + ("x" * (app_module.MAX_REQUEST_BYTES + 100)) + '"}'
    response = client.post(
        "/api/chat",
        data=oversized_body,
        content_type="application/json",
    )

    assert response.status_code == 413
    assert response.get_json() == {"error": "request too large"}


def test_env_helpers_default_safely(monkeypatch):
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    assert app_module._parse_bool_env("FLASK_DEBUG", default=False) is False
    assert app_module._parse_port_env("PORT", default=5000) == 5000

    monkeypatch.setenv("FLASK_DEBUG", "true")
    monkeypatch.setenv("PORT", "8080")
    assert app_module._parse_bool_env("FLASK_DEBUG", default=False) is True
    assert app_module._parse_port_env("PORT", default=5000) == 8080

    monkeypatch.setenv("PORT", "not-a-port")
    assert app_module._parse_port_env("PORT", default=5000) == 5000

    monkeypatch.setenv("PORT", "70000")
    assert app_module._parse_port_env("PORT", default=5000) == 5000

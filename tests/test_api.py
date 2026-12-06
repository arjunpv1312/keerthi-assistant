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

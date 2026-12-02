"""TestClient that carries the per-launch dashboard secret (ADR 0319)."""
from __future__ import annotations

from fastapi.testclient import TestClient


def dashboard_client(app, **kwargs) -> TestClient:
    """A loopback TestClient whose every request presents the person-acting secret."""
    from imprint import dashboard_auth
    client = TestClient(
        app,
        base_url=kwargs.pop('base_url', 'http://127.0.0.1:8420'),
        client=kwargs.pop('client', ('127.0.0.1', 1234)),
        **kwargs,
    )
    client.headers[dashboard_auth.HEADER] = app.state.dashboard_secret
    return client

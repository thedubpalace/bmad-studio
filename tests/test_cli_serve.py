"""review ab26aa7 N1: ``bmad-studio serve`` must not let uvicorn rewrite client.host from X-Forwarded-For."""
from __future__ import annotations

import uvicorn

import bmad_studio.api.app as app_module
from bmad_studio.cli.main import main
from bmad_studio.core.settings import DEFAULT_HOST


def test_serve_disables_uvicorn_proxy_headers(monkeypatch) -> None:
    calls: list[tuple[object, dict]] = []
    sentinel = object()
    monkeypatch.setattr(app_module, "build_checked_app", lambda: sentinel)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.append((app, kwargs)))
    assert main(["serve", "--port", "5999"]) == 0
    assert len(calls) == 1
    app, kwargs = calls[0]
    assert app is sentinel
    assert kwargs["proxy_headers"] is False
    assert kwargs["host"] == DEFAULT_HOST and kwargs["port"] == 5999 and kwargs["workers"] == 1

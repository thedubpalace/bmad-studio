"""Story 1.4 — FastAPI เสิร์ฟ SPA shell, deep link, static assets, OpenAPI → TS types."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bmad_studio.api.app import create_app
from bmad_studio.cli.openapi_ts import render_ts
from bmad_studio.core.settings import REPO_ROOT, Settings

INDEX = '<!doctype html><html lang="en"><body><div id="root"></div><script type="module" src="/assets/app.js"></script></body></html>'


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log('x')", encoding="utf-8")
    return root


@pytest.fixture
def client(settings: Settings, dist: Path) -> TestClient:
    return TestClient(create_app(settings.model_copy(update={"web_dist": dist})))


@pytest.mark.parametrize("path", ["/", "/login", "/p/bmad-studio", "/p/x/flow", "/agents/new", "/bmad/skills/bmad-build", "/changes"])
def test_shell_served_for_root_and_deep_links_without_session(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == INDEX
    assert response.headers["cache-control"] == "no-cache"


def test_static_assets_are_public(client: TestClient) -> None:
    response = client.get("/assets/app.js")
    assert response.status_code == 200 and "console.log" in response.text


@pytest.mark.parametrize("path", ["/assets/%2e%2e/%2e%2e/pyproject.toml", "/assets/..%2f..%2fpyproject.toml",
                                  "/assets/..%5c..%5cpyproject.toml"])
def test_asset_traversal_never_leaves_dist_assets(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert "[project]" not in response.text
    assert response.status_code in {200, 403, 404}  # 200 only when it fell back to the shell
    if response.status_code == 200:
        assert response.text == INDEX


def test_api_paths_never_get_the_shell(client: TestClient) -> None:
    # /api/agents/x มี rule แล้ว (story 7-1) — ไม่มี session = 401 (JSON) ไม่ใช่ shell
    response = client.get("/api/agents/x")
    assert response.status_code == 401 and response.json()["ok"] is False
    for path in ("/api/unknown", "/api/agents/x/unknown"):
        response = client.get(path)
        assert response.status_code == 403 and response.json()["code"] == "not_allowed"


def test_health_still_answers_json(client: TestClient) -> None:
    assert client.get("/health").json() == {"ok": True}


def test_shell_without_build_explains_in_english(settings: Settings, tmp_path: Path) -> None:
    # REQ-052 AC (d): the fallback page the server sends without a build is English
    app_client = TestClient(create_app(settings.model_copy(update={"web_dist": tmp_path / "nothing"})))
    response = app_client.get("/")
    assert response.status_code == 503 and "build" in response.text
    assert '<html lang="en">' in response.text and 'lang="th"' not in response.text


def test_session_exposes_review_url(settings: Settings, client: TestClient) -> None:
    from .conftest import PASSWORD, USERNAME

    data = client.post("/api/login", json={"username": USERNAME, "password": PASSWORD}).json()["data"]
    assert data["review_url"] == settings.review_url
    assert "review_url" not in client.post("/api/logout", headers={"X-CSRF-Token": data["csrf"]}).json()["data"]


# --- subpath reverse proxy: X-Forwarded-Prefix (review ab26aa7 B1) ---

PREFIX_INDEX = ('<!doctype html><html lang="en"><head><meta charset="utf-8" />'
                '<script type="module" crossorigin src="/assets/app.js"></script>'
                '<link rel="stylesheet" crossorigin href="/assets/app.css"></head>'
                '<body><div id="root"></div></body></html>')

# value as the proxy sends it -> nothing may reach the HTML (no meta, no asset rewrite)
HOSTILE_PREFIXES = [
    '/a"><script>alert(1)</script>', "/a'b", "/a<b", "//evil.com", "/\\evil.com", "/a/../b", "/..", "/%2e%2e",
    "/a b", "/a;b", "/a?x", "/a#x", "/a//b", "/a,/b", "studio", "/", "", "   ", "https://evil.com/x",
    "javascript:alert(1)", "/caf\xe9".encode("utf-8"), "/ส".encode("utf-8"), "/a/./b", "/a:b", "/a@b",
]


@pytest.fixture
def prefix_dist(tmp_path: Path) -> Path:
    root = tmp_path / "pdist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(PREFIX_INDEX, encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log('x')", encoding="utf-8")
    return root


def _prefix_client(settings: Settings, dist: Path, *, trusted: str) -> TestClient:
    return TestClient(create_app(settings.model_copy(update={"web_dist": dist, "trusted_proxies": trusted})))


@pytest.mark.parametrize("path", ["/", "/p/bmad-studio/flow"])
def test_prefix_from_trusted_proxy_adds_meta_and_rewrites_assets(settings: Settings, prefix_dist: Path, path: str) -> None:
    client = _prefix_client(settings, prefix_dist, trusted="testclient")
    response = client.get(path, headers={"X-Forwarded-Prefix": "/studio"})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    html = response.text
    assert html.count('<meta name="bmad-base" content="/studio" />') == 1
    assert html.index("<head>") < html.index('name="bmad-base"')
    assert 'src="/studio/assets/app.js"' in html and 'href="/studio/assets/app.css"' in html
    assert '"/assets/' not in html
    assert response.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("trusted, prefix", [("testclient", "/studio"), ("testclient", None), ("", "/studio")])
def test_shell_varies_on_forwarded_prefix(settings: Settings, prefix_dist: Path, trusted: str, prefix: str | None) -> None:
    """review ab26aa7 N4: shared caches must not reuse one prefix's HTML for another (or for the root)."""
    headers = {"X-Forwarded-Prefix": prefix} if prefix else {}
    response = _prefix_client(settings, prefix_dist, trusted=trusted).get("/p/x", headers=headers)
    vary = [item.strip().lower() for item in response.headers.get("vary", "").split(",")]
    assert "x-forwarded-prefix" in vary


@pytest.mark.parametrize("raw, expected", [("/studio/", "/studio"), ("/team/studio", "/team/studio"),
                                           ("  /studio  ", "/studio"), ("/s_1-x", "/s_1-x")])
def test_prefix_is_normalised(settings: Settings, prefix_dist: Path, raw: str, expected: str) -> None:
    html = _prefix_client(settings, prefix_dist, trusted="testclient").get("/", headers={"X-Forwarded-Prefix": raw}).text
    assert f'<meta name="bmad-base" content="{expected}" />' in html
    assert f'src="{expected}/assets/app.js"' in html


def test_prefix_from_untrusted_peer_is_ignored(settings: Settings, prefix_dist: Path) -> None:
    for trusted in ("", "10.0.0.1", "127.0.0.1", "TESTCLIENT"):
        response = _prefix_client(settings, prefix_dist, trusted=trusted).get("/", headers={"X-Forwarded-Prefix": "/studio"})
        assert response.status_code == 200
        assert response.content == PREFIX_INDEX.encode("utf-8"), trusted  # byte-identical index.html


@pytest.mark.parametrize("value", HOSTILE_PREFIXES)
def test_hostile_prefix_never_reaches_html(settings: Settings, prefix_dist: Path, value: str | bytes) -> None:
    response = _prefix_client(settings, prefix_dist, trusted="testclient").get("/", headers={"X-Forwarded-Prefix": value})
    assert response.status_code == 200
    assert response.content == PREFIX_INDEX.encode("utf-8")
    assert "bmad-base" not in response.text and "Location" not in response.headers


def test_prefix_never_changes_api_or_assets(settings: Settings, prefix_dist: Path) -> None:
    client = _prefix_client(settings, prefix_dist, trusted="testclient")
    headers = {"X-Forwarded-Prefix": "/studio"}
    assert client.get("/assets/app.js", headers=headers).text == "console.log('x')"
    assert client.get("/api/unknown", headers=headers).json()["code"] == "not_allowed"


REAL_DIST = REPO_ROOT / "web" / "dist"


@pytest.mark.skipif(not (REAL_DIST / "index.html").is_file(), reason="web/dist not built (npm --prefix web run build)")
def test_real_build_has_no_root_absolute_asset_url_under_prefix(settings: Settings) -> None:
    """review ab26aa7 B2: every asset reference in the shell and in CSS must resolve under the subpath."""
    client = _prefix_client(settings, REAL_DIST, trusted="testclient")
    html = client.get("/p/x/flow", headers={"X-Forwarded-Prefix": "/studio"}).text
    assert '"/assets/' not in html and "'/assets/" not in html
    css_files = sorted((REAL_DIST / "assets").glob("*.css"))
    assert css_files
    for css in css_files:
        served = client.get(f"/assets/{css.name}", headers={"X-Forwarded-Prefix": "/studio"})
        assert served.status_code == 200
        urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", served.text)
        root_absolute = [u for u in urls if u.startswith("/") or "://" in u]
        assert not root_absolute, f"{css.name}: {root_absolute} breaks under a subpath (relative url expected)"


def test_vite_emits_relative_css_urls() -> None:
    """Guard for builds made elsewhere (CI/Docker): CSS asset URLs must stay relative to the CSS file (B2)."""
    config = (REPO_ROOT / "web" / "vite.config.ts").read_text(encoding="utf-8")
    assert "renderBuiltUrl" in config and 'hostType === "css"' in config and "relative: true" in config


def test_generated_ts_types_are_current() -> None:
    schema = create_app(Settings(_env_file=None), check=False).openapi()
    generated = render_ts(schema)
    committed = (REPO_ROOT / "web" / "src" / "api" / "types.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert committed == generated, "run: npm --prefix web run gen:api"
    assert "export interface SessionData" in generated and "review_url?: string | null;" in generated


def test_render_ts_handles_common_shapes() -> None:
    ts = render_ts({"components": {"schemas": {
        "Thing": {"type": "object", "required": ["id"], "properties": {
            "id": {"type": "string"}, "n": {"type": "integer"}, "tags": {"type": "array", "items": {"type": "string"}},
            "kind": {"enum": ["a", "b"]}, "ref": {"$ref": "#/components/schemas/Other"},
            "maybe": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
            "map": {"type": "object", "additionalProperties": {"type": "number"}},
        }},
        "Other": {"type": "string"},
    }}})
    assert "id: string;" in ts and "n?: number;" in ts and "tags?: Array<string>;" in ts
    assert 'kind?: "a" | "b";' in ts and "ref?: Other;" in ts and "maybe?: boolean | null;" in ts
    assert "map?: Record<string, number>;" in ts and "export type Other = string;" in ts

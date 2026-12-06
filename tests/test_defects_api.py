"""Story 9-2 — ``GET /api/defects`` และ ``GET /api/projects/{name}/defects`` (REQ-073 c, AD-12/AD-17)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from bmad_studio.api import access_policy
from bmad_studio.api.app import create_app
from bmad_studio.core import defects
from bmad_studio.api.schemas import DefectsOverviewEnvelope, ProjectDefectsEnvelope
from bmad_studio.core.settings import Settings

from .test_access_policy import registered_routes
from .test_changes_api import Studio
from .test_flow_resolve import project_dir, registry
from .vaultkit import lesson, make_vault, write_note

SHORT = "3aba737"


def _studio(settings: Settings, **extra) -> Studio:
    return Studio(settings.model_copy(update=extra))


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    v = make_vault(tmp_path / "agent-memory")
    write_note(v, "lessons/a.md", lesson("Alpha open", project="alpha", seen=2, what="see reviews/1-1-a.md"))
    write_note(v, "lessons/b.md", lesson("Alpha fixed", project="alpha", tags="[defect, fixed]",
                                         what=f"fixed in {SHORT}"))
    write_note(v, "lessons/c.md", lesson("Ghost", project="ghost"))
    write_note(v, "lessons/plain.md", lesson("Not a defect", tags="[git]", project="alpha"))
    return v


@pytest.fixture
def studio(settings: Settings, vault: Path) -> Studio:
    root = settings.veda_root
    registry(root, {"name": "alpha", "repo": "https://github.com/o/alpha"}, {"name": "beta"})
    (project_dir(root, "alpha") / "reviews").mkdir()
    (project_dir(root, "alpha") / "reviews" / "1-1-a.md").write_text("review", encoding="utf-8")
    return _studio(settings, agent_memory_root=str(vault.parent).replace("\\", "/"))


def test_overview(studio: Studio) -> None:
    response = studio.client.get("/api/defects")
    assert response.status_code == 200
    body = response.json()
    DefectsOverviewEnvelope.model_validate(body)
    data = body["data"]
    assert data["availability"] == {"state": "ok", "reason": None, "unreadable": 0,
                                    "vaultPath": str(Path(studio.settings.agent_memory_root) / "vault")}
    s = data["summary"]
    assert s["totals"]["total"] == 3 and s["totals"]["open"] == 2 and s["totals"]["fixed"] == 1
    assert [r["project"] for r in s["projects"]] == ["alpha", "beta", "ghost"]
    assert s["needsPromoteCount"] == 1 and s["topRecurring"][0]["title"] == "Alpha open"
    assert data["recordCommand"].endswith("--tags defect,defect-tracking,<kind>") and "--project <project>" in data["recordCommand"]
    assert data["memoryUrl"] == "http://127.0.0.1:5022"


def test_project_list(studio: Studio) -> None:
    body = studio.client.get("/api/projects/alpha/defects").json()
    ProjectDefectsEnvelope.model_validate(body)
    data = body["data"]
    assert data["project"] == "alpha" and data["summary"]["total"] == 2
    items = {d["title"]: d for d in data["defects"]}
    assert set(items) == {"Alpha open", "Alpha fixed"}
    assert items["Alpha open"]["evidence"] == [{"kind": "review", "path": "reviews/1-1-a.md", "exists": True}]
    assert items["Alpha fixed"]["fixRefs"] == [{"sha": SHORT, "url": f"https://github.com/o/alpha/commit/{SHORT}"}]
    assert items["Alpha open"]["needsPromote"] is True and items["Alpha open"]["memoryUrl"]
    root = studio.settings.agent_memory_root
    assert items["Alpha open"]["promoteCommand"] == (
        f'node "{root}/cli.js" promote lessons/a.md --topic defect-tracking --project alpha')
    assert items["Alpha fixed"]["promoteCommand"] is None  # seen 1
    assert "--project alpha " in data["recordCommand"]
    empty = studio.client.get("/api/projects/beta/defects").json()["data"]
    assert empty["defects"] == [] and empty["summary"]["total"] == 0


def test_unknown_project_is_404(studio: Studio) -> None:
    for name in ("ghost", "Alpha", "a%20b", "CON"):
        response = studio.client.get(f"/api/projects/{name}/defects")
        assert response.status_code == 404 and response.json()["code"] == "project_not_found"


def test_partial_counts_unreadable(studio: Studio, vault: Path) -> None:
    write_note(vault, "lessons/broken.md", "---\ntags: [x\n---\n")
    data = studio.client.get("/api/defects").json()["data"]
    assert data["availability"]["state"] == "partial" and data["availability"]["unreadable"] == 1
    assert data["summary"]["totals"]["total"] == 3


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"])
def test_datetime_edges_do_not_break_routes(studio: Studio, vault: Path, value: str) -> None:
    write_note(vault, "lessons/edge.md", lesson("Edge", project="alpha", created=value,
                                                extra=f"last_seen: {value}"))
    for path in ("/api/defects", "/api/projects/alpha/defects"):
        response = studio.client.get(path)
        assert response.status_code == 200, path
        assert response.json()["data"]["availability"]["state"] == "ok"
    items = studio.client.get("/api/projects/alpha/defects").json()["data"]["defects"]
    assert any(d["title"] == "Edge" for d in items)


def test_failing_note_is_skipped_and_counted_partial(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    real = defects.classify

    def boom(note, ctx):
        if note.path == "lessons/a.md":
            raise OverflowError("date value out of range")
        return real(note, ctx)

    monkeypatch.setattr(defects, "classify", boom)
    for path in ("/api/defects", "/api/projects/alpha/defects"):
        response = studio.client.get(path)
        assert response.status_code == 200, path
        availability = response.json()["data"]["availability"]
        assert availability["state"] == "partial" and availability["unreadable"] == 1
    data = studio.client.get("/api/defects").json()["data"]
    assert data["summary"]["totals"]["total"] == 2  # a.md ถูกข้าม เหลือ b, c


@pytest.mark.parametrize("case, reason", [("unset", "not_configured"), ("missing", "vault_not_found")])
def test_unavailable_is_200_without_numbers_and_other_routes_work(settings: Settings, tmp_path: Path,
                                                                    case: str, reason: str) -> None:
    registry(settings.veda_root, {"name": "alpha"})
    extra = {} if case == "unset" else {"agent_memory_root": str(tmp_path / "nowhere").replace("\\", "/")}
    studio = _studio(settings, **extra)
    response = studio.client.get("/api/defects")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["availability"]["state"] == "unavailable" and data["availability"]["reason"] == reason
    assert data["summary"] is None
    assert not any(ch.isdigit() for ch in data["availability"]["reason"])
    project = studio.client.get("/api/projects/alpha/defects").json()["data"]
    assert project["defects"] is None and project["summary"] is None
    assert (data["recordCommand"] is None) is (case == "unset")
    assert studio.client.get("/api/projects").status_code == 200
    assert studio.client.get("/api/projects/alpha/flow-status").status_code in (200, 422)


def test_requires_session_and_read_permission(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    assert client.get("/api/defects").status_code == 401
    assert client.get("/api/projects/alpha/defects").status_code == 401
    for path in ("/api/defects", "/api/projects/x/defects"):
        rule = access_policy.match("GET", path)
        assert rule is not None and rule.permission == access_policy.STUDIO_READ


def test_only_get_routes_for_defects(settings: Settings) -> None:
    app = create_app(settings)
    defect_routes = [(m, p) for m, p in registered_routes(app) if p.startswith("/api/defects") or p.endswith("/defects")]
    assert sorted(defect_routes) == [("GET", "/api/defects"), ("GET", "/api/projects/{name}/defects")]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert access_policy.match(method, "/api/defects") is None
        assert access_policy.match(method, "/api/projects/alpha/defects") is None


def test_response_under_one_second_with_realistic_vault(settings: Settings, tmp_path: Path) -> None:
    v = make_vault(tmp_path / "am")
    for i in range(200):
        tags = "[defect, deploy]" if i % 3 == 0 else "[git]"
        write_note(v, f"lessons/n{i:03}.md", lesson(f"Lesson {i}", tags=tags, seen=1 + i % 3,
                                                    what=f"see reviews/1-{i}.md fixed {SHORT}"))
    registry(settings.veda_root, {"name": "alpha"})
    studio = _studio(settings, agent_memory_root=str(v.parent).replace("\\", "/"))
    for _ in range(2):  # ครั้งแรก (parse ทั้งหมด) และครั้งที่สอง (cache)
        start = time.perf_counter()
        response = studio.client.get("/api/defects")
        assert response.status_code == 200 and time.perf_counter() - start < 1.0
    assert response.json()["data"]["summary"]["totals"]["total"] == 67


@pytest.mark.parametrize("url", ["http://", "http:///x", "https://user@evil.example", "ftp://h", "http://h/a b"])
def test_memory_url_requires_host(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, agent_memory_url=url)


def test_memory_url_accepts_host() -> None:
    assert Settings(_env_file=None, agent_memory_url="http://127.0.0.1:5022/").agent_memory_url == "http://127.0.0.1:5022"

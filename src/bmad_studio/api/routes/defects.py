"""``GET /api/defects`` และ ``GET /api/projects/{name}/defects`` (REQ-073/074, AD-15..17) — อ่านอย่างเดียว.

ข้อมูลมาจาก :class:`~bmad_studio.adapters.memory_vault.MemoryVault` (อ่านไฟล์ vault ตรง) และสถานะ/ยอดรวมมาจาก
:mod:`bmad_studio.core.defects` ที่เดียว. vault ไม่พร้อม = HTTP 200 + ``availability.state = "unavailable"``
(ไม่มีตัวเลข) — route อื่นไม่ได้รับผลกระทบ. ไม่มี route ที่ไม่ใช่ GET ในไฟล์นี้ (v1 ไม่เขียน vault).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from bmad_studio.adapters.memory_vault import MemoryVault, VaultSnapshot
from bmad_studio.api.envelope import ok
from bmad_studio.api.schemas import ERRORS, DefectsOverviewEnvelope, ProjectDefectsEnvelope
from bmad_studio.core import defects
from bmad_studio.core.flow.status import find_project, read_registry
from bmad_studio.core.paths import VedaPaths

router = APIRouter()
PROJECT_ERRORS = {**ERRORS, 404: ERRORS[403]}


def _availability(snapshot: VaultSnapshot, failed: int = 0) -> dict[str, Any]:
    """``failed`` = note ที่ parse ได้แต่ classify ไม่ได้ (review 9-2 B1) — นับรวมใน ``unreadable`` → ``partial``."""
    unreadable = snapshot.unreadable + failed
    state = "partial" if snapshot.available and unreadable else snapshot.state
    return {"state": state, "reason": snapshot.reason, "unreadable": unreadable, "vaultPath": snapshot.vault_path}


def _context(request: Request, entries: list[dict[str, Any]]) -> defects.ProjectContext:
    paths: VedaPaths = request.app.state.bmad.paths
    settings = request.app.state.settings
    return defects.ProjectContext(paths, entries, settings.agent_memory_url, settings.agent_memory_root)


def _overview(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    vault: MemoryVault = request.app.state.memory_vault
    entries = read_registry(request.app.state.bmad.paths)
    snapshot = vault.read()
    data: dict[str, Any] = {"availability": _availability(snapshot), "summary": None,
                            "recordCommand": defects.record_command(settings.agent_memory_root),
                            "memoryUrl": settings.agent_memory_url}
    if snapshot.available:
        items, failed = defects.collect(snapshot.notes, _context(request, entries))
        data["availability"] = _availability(snapshot, failed)
        data["summary"] = defects.summarize(items, [e["name"] for e in entries])
    return data


def _project(request: Request, name: str) -> dict[str, Any]:
    settings = request.app.state.settings
    paths = request.app.state.bmad.paths
    entry = find_project(paths, name)  # 404 project_not_found เมื่อไม่อยู่ใน registry
    entries = read_registry(paths)
    snapshot = request.app.state.memory_vault.read()
    data: dict[str, Any] = {"project": entry["name"], "availability": _availability(snapshot), "defects": None,
                            "summary": None,
                            "recordCommand": defects.record_command(settings.agent_memory_root, entry["name"]),
                            "memoryUrl": settings.agent_memory_url}
    if snapshot.available:
        items, failed = defects.collect(snapshot.notes, _context(request, entries), entry["name"])
        data["availability"] = _availability(snapshot, failed)
        data["defects"] = items
        data["summary"] = defects.summarize(items, [entry["name"]])["projects"][0]
    return data


@router.get("/api/defects", response_model=DefectsOverviewEnvelope, responses=ERRORS)
async def defects_overview(request: Request) -> JSONResponse:
    return ok(await run_in_threadpool(_overview, request))


@router.get("/api/projects/{name}/defects", response_model=ProjectDefectsEnvelope, responses=PROJECT_ERRORS)
async def project_defects(request: Request, name: str) -> JSONResponse:
    return ok(await run_in_threadpool(_project, request, name))

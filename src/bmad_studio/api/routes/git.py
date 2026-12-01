"""Routes สำหรับ Git awareness และ confirmed commit (REQ-044, AD-5, AD-11, AD-12).

- ``GET /api/git/status`` (``studio.read``) — สถานะ 2 repo (veda และ .claude/agents)
- ``POST /api/git/{repo}/preview`` (``studio.write``) — ตรวจไฟล์/ข้อความและออก confirm token (kind ``git-commit``)
- ``POST /api/git/{repo}/commit`` (``studio.write``) — ยืนยันด้วย token แล้ว commit เฉพาะไฟล์ที่เลือก (ไม่ push)
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bmad_studio.api import auth
from bmad_studio.api.envelope import ok
from bmad_studio.api.routes.changes import session_fingerprint
from bmad_studio.api.schemas import (
    CHANGE_ERRORS,
    GitCommitEnvelope,
    GitPreviewEnvelope,
    GitStatusEnvelope,
)
from bmad_studio.core.errors import StudioError

router = APIRouter()


class GitPreviewBody(BaseModel):
    files: list[str] = Field(min_length=1, max_length=500)
    message: str = Field(min_length=1, max_length=4096)


class GitCommitBody(BaseModel):
    preview_id: str = Field(min_length=1, max_length=64)
    confirm_token: str = Field(min_length=1, max_length=200)


def _git(request: Request):
    service = request.app.state.git
    if service is None:
        raise StudioError("git_unavailable", "Git status service is unavailable", 503)
    return service


@router.get("/api/git/status", response_model=GitStatusEnvelope, responses=CHANGE_ERRORS)
def git_status(request: Request) -> JSONResponse:
    """Git status of veda and of the .claude/agents submodule, separately (REQ-044, story 8-1)."""
    return ok(_git(request).status())


@router.post("/api/git/{repo}/preview", response_model=GitPreviewEnvelope, responses=CHANGE_ERRORS)
def git_preview(repo: str, body: GitPreviewBody, request: Request) -> JSONResponse:
    """Preview a commit and issue a confirm token of kind ``git-commit`` (REQ-044, story 8-2)."""
    session: auth.Session = request.state.session
    return ok(_git(request).preview_commit(repo, body.files, body.message, session_fingerprint(session), session.username))


@router.post("/api/git/{repo}/commit", response_model=GitCommitEnvelope, responses=CHANGE_ERRORS)
def git_commit(repo: str, body: GitCommitBody, request: Request) -> JSONResponse:
    """Commit only the selected files with a confirm token; never pushes (REQ-044, story 8-2)."""
    session: auth.Session = request.state.session
    audit = request.app.state.audit

    def record(entry: dict[str, Any]) -> None:
        audit.audit({**entry, "role": request.state.role, "ip": auth.client_ip(request)})

    result = _git(request).commit(
        repo,
        body.preview_id,
        body.confirm_token,
        session_fingerprint(session),
        session.username,
        audit=record,
    )
    return ok(result)

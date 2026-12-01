"""``GET /api/agents`` และ ``GET /api/agents/{name}`` (REQ-042, story 7-1) — อ่านอย่างเดียว.

การเขียนไฟล์ agent ทุกทางผ่าน ``POST /api/changes/preview|commit`` (kind ``agent``/``agent-delete``/``revert``)
ซึ่งรัน :func:`bmad_studio.core.agents.validate_change` ตัวเดียว (AD-14). description/body ส่งเป็นข้อมูลล้วน.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from bmad_studio.api.envelope import ok
from bmad_studio.api.schemas import ERRORS, AgentDetailEnvelope, AgentDraftCheckEnvelope, AgentListEnvelope
from bmad_studio.core.agents import agent_detail, check_draft, list_agents

router = APIRouter()


@router.get("/api/agents", response_model=AgentListEnvelope, responses=ERRORS)
async def agents(request: Request) -> JSONResponse:
    return ok(await run_in_threadpool(list_agents, request.app.state.bmad.paths))


@router.get("/api/agents/{name}", response_model=AgentDetailEnvelope, responses={**ERRORS, 404: ERRORS[401]})
async def agent(name: str, request: Request) -> JSONResponse:
    return ok(await run_in_threadpool(agent_detail, request.app.state.bmad.paths, name))


class AgentDraftBody(BaseModel):
    fields: dict[str, Any]
    create: bool = False


@router.post("/api/agents/{name}/validate", response_model=AgentDraftCheckEnvelope, responses=ERRORS)
async def validate_draft(name: str, body: AgentDraftBody, request: Request) -> JSONResponse:
    """Validate an agent form draft live (REQ-042 b, story 7-2) with the same validator as the pipeline; writes nothing."""
    payload = {"fields": body.fields, "create": body.create}
    return ok(await run_in_threadpool(check_draft, request.app.state.bmad.paths, name, payload,
                                      request.app.state.settings.resolver_project))

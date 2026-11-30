"""เสิร์ฟ SPA ที่ build แล้ว (``web/dist``): ``/assets/*`` เป็น static และทุก path อื่นที่ไม่ใช่ ``/api`` ได้ shell เดียว.

shell ไม่มีข้อมูล — หน้าจอขอ ``/api/session`` เองแล้วแสดงฟอร์ม login ถ้ายังไม่มี session (AD-3).
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from bmad_studio.api.envelope import error_response

_SAFE_PREFIX = re.compile(r"^/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*$")


def _forwarded_prefix(request: Request) -> str:
    """อ่าน X-Forwarded-Prefix เฉพาะเมื่อ peer อยู่ใน trusted_proxies และตรง allowlist (กัน HTML injection)."""
    peer = request.client.host if request.client else ""
    if peer not in request.app.state.settings.trusted_proxy_hosts():
        return ""
    raw = request.headers.get("x-forwarded-prefix", "").strip().rstrip("/")
    return raw if _SAFE_PREFIX.fullmatch(raw) else ""


NOT_BUILT = """<!doctype html><html lang="en"><meta charset="utf-8"><title>bmad-studio</title>
<body style="background:#1b2230;color:#eef2f8;font-family:system-ui,'Segoe UI',sans-serif;padding:32px">
<p>Web UI is not built — run <code>npm --prefix web run build</code> or start via start-service.ps1</p></body></html>"""


def mount_assets(app: FastAPI, dist: Path) -> None:
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")


def shell(path: str, request: Request) -> Response:
    if path == "api" or path.startswith("api/"):
        return error_response(404, "not_found", "Requested resource not found")
    index = Path(request.app.state.settings.web_dist) / "index.html"
    if not index.is_file():
        return HTMLResponse(NOT_BUILT, status_code=503, headers={"Cache-Control": "no-store"})
    prefix = _forwarded_prefix(request)
    # the same URL gives different HTML per trusted X-Forwarded-Prefix: shared caches must key on it (review ab26aa7 N4)
    headers = {"Cache-Control": "no-cache", "Vary": "X-Forwarded-Prefix"}
    if prefix:
        html = index.read_text(encoding="utf-8")
        meta = f'<meta name="bmad-base" content="{prefix}" />'
        if "<head>" in html:
            html = html.replace("<head>", f"<head>\n    {meta}", 1)
        else:
            html = meta + html
        html = html.replace('"/assets/', f'"{prefix}/assets/')
        return HTMLResponse(html, headers=headers)
    return FileResponse(index, media_type="text/html; charset=utf-8", headers=headers)


def install_shell(app: FastAPI) -> None:
    """ต้องเรียกหลัง route อื่นทั้งหมด: catch-all ของ SPA shell (เฉพาะ GET)."""
    app.add_api_route("/{path:path}", shell, methods=["GET"], include_in_schema=False)

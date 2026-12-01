"""Core logic สำหรับ Git awareness และ confirmed commit โดยไม่ push (REQ-044, AD-5, AD-11).

- อ่านสถานะของ 2 repo แยกกันเสมอ: ``veda`` (VEDA_ROOT) และ ``agents`` (``.claude/agents`` submodule)
- แยกไฟล์ dirty ที่แอปนี้เขียน (จาก ``changes.jsonl`` ที่ผ่าน PathGuard) ออกจากไฟล์ dirty อื่น
- ปฏิเสธการ commit ``veda`` เมื่อ submodule ``.claude/agents`` ยังมีไฟล์ของแอปค้างอยู่
- การ commit ใช้ preview + HMAC confirm token (kind ``git-commit``) และตรวจซ้ำใต้ lock ก่อนรัน ``git commit --only``
- ห้าม import FastAPI และไม่มีโค้ดส่งออกไปยัง remote
"""
from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bmad_studio.adapters import git as git_adapter
from bmad_studio.adapters.state import RuntimeState, valid_id
from bmad_studio.core.errors import StudioError
from bmad_studio.core.path_guard import PathGuard
from bmad_studio.core.paths import VedaPaths
from bmad_studio.core.writes import MAX_PREVIEWS, TOKEN_TTL_SECONDS

REPOS = ("veda", "agents")
AGENTS_SUBMODULE = ".claude/agents"
AGENTS_PREFIX = ".claude/agents/"
MAX_COMMIT_MESSAGE = 4096
MAX_COMMIT_FILES = 500
_GIT_TOKEN_CONTEXT = b"bmad-studio git-commit-token v1"
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

AuditCallback = Callable[[dict[str, Any]], None]


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sign_token(
    secret: bytes,
    preview_id: str,
    repo: str,
    files: Sequence[str],
    message: str,
    session_fp: str,
    expires_at: int,
) -> str:
    files_hash = _sha_text("\0".join(sorted(files)))
    msg_hash = _sha_text(message)
    payload = f"{preview_id}|git-commit|{repo}|{files_hash}|{msg_hash}|{session_fp}|{expires_at}".encode("utf-8")
    return hmac.new(secret, _GIT_TOKEN_CONTEXT + b"|" + payload, hashlib.sha256).hexdigest()


def _clean_message(message: object) -> str:
    if not isinstance(message, str):
        raise StudioError("git_message_invalid", "Commit message must be a string", 422)
    if "\r" in message and "\r\n" not in message:
        raise StudioError("git_message_invalid", "Commit message contains a lone CR character", 422)
    normalized = message.replace("\r\n", "\n")
    if "\r" in normalized or _CTRL_RE.search(normalized):
        raise StudioError("git_message_invalid", "Commit message contains disallowed control characters", 422)
    trimmed = normalized.strip()
    if not trimmed:
        raise StudioError("git_message_empty", "Please enter a commit message", 422)
    if len(trimmed) > MAX_COMMIT_MESSAGE:
        raise StudioError("git_message_too_long", f"Commit message exceeds {MAX_COMMIT_MESSAGE} characters", 422)
    return trimmed


def _clean_files(files: object) -> list[str]:
    if not isinstance(files, list) or not files:
        raise StudioError("git_files_empty", "Please select at least 1 file", 422)
    if len(files) > MAX_COMMIT_FILES:
        raise StudioError("git_files_too_many", f"Cannot select more than {MAX_COMMIT_FILES} files at once", 422)
    seen: set[str] = set()
    out: list[str] = []
    for item in files:
        if not isinstance(item, str) or not item or item.startswith("-") or "\\" in item or "\0" in item:
            raise StudioError("git_file_invalid", "Invalid file path selected", 422)
        if _CTRL_RE.search(item) or item.startswith("/") or ".." in item.split("/"):
            raise StudioError("git_file_invalid", "Invalid file path selected", 422)
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _status_label(entry: git_adapter.GitEntry) -> str:
    if entry.untracked:
        return "untracked"
    if "D" in entry.xy:
        return "deleted"
    if "A" in entry.xy:
        return "added"
    if "R" in entry.xy:
        return "renamed"
    return "modified"


class GitService:
    """บริการอ่านสถานะ git และทำ confirmed commit แบบสองขั้น (AD-5, AD-11)."""

    def __init__(
        self,
        paths: VedaPaths,
        guard: PathGuard,
        state: RuntimeState,
        secret: bytes | str,
        *,
        timeout: float = git_adapter.DEFAULT_GIT_TIMEOUT,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.paths = paths
        self.guard = guard
        self.state = state
        self._secret = secret.encode("utf-8") if isinstance(secret, str) else secret
        self.timeout = timeout
        self.clock = clock or time.time
        self._lock = threading.Lock()

    def _repo_dir(self, repo: str) -> Path:
        if repo == "veda":
            return self.paths.root
        if repo == "agents":
            return self.paths.agents_dir
        raise StudioError("git_unknown_repo", "Unknown repository", 404)

    def _studio_managed_paths(self) -> tuple[set[str], set[str], bool]:
        """(ไฟล์ที่แอปเขียนใน veda, ไฟล์ที่แอปเขียนใน .claude/agents, แอปเคยเขียนใน .claude/agents ไหม)."""
        veda_paths: set[str] = set()
        agents_paths: set[str] = set()
        for entry in self.state.read_changes():
            candidates = [entry.get("path"), entry.get("archived_to")]
            for raw in candidates:
                if not isinstance(raw, str) or not raw:
                    continue
                try:
                    checked = self.guard.check_writable(raw)
                except StudioError:
                    continue
                if checked.rel.startswith(AGENTS_PREFIX):
                    rel_agent = checked.rel[len(AGENTS_PREFIX):]
                    if rel_agent:
                        agents_paths.add(rel_agent)
                else:
                    veda_paths.add(checked.rel)
        return veda_paths, agents_paths, bool(agents_paths)

    def _serialize_file(self, entry: git_adapter.GitEntry, *, studio: bool, pointer: bool = False) -> dict[str, Any]:
        return {
            "path": entry.path,
            "status": _status_label(entry),
            "xy": entry.xy,
            "staged": entry.staged,
            "unstaged": entry.unstaged,
            "untracked": entry.untracked,
            "studio": studio,
            "isSubmodulePointer": pointer,
        }

    def status(self) -> dict[str, Any]:
        """``GET /api/git/status`` — สถานะ 2 repo แยกกันเสมอ (veda และ .claude/agents)."""
        veda_managed, agents_managed, touched_agents = self._studio_managed_paths()
        veda_raw = git_adapter.repo_status(self.paths.root, timeout=self.timeout)
        agents_raw = git_adapter.repo_status(self.paths.agents_dir, timeout=self.timeout)

        # -- agents submodule --
        agents_studio: list[dict[str, Any]] = []
        agents_other: list[dict[str, Any]] = []
        if agents_raw.available:
            for entry in agents_raw.entries:
                if entry.path in agents_managed:
                    agents_studio.append(self._serialize_file(entry, studio=True))
                else:
                    agents_other.append(self._serialize_file(entry, studio=False))

        # -- veda main repo --
        veda_studio: list[dict[str, Any]] = []
        veda_other: list[dict[str, Any]] = []
        submodule_pointer_changed = False
        if veda_raw.available:
            for entry in veda_raw.entries:
                if entry.path == AGENTS_SUBMODULE and entry.submodule.startswith("S"):
                    pointer_changed = len(entry.submodule) >= 2 and entry.submodule[1] == "C"
                    if pointer_changed:
                        submodule_pointer_changed = True
                        if touched_agents:
                            veda_studio.append(self._serialize_file(entry, studio=True, pointer=True))
                        else:
                            veda_other.append(self._serialize_file(entry, studio=False, pointer=True))
                    else:
                        veda_other.append(self._serialize_file(entry, studio=False, pointer=False))
                elif entry.path in veda_managed:
                    veda_studio.append(self._serialize_file(entry, studio=True))
                else:
                    veda_other.append(self._serialize_file(entry, studio=False))

        if not agents_raw.available:
            can_commit_veda = False
            veda_blocked_reason: str | None = "Cannot read .claude/agents submodule status — commit to veda is blocked until resolved"
        elif agents_studio:
            can_commit_veda = False
            veda_blocked_reason = (
                f"Submodule .claude/agents has {len(agents_studio)} uncommitted bmad-studio file(s) — "
                "commit .claude/agents first"
            )
        else:
            can_commit_veda = True
            veda_blocked_reason = None

        non_pointer_veda_dirty = sum(1 for f in veda_studio if not f["isSubmodulePointer"])
        studio_dirty_count = len(agents_studio) + non_pointer_veda_dirty

        if not veda_raw.available or not agents_raw.available:
            badge_state = "error"
        elif studio_dirty_count > 0:
            badge_state = "dirty"
        elif submodule_pointer_changed:
            badge_state = "submodule"
        else:
            badge_state = "clean"

        veda_dict = {
            "id": "veda",
            "label": "veda",
            "available": veda_raw.available,
            "error": veda_raw.error,
            "branch": veda_raw.branch,
            "ahead": veda_raw.ahead,
            "behind": veda_raw.behind,
            "submodulePointerChanged": submodule_pointer_changed,
            "canCommit": veda_raw.available and can_commit_veda,
            "blockedReason": veda_blocked_reason if veda_raw.available else veda_raw.error,
            "studioFiles": veda_studio,
            "otherFiles": veda_other,
        }
        agents_dict = {
            "id": "agents",
            "label": AGENTS_SUBMODULE,
            "available": agents_raw.available,
            "error": agents_raw.error,
            "branch": agents_raw.branch,
            "ahead": agents_raw.ahead,
            "behind": agents_raw.behind,
            "submodulePointerChanged": False,
            "canCommit": agents_raw.available,
            "blockedReason": None if agents_raw.available else agents_raw.error,
            "studioFiles": agents_studio,
            "otherFiles": agents_other,
        }
        return {
            "badgeState": badge_state,
            "studioDirtyCount": studio_dirty_count,
            "submodulePointerChanged": submodule_pointer_changed,
            "repos": [veda_dict, agents_dict],
        }

    def _validate_selection(self, repo: str, files: Sequence[str]) -> tuple[dict[str, Any], list[str]]:
        """ตรวจ repo + รายการไฟล์ที่เลือกกับสถานะ git ปัจจุบัน; คืน (repo_status_dict, untracked_paths)."""
        snapshot = self.status()
        repo_info = next((r for r in snapshot["repos"] if r["id"] == repo), None)
        if repo_info is None:
            raise StudioError("git_unknown_repo", "Unknown repository", 404)
        if not repo_info["available"]:
            raise StudioError("git_unavailable", repo_info["error"] or "Cannot read git status", 503)
        if repo == "veda" and not repo_info["canCommit"]:
            raise StudioError(
                "git_submodule_dirty",
                repo_info["blockedReason"] or "Submodule .claude/agents has uncommitted bmad-studio files — commit it first",
                409,
            )
        allowed = {f["path"]: f for f in repo_info["studioFiles"]}
        rejected = [p for p in files if p not in allowed]
        if rejected:
            raise StudioError(
                "git_file_not_allowed",
                "Some selected files were not edited in bmad-studio or have no pending changes — only dirty bmad-studio files can be committed",
                422,
                {"files": rejected[:20]},
            )
        untracked = [p for p in files if allowed[p]["untracked"]]
        return repo_info, untracked

    def preview_commit(
        self,
        repo: str,
        files: object,
        message: object,
        session_fp: str,
        actor: str,
    ) -> dict[str, Any]:
        """``POST /api/git/{repo}/preview`` — สร้าง preview + confirm token kind ``git-commit`` (AD-5, AD-11)."""
        self._repo_dir(repo)
        clean_files = _clean_files(files)
        clean_msg = _clean_message(message)
        self._validate_selection(repo, clean_files)

        now = self.clock()
        self.state.sweep_previews(TOKEN_TTL_SECONDS, now)
        if self.state.count_previews() >= MAX_PREVIEWS:
            raise StudioError("too_many_previews", "Too many pending previews — try again shortly", 429)

        preview_id = uuid.uuid4().hex
        expires_at = int(now + TOKEN_TTL_SECONDS)
        token = _sign_token(self._secret, preview_id, repo, clean_files, clean_msg, session_fp, expires_at)
        meta = {
            "kind": "git-commit",
            "repo": repo,
            "files": clean_files,
            "message": clean_msg,
            "session_fp": session_fp,
            "actor": actor,
            "expires_at": expires_at,
            "created_at": _utc_iso(now),
        }
        self.state.save_preview(preview_id, meta, clean_msg.encode("utf-8"))
        return {
            "preview_id": preview_id,
            "kind": "git-commit",
            "repo": repo,
            "files": clean_files,
            "message": clean_msg,
            "confirm_token": token,
            "expires_at": _utc_iso(expires_at),
            "noPush": True,
        }

    def commit(
        self,
        repo: str,
        preview_id: str,
        confirm_token: str,
        session_fp: str,
        actor: str,
        *,
        audit: AuditCallback,
    ) -> dict[str, Any]:
        """``POST /api/git/{repo}/commit`` — ยืนยันด้วย token แล้วรัน ``git commit --only -- <pathspec>`` (ไม่ push)."""
        repo_dir = self._repo_dir(repo)
        if not valid_id(preview_id):
            raise StudioError("invalid_token", "Confirmation token is invalid or expired", 403)
        loaded = self.state.load_preview(preview_id)
        if loaded is None:
            raise StudioError("invalid_token", "Confirmation token is invalid or expired", 403)
        meta, _proposed = loaded
        if meta.get("kind") != "git-commit" or meta.get("repo") != repo:
            raise StudioError("invalid_token", "Confirmation token does not match this commit request", 403)

        files = meta.get("files")
        message = meta.get("message")
        expires_at = meta.get("expires_at")
        if not isinstance(files, list) or not isinstance(message, str) or not isinstance(expires_at, int):
            raise StudioError("invalid_token", "Preview data is corrupted", 403)
        if meta.get("session_fp") != session_fp:
            raise StudioError("invalid_token", "Confirmation token does not match current session", 403)

        expected = _sign_token(self._secret, preview_id, repo, files, message, session_fp, expires_at)
        if not hmac.compare_digest(expected, confirm_token):
            raise StudioError("invalid_token", "Invalid confirmation token", 403)

        existing = self.state.load_result(preview_id)
        if existing is not None:
            return existing

        if self.clock() > expires_at:
            raise StudioError("token_expired", "Confirmation token expired — create a new commit preview", 409)

        with self._lock:
            existing = self.state.load_result(preview_id)
            if existing is not None:
                return existing

            try:
                _repo_info, untracked = self._validate_selection(repo, files)
            except StudioError as exc:
                if exc.code == "git_file_not_allowed":
                    raise StudioError(
                        "git_status_changed",
                        "File status changed after preview was created — refresh status and try again",
                        409,
                        exc.details,
                    ) from None
                raise

            audit({"event": "git_commit", "phase": "requested", "repo": repo, "files": files, "actor": actor})
            sha, err = git_adapter.commit_selected(repo_dir, files, untracked, message, timeout=self.timeout)
            audit({
                "event": "git_commit",
                "phase": "result",
                "repo": repo,
                "files": files,
                "actor": actor,
                "ok": err is None,
                "sha": sha,
            })
            if err is not None:
                raise StudioError("git_commit_failed", err, 422)

            after = self.status()
            result = {
                "commit_sha": sha,
                "repo": repo,
                "files": files,
                "message": message,
                "committed_at": _utc_iso(self.clock()),
                "noPush": True,
                "submodulePointerChanged": bool(after["submodulePointerChanged"]),
            }
            self.state.save_result(preview_id, result)
            return result

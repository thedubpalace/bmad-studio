"""Driven adapter สำหรับ git subprocess แบบอ่านสถานะและ commit เฉพาะ path ที่เลือก (REQ-044, AD-11).

- ใช้ ``git -C <repo>`` เสมอ ไม่ใช้ shell (`shell=False`) และไม่เปิด/เขียนไฟล์เอง (ส่งข้อความ commit ผ่าน stdin `-F -`)
- อ่านสถานะด้วย ``status --porcelain=v2 --branch -z`` พร้อม ``-c core.quotePath=false`` เพื่อรองรับชื่อไฟล์ภาษาไทย/ช่องว่าง
- ไม่มีคำสั่งส่งออกไปยัง remote (AD-11: non-goal ของ MVP)
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

DEFAULT_GIT_TIMEOUT = 15.0
MAX_STATUS_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class GitEntry:
    """รายการไฟล์ dirty หนึ่งรายการจาก ``git status --porcelain=v2 -z``."""

    path: str
    xy: str
    staged: bool
    unstaged: bool
    untracked: bool
    submodule: str  # "N..." หรือ "S<c><m><u>"


@dataclass(frozen=True)
class RepoStatus:
    """สถานะของ git repository หนึ่งตัว."""

    available: bool
    error: str | None = None
    branch: str | None = None
    ahead: int | None = None
    behind: int | None = None
    entries: tuple[GitEntry, ...] = ()


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    return env


def _run_git(
    repo_dir: Path,
    args: Sequence[str],
    *,
    timeout: float = DEFAULT_GIT_TIMEOUT,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", str(repo_dir), "--literal-pathspecs", "-c", "core.quotePath=false", *args]
    return subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
        env=_clean_env(),
    )


def parse_porcelain_v2_z(output: str) -> tuple[str | None, int | None, int | None, list[GitEntry]]:
    """แยกผลลัพธ์ของ ``git status --porcelain=v2 --branch -z``."""
    branch: str | None = None
    ahead: int | None = None
    behind: int | None = None
    entries: list[GitEntry] = []

    tokens = output.split("\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        if tok.startswith("# "):
            if tok.startswith("# branch.head "):
                branch = tok[len("# branch.head "):]
            elif tok.startswith("# branch.ab "):
                parts = tok[len("# branch.ab "):].split()
                for part in parts:
                    if part.startswith("+") and part[1:].isdigit():
                        ahead = int(part[1:])
                    elif part.startswith("-") and part[1:].isdigit():
                        behind = int(part[1:])
            continue
        if tok.startswith("? "):
            path = tok[2:]
            entries.append(GitEntry(path=path, xy="??", staged=False, unstaged=True, untracked=True, submodule="N..."))
            continue
        if tok.startswith("! "):
            continue
        if tok.startswith("1 "):
            # 1 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <path>
            parts = tok.split(" ", 8)
            if len(parts) < 9:
                continue
            xy, sub, path = parts[1], parts[2], parts[8]
            staged = len(xy) >= 1 and xy[0] != "."
            unstaged = len(xy) >= 2 and xy[1] != "."
            entries.append(GitEntry(path=path, xy=xy, staged=staged, unstaged=unstaged, untracked=False, submodule=sub))
            continue
        if tok.startswith("2 "):
            # 2 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <X><score> <path>\0<origPath>
            parts = tok.split(" ", 9)
            if i < len(tokens):
                i += 1  # ข้าม origPath
            if len(parts) < 10:
                continue
            xy, sub, path = parts[1], parts[2], parts[9]
            staged = len(xy) >= 1 and xy[0] != "."
            unstaged = len(xy) >= 2 and xy[1] != "."
            entries.append(GitEntry(path=path, xy=xy, staged=staged, unstaged=unstaged, untracked=False, submodule=sub))
            continue
        if tok.startswith("u "):
            # u <XY> <sub> <m1> <m2> <m3> <mW> <h1> <h2> <h3> <path>
            parts = tok.split(" ", 10)
            if len(parts) < 11:
                continue
            xy, sub, path = parts[1], parts[2], parts[10]
            entries.append(GitEntry(path=path, xy=xy, staged=True, unstaged=True, untracked=False, submodule=sub))
            continue
    return branch, ahead, behind, entries


def repo_status(repo_dir: Path, *, timeout: float = DEFAULT_GIT_TIMEOUT) -> RepoStatus:
    """อ่านสถานะของ git repository หนึ่งตัว (อ่านอย่างเดียว)."""
    if not repo_dir.is_dir():
        return RepoStatus(available=False, error="Repository directory not found")
    if not (repo_dir / ".git").exists():
        return RepoStatus(available=False, error="Directory is not a separate git repository (.git not found)")
    try:
        proc = _run_git(repo_dir, ["status", "--porcelain=v2", "--branch", "-uall", "-z"], timeout=timeout)
    except FileNotFoundError:
        return RepoStatus(available=False, error="git command not found on system")
    except subprocess.TimeoutExpired:
        return RepoStatus(available=False, error="git command timed out")
    except OSError:
        return RepoStatus(available=False, error="Failed to execute git command")

    if proc.returncode != 0:
        return RepoStatus(available=False, error="Directory is not a git repository or status could not be read")
    if len(proc.stdout.encode("utf-8", "replace")) > MAX_STATUS_BYTES:
        return RepoStatus(available=False, error="git status output exceeded size limit")

    branch, ahead, behind, entries = parse_porcelain_v2_z(proc.stdout)
    return RepoStatus(
        available=True,
        branch=branch,
        ahead=ahead,
        behind=behind,
        entries=tuple(entries),
    )


def commit_selected(
    repo_dir: Path,
    paths: Sequence[str],
    untracked_paths: Sequence[str],
    message: str,
    *,
    timeout: float = DEFAULT_GIT_TIMEOUT,
) -> tuple[str | None, str | None]:
    """commit เฉพาะ ``paths`` ด้วย ``git commit --only -F - -- <paths>``.

    คืน ``(commit_sha, error_message)`` — ไม่รวมไฟล์ที่ staged ค้างไว้จากนอกรายการ ``paths``.
    ไฟล์ untracked ที่อยู่ใน ``untracked_paths`` จะทำ ``git add -N --`` ชั่วคราวก่อน commit และ reset คืนหาก commit ล้มเหลว.
    """
    added_intent: list[str] = []
    try:
        if untracked_paths:
            add_proc = _run_git(repo_dir, ["add", "-N", "--", *untracked_paths], timeout=timeout)
            if add_proc.returncode != 0:
                return None, "Failed to stage new files for commit"
            added_intent = list(untracked_paths)

        commit_proc = _run_git(
            repo_dir,
            ["commit", "--only", "--cleanup=verbatim", "-F", "-", "--", *paths],
            timeout=timeout,
            stdin_text=message,
        )
        if commit_proc.returncode != 0:
            if added_intent:
                _run_git(repo_dir, ["reset", "--", *added_intent], timeout=timeout)
            detail = (commit_proc.stderr or commit_proc.stdout or "").strip()
            if "nothing to commit" in detail.lower() or "no changes added" in detail.lower():
                return None, "No changes in selected files to commit"
            return None, "git commit failed (check user.name/user.email configuration or hooks)"

        sha_proc = _run_git(repo_dir, ["rev-parse", "--short=7", "HEAD"], timeout=timeout)
        sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 and sha_proc.stdout.strip() else None
        return sha, None
    except FileNotFoundError:
        return None, "git command not found on system"
    except subprocess.TimeoutExpired:
        if added_intent:
            try:
                _run_git(repo_dir, ["reset", "--", *added_intent], timeout=timeout)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return None, "git commit command timed out"
    except OSError:
        return None, "Failed to execute git command"

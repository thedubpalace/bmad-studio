"""การตั้งค่าทั้งหมดของ bmad-studio โหลดจาก ``.env`` ที่ root ของ repo ที่เดียว (REQ-052 a, AD-2).

``VEDA_ROOT`` และ ``BMAD_STUDIO_*`` อ่านที่นี่เท่านั้น; module อื่นรับ :class:`Settings`
ผ่าน :func:`get_settings` ไม่อ่าน ``os.environ`` เอง. credential ไม่อยู่ใน ``.env`` นี้
(อ่านผ่าน :mod:`bmad_studio.core.credentials`, AD-4).
"""
from __future__ import annotations

import ipaddress
from functools import lru_cache
from urllib.parse import urlsplit
from pathlib import Path

from bmad_studio.core.claude_md import DEFAULT_RESOLVER_PROJECT, check_memory_root, check_resolver_project
from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from bmad_studio.core.credentials import CredentialsUnavailable, read_credentials
from bmad_studio.core.errors import StartupError

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5024
DEFAULT_AGENT_MEMORY_URL = "http://127.0.0.1:5022"
_URL_SCHEMES = ("http://", "https://")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_prefix="BMAD_STUDIO_",
        extra="ignore",
        populate_by_name=True,
    )

    veda_root: Path | None = Field(default=None, validation_alias=AliasChoices("VEDA_ROOT", "veda_root"))
    session_secret: SecretStr | None = None
    credentials_env_file: Path | None = None
    admin_allowlist: str = ""
    trusted_proxies: str = ""
    login_rate_attempts: int = 5
    login_rate_window_seconds: int = 900
    cookie_secure: bool = False
    review_url: str = "https://bridgenbrain.duckdns.org/review"
    #: repo ของ bmad-studio ในคำสั่ง resolver ที่เขียนลง CLAUDE.md/agent (review 5-1 N4) — ที่เดียว ไม่เดาจาก __file__
    resolver_project: str = DEFAULT_RESOLVER_PROJECT

    #: agent-memory (AD-15) — ไม่ตั้ง root = feature defect ยังไม่พร้อม (ไม่ใช่ startup error; check_startup ไม่ตรวจ)
    #: repo agent-memory: ใช้สร้างคำสั่ง ``node "<root>/cli.js" …`` ใน CLAUDE.md block ``defect-tracking``
    agent_memory_root: str | None = None
    #: vault ที่อ่าน (ไม่ตั้ง = ``<root>/vault``) — ไม่อ่าน ``agent-memory.config.json``/``VAULT_DIR`` ของ agent-memory
    agent_memory_vault: Path | None = None
    #: UI ของ agent-memory ใช้ทำลิงก์เท่านั้น
    agent_memory_url: str = DEFAULT_AGENT_MEMORY_URL

    @field_validator("resolver_project")
    @classmethod
    def _resolver_project_safe(cls, value: str) -> str:
        return check_resolver_project(value)

    @field_validator("agent_memory_root", "agent_memory_vault", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and value == "" else value

    @field_validator("agent_memory_root")
    @classmethod
    def _memory_root_safe(cls, value: str | None) -> str | None:
        return None if value is None else check_memory_root(value)

    @field_validator("agent_memory_url")
    @classmethod
    def _memory_url_safe(cls, value: str) -> str:
        if (not isinstance(value, str) or not value.startswith(_URL_SCHEMES) or len(value) > 2048
                or any(not ch.isascii() or not ch.isprintable() or ch.isspace() for ch in value)
                or any(ch in value for ch in "\"<>`")):
            raise ValueError("agent_memory_url must be an http(s) URL without spaces, quotes or control characters")
        # review 9-1 N3: ใช้ทำลิงก์ memoryUrl (story 9-2) — ต้องมี host (``http://`` / ``http:///x`` ไม่ผ่าน)
        # และห้าม userinfo (``http://x@evil``) ที่ทำให้ลิงก์ดูเหมือนไปอีกที่
        try:
            parts = urlsplit(value)
            host, userinfo = parts.hostname, "@" in parts.netloc
        except ValueError:
            host, userinfo = None, False
        if not host or userinfo:
            raise ValueError("agent_memory_url must include a host and no user info")
        return value.rstrip("/")
    runtime_dir: Path = REPO_ROOT / ".runtime"
    web_dist: Path = REPO_ROOT / "web" / "dist"
    bmad_script_timeout_seconds: float = 20.0
    # kind ``text`` ของ write pipeline (เขียนทั้งไฟล์) — สำหรับ test/dev เท่านั้น (AD-5)
    enable_text_kind: bool = False

    def session_secret_value(self) -> str:
        value = self.session_secret
        if isinstance(value, SecretStr):
            return value.get_secret_value()
        return value or ""

    def admin_users(self) -> set[str]:
        return {item.strip() for item in self.admin_allowlist.split(",") if item.strip()}

    def trusted_proxy_hosts(self) -> set[str]:
        return {item.strip() for item in self.trusted_proxies.split(",") if item.strip()}

    def memory_vault_path(self) -> Path | None:
        """vault ของ agent-memory ที่ตั้งไว้ (AD-15): ค่าที่ระบุ หรือ ``<root>/vault``; ไม่ตั้ง root และ vault = None."""
        if self.agent_memory_vault is not None:
            return Path(self.agent_memory_vault)
        return None if self.agent_memory_root is None else Path(self.agent_memory_root) / "vault"


def is_loopback(host: str) -> bool:
    host = host.strip().strip("[]")
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_startup(settings: Settings) -> None:
    """ตรวจว่าพร้อม start; raise :class:`StartupError` พร้อมรายการสิ่งที่ขาด (ไม่มีค่า secret)."""
    problems: list[str] = []
    if len(settings.session_secret_value()) < 32:
        problems.append("BMAD_STUDIO_SESSION_SECRET is missing or shorter than 32 characters (set a new random value in .env)")
    root = settings.veda_root
    if root is None:
        problems.append("VEDA_ROOT is not set in .env")
    elif not (Path(root) / "_bmad").is_dir():
        problems.append("VEDA_ROOT does not point to a directory containing _bmad/")
    try:
        read_credentials(settings.credentials_env_file)
    except CredentialsUnavailable as exc:
        problems.append(str(exc))
    if problems:
        raise StartupError(problems)


def check_host(host: str) -> None:
    if not is_loopback(host):
        raise StartupError([f"host must be loopback (127.0.0.1) only, got {host!r}"])


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

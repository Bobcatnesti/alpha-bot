"""Typed configuration loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


def _int(name: str, default: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip().lower().lstrip("@") for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Config:
    token: str
    guild_id: int = 0
    command_prefix: str = "alpha!"
    unverified_role_id: int = 0
    verified_role_id: int = 0
    verify_channel_id: int = 0
    review_channel_id: int = 0
    task_channel_id: int = 0
    audit_channel_id: int = 0
    log_channel_id: int = 0
    forum_channel_id: int = 0
    discord_log_level: str = "WARNING"
    domain_whitelist: list[str] = field(default_factory=lambda: ["sti.edu.ph"])
    allowed_branches: list[str] = field(default_factory=list)
    max_upload_attempts: int = 3
    max_retake_attempts: int = 5
    max_code_attempts: int = 5
    code_resend_cooldown_seconds: int = 60
    code_ttl_manual_minutes: int = 2880
    code_ttl_auto_minutes: int = 30
    image_retention_days: int = 30
    post_retention_days: int = 30
    pending_expiry_days: int = 7
    code_default_executor: str = "manual"
    teams_url: str = "https://teams.microsoft.com/"
    ocr_engine: str = "auto"
    tesseract_cmd: str = ""
    ocrs_cmd: str = ""
    ocr_min_field_confidence: float = 70.0
    scrape_enabled: bool = False
    scrape_headless: bool = True
    local_api_enabled: bool = False
    local_api_token: str = ""
    local_api_port: int = 8765
    vlm_enabled: bool = False
    vlm_url: str = "http://127.0.0.1:11434/v1/chat/completions"
    vlm_model: str = "qwen2.5vl:3b"
    vlm_timeout_seconds: int = 180
    vlm_max_image_side: int = 1280
    data_dir: Path = Path("data")
    db_path: Path = Path("data/alpha_bot.db")
    log_level: str = "INFO"
    node_mode: str = "single"
    node_id: str = ""

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def guide_image_path(self) -> Path:
        return self.data_dir / "guide_sai.png"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def code_ttl_minutes(self, executor: str) -> int:
        return self.code_ttl_auto_minutes if executor == "scrape" else self.code_ttl_manual_minutes


def load_config() -> Config:
    load_dotenv()
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    return Config(
        token=os.getenv("DISCORD_TOKEN", ""),
        guild_id=_int("GUILD_ID"),
        command_prefix=os.getenv("COMMAND_PREFIX", "alpha!"),
        unverified_role_id=_int("UNVERIFIED_ROLE_ID"),
        verified_role_id=_int("VERIFIED_ROLE_ID"),
        verify_channel_id=_int("VERIFY_CHANNEL_ID"),
        review_channel_id=_int("REVIEW_CHANNEL_ID"),
        task_channel_id=_int("TASK_CHANNEL_ID"),
        audit_channel_id=_int("AUDIT_CHANNEL_ID"),
        log_channel_id=_int("LOG_CHANNEL_ID"),
        forum_channel_id=_int("FORUM_CHANNEL_ID"),
        discord_log_level=os.getenv("DISCORD_LOG_LEVEL", "WARNING").upper(),
        domain_whitelist=_list("DOMAIN_WHITELIST") or ["sti.edu.ph"],
        allowed_branches=_list("ALLOWED_BRANCHES"),
        max_upload_attempts=_int("MAX_UPLOAD_ATTEMPTS", 3),
        max_retake_attempts=_int("MAX_RETAKE_ATTEMPTS", 5),
        max_code_attempts=_int("MAX_CODE_ATTEMPTS", 5),
        code_resend_cooldown_seconds=_int("CODE_RESEND_COOLDOWN_SECONDS", 60),
        code_ttl_manual_minutes=_int("CODE_TTL_MANUAL_MINUTES", 2880),
        code_ttl_auto_minutes=_int("CODE_TTL_AUTO_MINUTES", 30),
        image_retention_days=_int("IMAGE_RETENTION_DAYS", 30),
        post_retention_days=_int("POST_RETENTION_DAYS", 30),
        pending_expiry_days=_int("PENDING_EXPIRY_DAYS", 7),
        code_default_executor=os.getenv("CODE_DEFAULT_EXECUTOR", "manual").strip().lower(),
        teams_url=os.getenv("TEAMS_URL", "https://teams.microsoft.com/"),
        ocr_engine=os.getenv("OCR_ENGINE", "auto").strip().lower(),
        tesseract_cmd=os.getenv("TESSERACT_CMD", ""),
        ocrs_cmd=os.getenv("OCRS_CMD", ""),
        ocr_min_field_confidence=float(os.getenv("OCR_MIN_FIELD_CONFIDENCE", "70") or 70),
        scrape_enabled=_bool("SCRAPE_ENABLED", False),
        scrape_headless=_bool("SCRAPE_HEADLESS", True),
        local_api_enabled=_bool("LOCAL_API_ENABLED", False),
        local_api_token=os.getenv("LOCAL_API_TOKEN", ""),
        local_api_port=_int("LOCAL_API_PORT", 8765),
        vlm_enabled=_bool("VLM_ENABLED", False),
        vlm_url=os.getenv("VLM_URL", "http://127.0.0.1:11434/v1/chat/completions"),
        vlm_model=os.getenv("VLM_MODEL", "qwen2.5vl:3b"),
        vlm_timeout_seconds=_int("VLM_TIMEOUT_SECONDS", 180),
        vlm_max_image_side=_int("VLM_MAX_IMAGE_SIDE", 1280),
        data_dir=data_dir,
        db_path=Path(os.getenv("DB_PATH", str(data_dir / "alpha_bot.db"))),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        node_mode=os.getenv("NODE_MODE", "single").strip().lower(),
        node_id=os.getenv("NODE_ID", ""),
    )

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _i(k: str, d: int) -> int:
    return int(os.getenv(k, d))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.getenv("DATA_DIR", "/tmp/pdf-editor-data"))
    max_upload_mb: int = _i("MAX_UPLOAD_MB", 200)
    max_pages: int = _i("MAX_PAGES", 5000)
    max_docs: int = _i("MAX_DOCUMENTS", 500)
    ttl_hours: int = _i("SESSION_TTL_HOURS", 24)
    workers: int = _i("WORKERS", max(2, (os.cpu_count() or 2)))
    op_timeout: int = _i("OPERATION_TIMEOUT", 120)
    long_timeout: int = _i("LONG_OPERATION_TIMEOUT", 1800)
    worker_memory_mb: int = _i("WORKER_MEMORY_MB", 4096)
    cors: list[str] = field(default_factory=lambda: [o for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o])
    ai_url: str = os.getenv("AI_BASE_URL", "").rstrip("/")
    ai_key: str = os.getenv("AI_API_KEY", "")
    ai_model: str = os.getenv("AI_MODEL", "")

    @property
    def ai_enabled(self) -> bool:
        return bool(self.ai_url and self.ai_model)


settings = Settings()

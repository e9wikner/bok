"""`llm_model_settings`: append-only (migration 061). The current choice is
the newest row; no row means the fallback in `config.py`."""

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from db.database import db


class LlmModelSettingsRepository:
    @staticmethod
    def current() -> Optional[Dict[str, Any]]:
        row = db.execute(
            "SELECT id, model, set_by, created_at FROM llm_model_settings "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "model": row["model"],
            "set_by": row["set_by"],
            "created_at": (
                datetime.fromisoformat(row["created_at"])
                if row["created_at"]
                else datetime.now()
            ),
        }

    @staticmethod
    def record(model: str, set_by: str, _commit: bool = True) -> str:
        setting_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO llm_model_settings (id, model, set_by, created_at) "
            "VALUES (?, ?, ?, ?)",
            (setting_id, model, set_by, datetime.now()),
        )
        if _commit:
            db.commit()
        return setting_id

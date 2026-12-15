"""`llm_catalog_refreshes` / `llm_catalog_models`: append-only (migration
062). The catalogue in force is the newest refresh's models; no refresh means
the built-in table in `services/llm`.

"Newest" is insert order (`rowid`), as for the model choice
(`llm_selection_repo.py`): `created_at` is local time without a zone."""

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from db.database import db


class LlmCatalogRepository:
    @staticmethod
    def newest_refresh() -> Optional[Dict[str, Any]]:
        row = db.execute(
            "SELECT id, source, refreshed_by, created_at "
            "FROM llm_catalog_refreshes ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "source": row["source"],
            "refreshed_by": row["refreshed_by"],
            "created_at": datetime.fromisoformat(row["created_at"]),
        }

    @staticmethod
    def models(refresh_id: str) -> List[Dict[str, Any]]:
        return [
            dict(row)
            for row in db.execute(
                "SELECT model, protocol, input_ore_per_million_tokens, "
                "output_ore_per_million_tokens, cache_read_ore_per_million_tokens "
                "FROM llm_catalog_models WHERE refresh_id = ? ORDER BY position",
                (refresh_id,),
            ).fetchall()
        ]

    @staticmethod
    def record(
        source: str,
        refreshed_by: str,
        models: List[Dict[str, Any]],
        _commit: bool = True,
    ) -> str:
        refresh_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO llm_catalog_refreshes (id, source, refreshed_by, "
            "created_at) VALUES (?, ?, ?, ?)",
            (refresh_id, source, refreshed_by, datetime.now()),
        )
        for position, m in enumerate(models):
            db.execute(
                "INSERT INTO llm_catalog_models (refresh_id, model, protocol, "
                "input_ore_per_million_tokens, output_ore_per_million_tokens, "
                "cache_read_ore_per_million_tokens, position) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    refresh_id,
                    m["model"],
                    m["protocol"],
                    m["input_ore_per_million_tokens"],
                    m["output_ore_per_million_tokens"],
                    m["cache_read_ore_per_million_tokens"],
                    position,
                ),
            )
        if _commit:
            db.commit()
        return refresh_id

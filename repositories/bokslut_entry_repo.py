"""Repository for `bokslut_entries` (migration 058). Append-only: nothing
here updates or deletes a row."""

import uuid
from datetime import datetime
from typing import List, Optional

from db.database import db
from domain.models import BokslutEntry


class BokslutEntryRepository:
    @staticmethod
    def create(
        *,
        fiscal_year_id: str,
        kind: str,
        created_by: str,
        voucher_id: Optional[str] = None,
        decision_id: Optional[str] = None,
        set_aside_option_id: Optional[str] = None,
        amount_ore: Optional[int] = None,
        _commit: bool = True,
    ) -> BokslutEntry:
        entry = BokslutEntry(
            id=str(uuid.uuid4()),
            fiscal_year_id=fiscal_year_id,
            kind=kind,
            created_by=created_by,
            created_at=datetime.now(),
            voucher_id=voucher_id,
            decision_id=decision_id,
            set_aside_option_id=set_aside_option_id,
            amount_ore=amount_ore,
        )
        db.execute(
            """
            INSERT INTO bokslut_entries (
                id, fiscal_year_id, kind, voucher_id, decision_id,
                set_aside_option_id, amount_ore, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry.id,
                entry.fiscal_year_id,
                entry.kind,
                entry.voucher_id,
                entry.decision_id,
                entry.set_aside_option_id,
                entry.amount_ore,
                entry.created_by,
                entry.created_at,
            ),
        )
        if _commit:
            db.commit()
        return entry

    @staticmethod
    def list_for_year(fiscal_year_id: str) -> List[BokslutEntry]:
        """The year's cards, oldest first."""
        rows = db.execute(
            "SELECT * FROM bokslut_entries WHERE fiscal_year_id = ? "
            "ORDER BY created_at, rowid",
            (fiscal_year_id,),
        ).fetchall()
        return [BokslutEntryRepository._row(r) for r in rows]

    @staticmethod
    def get_by_voucher(voucher_id: str) -> Optional[BokslutEntry]:
        row = db.execute(
            "SELECT * FROM bokslut_entries WHERE voucher_id = ? LIMIT 1",
            (voucher_id,),
        ).fetchone()
        return BokslutEntryRepository._row(row) if row else None

    @staticmethod
    def get_by_decision(decision_id: str) -> Optional[BokslutEntry]:
        row = db.execute(
            "SELECT * FROM bokslut_entries WHERE decision_id = ? LIMIT 1",
            (decision_id,),
        ).fetchone()
        return BokslutEntryRepository._row(row) if row else None

    @staticmethod
    def _row(row) -> BokslutEntry:
        created_at = row["created_at"]
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at)
        return BokslutEntry(
            id=row["id"],
            fiscal_year_id=row["fiscal_year_id"],
            kind=row["kind"],
            created_by=row["created_by"],
            created_at=created_at,
            voucher_id=row["voucher_id"],
            decision_id=row["decision_id"],
            set_aside_option_id=row["set_aside_option_id"],
            amount_ore=row["amount_ore"],
        )

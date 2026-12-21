"""Repository for `invoice_sendings` and their revocations (migration 064:
a human marks an issued invoice as sent).

All SQL for the two tables lives here. Both are append-only: insert and
read, nothing else (the triggers refuse the rest).
"""

import uuid
from datetime import date, datetime
from typing import Dict, Iterable, Optional

from db.database import db
from domain.invoice_models import InvoiceSending
from repositories.dates import as_datetime, req_date, req_datetime


def _row_to_sending(row) -> InvoiceSending:
    return InvoiceSending(
        id=row["id"],
        invoice_id=row["invoice_id"],
        sent_on=req_date(row["sent_on"]),
        marked_by=row["marked_by"],
        marked_at=req_datetime(row["marked_at"]),
        revoked_at=as_datetime(row["revoked_at"]),
        revoked_by=row["revoked_by"],
    )


class InvoiceSendingRepository:
    """`invoice_sendings` and `invoice_sending_revocations`."""

    _SELECT = """
        SELECT s.*, r.revoked_at AS revoked_at, r.revoked_by AS revoked_by
        FROM invoice_sendings s
        LEFT JOIN invoice_sending_revocations r ON r.sending_id = s.id
    """

    @staticmethod
    def create(
        *, invoice_id: str, sent_on: date, marked_by: str, _commit: bool = True
    ) -> InvoiceSending:
        sending_id = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO invoice_sendings (id, invoice_id, sent_on, marked_by, marked_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sending_id, invoice_id, sent_on.isoformat(), marked_by, datetime.now()),
        )
        if _commit:
            db.commit()
        sending = InvoiceSendingRepository.get(sending_id)
        assert sending is not None
        return sending

    @staticmethod
    def get(sending_id: str) -> Optional[InvoiceSending]:
        row = db.execute(
            InvoiceSendingRepository._SELECT + " WHERE s.id = ?", (sending_id,)
        ).fetchone()
        return _row_to_sending(row) if row else None

    @staticmethod
    def current_for(invoice_id: str) -> Optional[InvoiceSending]:
        """The invoice's unrevoked marking, or `None`."""
        row = db.execute(
            InvoiceSendingRepository._SELECT
            + " WHERE s.invoice_id = ? AND r.sending_id IS NULL",
            (invoice_id,),
        ).fetchone()
        return _row_to_sending(row) if row else None

    @staticmethod
    def current_sent_on(invoice_ids: Iterable[str]) -> Dict[str, date]:
        """`sent_on` of the current marking per invoice, for a list: one
        query, by the index on `invoice_id`."""
        ids = list(invoice_ids)
        if not ids:
            return {}
        out: Dict[str, date] = {}
        # SQLite's default limit on host parameters is far above a year's
        # invoices, but chunk anyway.
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"""
                SELECT s.invoice_id, s.sent_on
                FROM invoice_sendings s
                LEFT JOIN invoice_sending_revocations r ON r.sending_id = s.id
                WHERE s.invoice_id IN ({marks}) AND r.sending_id IS NULL
                """,
                tuple(chunk),
            ).fetchall()
            for row in rows:
                out[row["invoice_id"]] = req_date(row["sent_on"])
        return out

    @staticmethod
    def revoke(sending_id: str, *, revoked_by: str, _commit: bool = True) -> None:
        db.execute(
            """
            INSERT INTO invoice_sending_revocations (sending_id, revoked_by, revoked_at)
            VALUES (?, ?, ?)
            """,
            (sending_id, revoked_by, datetime.now()),
        )
        if _commit:
            db.commit()

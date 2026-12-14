"""`abstention_cards` (migration 060): abstentions in the intake pass laid out
as decision cards, and the underlag waiting on them. A card moves only out of
`pending`; its options and sources are append-only."""

import uuid
from datetime import datetime
from typing import List, Mapping, Optional

from db.database import db
from domain.models import AbstentionCard
from repositories.dates import as_datetime, req_datetime

#: SQL fragment for `intake_sources`: the source is not waiting on a pending
#: abstention card. Used by the intake pass's queue.
NOT_WAITING_FOR_ABSTENTION_SQL = (
    "NOT EXISTS (SELECT 1 FROM abstention_card_sources acs"
    " JOIN abstention_cards ac ON ac.id = acs.card_id"
    " WHERE ac.status = 'pending' AND acs.intake_source_id = intake_sources.id)"
)


class AbstentionCardRepository:
    @staticmethod
    def create(
        *,
        decision_id: str,
        exit_option_id: str,
        thread_id: str,
        guidance: Mapping[str, str],
        created_by: str,
        _commit: bool = True,
    ) -> str:
        card_id = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO abstention_cards
            (id, decision_id, exit_option_id, thread_id, status, created_by,
             created_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                card_id,
                decision_id,
                exit_option_id,
                thread_id,
                created_by,
                datetime.now(),
            ),
        )
        for option_id, text in guidance.items():
            db.execute(
                "INSERT INTO abstention_card_options (card_id, option_id, guidance) "
                "VALUES (?, ?, ?)",
                (card_id, option_id, text),
            )
        if _commit:
            db.commit()
        return card_id

    @staticmethod
    def add_source(
        card_id: str,
        source_id: str,
        *,
        summary: str,
        error_detail: str,
        created_by: str,
        _commit: bool = True,
    ) -> None:
        db.execute(
            """
            INSERT OR IGNORE INTO abstention_card_sources
            (card_id, intake_source_id, summary, error_detail, created_by,
             created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (card_id, source_id, summary, error_detail, created_by, datetime.now()),
        )
        if _commit:
            db.commit()

    @staticmethod
    def get(card_id: str) -> Optional[AbstentionCard]:
        row = db.execute(
            "SELECT * FROM abstention_cards WHERE id = ?", (card_id,)
        ).fetchone()
        return AbstentionCardRepository._to_card(row) if row else None

    @staticmethod
    def get_by_decision(decision_id: str) -> Optional[AbstentionCard]:
        row = db.execute(
            "SELECT * FROM abstention_cards WHERE decision_id = ?", (decision_id,)
        ).fetchone()
        return AbstentionCardRepository._to_card(row) if row else None

    @staticmethod
    def list_pending() -> List[AbstentionCard]:
        rows = db.execute(
            "SELECT * FROM abstention_cards WHERE status = 'pending' "
            "ORDER BY created_at, id"
        ).fetchall()
        return [AbstentionCardRepository._to_card(row) for row in rows]

    @staticmethod
    def pending_for_source(source_id: str) -> Optional[AbstentionCard]:
        row = db.execute(
            """
            SELECT ac.* FROM abstention_cards ac
            JOIN abstention_card_sources acs ON acs.card_id = ac.id
            WHERE ac.status = 'pending' AND acs.intake_source_id = ?
            LIMIT 1
            """,
            (source_id,),
        ).fetchone()
        return AbstentionCardRepository._to_card(row) if row else None

    @staticmethod
    def latest_answered_for_source(source_id: str) -> Optional[AbstentionCard]:
        """The newest answered card *source_id* waited on, if any."""
        row = db.execute(
            """
            SELECT ac.* FROM abstention_cards ac
            JOIN abstention_card_sources acs ON acs.card_id = ac.id
            WHERE ac.status = 'answered' AND acs.intake_source_id = ?
            ORDER BY ac.resolved_at DESC, ac.rowid DESC
            LIMIT 1
            """,
            (source_id,),
        ).fetchone()
        return AbstentionCardRepository._to_card(row) if row else None

    @staticmethod
    def source_reason(card_id: str, source_id: str) -> Optional[Mapping[str, str]]:
        """The agent's own summary and detail for *source_id* on the card."""
        row = db.execute(
            "SELECT summary, error_detail FROM abstention_card_sources "
            "WHERE card_id = ? AND intake_source_id = ?",
            (card_id, source_id),
        ).fetchone()
        if row is None:
            return None
        return {"summary": row["summary"], "error_detail": row["error_detail"]}

    @staticmethod
    def resolve(card_id: str, status: str, *, actor: str, _commit: bool = True) -> None:
        """Only a pending card moves: a second press is a no-op here."""
        db.execute(
            """
            UPDATE abstention_cards
            SET status = ?, resolved_at = ?, resolved_by = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, datetime.now(), actor, card_id),
        )
        if _commit:
            db.commit()

    @staticmethod
    def _to_card(row) -> AbstentionCard:
        options = db.execute(
            "SELECT option_id, guidance FROM abstention_card_options WHERE card_id = ?",
            (row["id"],),
        ).fetchall()
        sources = db.execute(
            "SELECT intake_source_id FROM abstention_card_sources "
            "WHERE card_id = ? ORDER BY created_at, intake_source_id",
            (row["id"],),
        ).fetchall()
        return AbstentionCard(
            id=row["id"],
            decision_id=row["decision_id"],
            exit_option_id=row["exit_option_id"],
            thread_id=row["thread_id"],
            status=row["status"],
            created_by=row["created_by"],
            created_at=req_datetime(row["created_at"]),
            resolved_at=as_datetime(row["resolved_at"]),
            resolved_by=row["resolved_by"],
            guidance={o["option_id"]: o["guidance"] for o in options},
            source_ids=[s["intake_source_id"] for s in sources],
        )

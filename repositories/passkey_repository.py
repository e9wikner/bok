"""Repository for `passkeys`, their revocations and uses (migration 059).

Append-only: insert and read, nothing else (the triggers refuse the rest).
A passkey's current signature counter is the highest of its registration
and its uses. Times are ISO strings in UTC.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from db.database import db


@dataclass(frozen=True)
class Passkey:
    id: str
    credential_id: str
    public_key: bytes
    username: str
    name: str
    sign_count: int
    transports: List[str]
    created_by: str
    created_at: str
    last_used_at: Optional[str]
    revoked_at: Optional[str]


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _row(row) -> Passkey:
    return Passkey(
        id=row["id"],
        credential_id=row["credential_id"],
        public_key=bytes(row["public_key"]),
        username=row["username"],
        name=row["name"],
        sign_count=max(row["sign_count"], row["used_sign_count"] or 0),
        transports=json.loads(row["transports"] or "[]"),
        created_by=row["created_by"],
        created_at=row["created_at"],
        last_used_at=row["last_used_at"],
        revoked_at=row["revoked_at"],
    )


class PasskeyRepository:
    _SELECT = """
        SELECT p.id, p.credential_id, p.public_key, p.username, p.name,
               p.sign_count, p.transports, p.created_by, p.created_at,
               (SELECT MAX(u.sign_count) FROM passkey_uses u
                WHERE u.passkey_id = p.id) AS used_sign_count,
               (SELECT MAX(u.used_at) FROM passkey_uses u
                WHERE u.passkey_id = p.id) AS last_used_at,
               r.created_at AS revoked_at
        FROM passkeys p
        LEFT JOIN passkey_revocations r ON r.passkey_id = p.id
    """

    @staticmethod
    def create(
        *,
        credential_id: str,
        public_key: bytes,
        username: str,
        name: str,
        sign_count: int,
        transports: List[str],
        created_by: str,
        _commit: bool = True,
    ) -> Passkey:
        passkey_id = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO passkeys
            (id, credential_id, public_key, username, name, sign_count,
             transports, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                passkey_id,
                credential_id,
                public_key,
                username,
                name,
                sign_count,
                json.dumps(transports),
                created_by,
                _iso(datetime.now(timezone.utc)),
            ),
        )
        if _commit:
            db.commit()
        passkey = PasskeyRepository.get(passkey_id)
        assert passkey is not None
        return passkey

    @staticmethod
    def get(passkey_id: str) -> Optional[Passkey]:
        row = db.execute(
            PasskeyRepository._SELECT + " WHERE p.id = ?", (passkey_id,)
        ).fetchone()
        return _row(row) if row else None

    @staticmethod
    def find_by_credential_id(credential_id: str) -> Optional[Passkey]:
        row = db.execute(
            PasskeyRepository._SELECT + " WHERE p.credential_id = ?",
            (credential_id,),
        ).fetchone()
        return _row(row) if row else None

    @staticmethod
    def list_active() -> List[Passkey]:
        rows = db.execute(
            PasskeyRepository._SELECT
            + " WHERE r.passkey_id IS NULL ORDER BY p.created_at"
        ).fetchall()
        return [_row(r) for r in rows]

    @staticmethod
    def record_use(passkey_id: str, sign_count: int, _commit: bool = True) -> None:
        db.execute(
            "INSERT INTO passkey_uses (passkey_id, sign_count, used_at)"
            " VALUES (?, ?, ?)",
            (passkey_id, sign_count, _iso(datetime.now(timezone.utc))),
        )
        if _commit:
            db.commit()

    @staticmethod
    def revoke(passkey_id: str, *, revoked_by: str, _commit: bool = True) -> None:
        db.execute(
            "INSERT INTO passkey_revocations (passkey_id, revoked_by, created_at)"
            " VALUES (?, ?, ?)",
            (passkey_id, revoked_by, _iso(datetime.now(timezone.utc))),
        )
        if _commit:
            db.commit()

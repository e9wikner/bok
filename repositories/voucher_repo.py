"""Voucher repository - data access for vouchers."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from db.database import db
from domain.models import UnderlagWaiver, Voucher, VoucherRef, VoucherRow
from domain.statement_coverage import (
    INPUT_VAT_RANGE,
    STATEMENT_ACCOUNT_RANGE,
    STATEMENT_ACCOUNT_SINGLES,
)
from domain.types import VoucherSeries, VoucherStatus

#: Öres- och kronutjämning. What is credited here is left out of a
#: voucher's amount when it is matched against an underlag (`_candidate_rows`).
ROUNDING_ACCOUNT = "3740"

# Derived voucher fields. Never stored: migration 014
# aborts every UPDATE on a posted voucher, so a flag column could not be kept
# in sync without softening the trigger. Both fragments reference the table by
# name, so they only work in queries where `vouchers` is unaliased.
#
# "Saknar underlag": no row in `attachments`
# (manual upload), no row in `voucher_intake_sources` (the agent's posting and
# a posted thread draft link their source there), and not imported from SIE4
# -- those vouchers' documents live in the old system and can never be linked
# here (§12.5). `created_by` is NOT NULL (027), so `!=` never yields NULL.
#
# Two more: not a correction -- a B-series
# correction's underlag is the original and `accounting_corrections`, and
# there is no receipt to ask for (D3) -- and no row in
# `voucher_source_references` -- a difference booked as its own voucher has
# its underlag through the voucher carrying the receipt's link (D2).
# And one more (domain/statement_coverage.py): not covered by account
# statements -- every row on a statement account (1630, 1900-1989) has a
# linked bank transaction imported for that same account, and the voucher is
# not a purchase (no input VAT). A transfer 1930 -> 1630 needs both.
# And not makulerad (`CANCELLED_SQL`): a voucher a posted correction has
# netted to zero on every account books nothing, and its correction is its
# documentation -- A-53 reversed by B-1 can never get a statement row.
# Parenthesised as a whole: callers negate it (`NOT {MISSING_ATTACHMENT_SQL}`).
#
# Only *current* links count (migration 035, underlag-ersatt): a link with a
# row in `voucher_intake_unlinks` has been undone and no longer gives the
# voucher its underlag. A reference (D2) keeps counting after the link it
# went through is undone -- A-121 still has the receipt and the decision as
# its basis; the unlink names it so that a human can decide on a correction.
CURRENT_LINK_SQL = (
    "NOT EXISTS (SELECT 1 FROM voucher_intake_unlinks u WHERE u.link_id = {alias}.id)"
)


def _statement_account_sql(column: str) -> str:
    low, high = STATEMENT_ACCOUNT_RANGE
    singles = ", ".join(f"'{code}'" for code in STATEMENT_ACCOUNT_SINGLES)
    return f"({column} IN ({singles}) OR {column} BETWEEN '{low}' AND '{high}')"


_HAS_INPUT_VAT_SQL = (
    "EXISTS (SELECT 1 FROM voucher_rows vat_r WHERE vat_r.voucher_id = vouchers.id"
    f" AND vat_r.account_code BETWEEN '{INPUT_VAT_RANGE[0]}'"
    f" AND '{INPUT_VAT_RANGE[1]}')"
)
# A voucher and the posted corrections that point at it: what the ledger holds for the business event once a
# correction has been posted. `{v}` is an alias of `vouchers`.
_FAMILY_SQL = (
    "({v}.id = vouchers.id"
    " OR ({v}.correction_of = vouchers.id AND {v}.status = 'posted'))"
)
# The voucher's net on account `{account}` after its posted corrections.
#
# `CROSS JOIN` is SQLite's way to fix the join order, and these fragments
# use it on purpose: start from the family (by `id` and
# `idx_vouchers_correction_of`, migration 063), then read its rows by
# voucher. Left to itself the planner started from the rows *by account*,
# and every voucher with a 1930 row then walked every 1930 row in the
# ledger -- a list of a year took over a second.
_FAMILY_NET_SQL = (
    "(SELECT SUM(fn_r.debit - fn_r.credit) FROM vouchers fn_v"
    " CROSS JOIN voucher_rows fn_r ON fn_r.voucher_id = fn_v.id"
    f" WHERE {_FAMILY_SQL.format(v='fn_v')}"
    " AND fn_r.account_code = {account})"
)
# Makulerad: a posted correction exists and the voucher together with its
# posted corrections nets to zero on every account -- the event is cancelled
# and there is no underlag left to ask for (B-1 documents why).
CANCELLED_SQL = (
    "(EXISTS (SELECT 1 FROM vouchers cx_v WHERE cx_v.correction_of = vouchers.id"
    " AND cx_v.status = 'posted')"
    " AND NOT EXISTS (SELECT 1 FROM voucher_rows cx_r"
    " JOIN vouchers cx_f ON cx_f.id = cx_r.voucher_id"
    f" WHERE {_FAMILY_SQL.format(v='cx_f')}"
    " GROUP BY cx_r.account_code HAVING SUM(cx_r.debit - cx_r.credit) != 0))"
)

# The statement-account rows of the voucher that the linked transactions do
# not cover. A transaction counts for the account it was imported for
# (`bank_connections.account_number`), and the account is covered when those
# transactions add up to the voucher's net on it -- one transaction, or one
# per row (`domain.statement_coverage.covers`). Both sides are read after the
# voucher's posted corrections: an account a correction took off the voucher
# (net zero) needs no statement, and a transaction linked to the correction
# counts for the voucher it corrects.
# The family comes first in each join, as in `_FAMILY_NET_SQL`.
_UNCOVERED_STATEMENT_ROWS_SQL = (
    "FROM vouchers st_v CROSS JOIN voucher_rows st_r ON st_r.voucher_id = st_v.id"
    f" WHERE {_FAMILY_SQL.format(v='st_v')}"
    " AND (st_r.debit > 0 OR st_r.credit > 0)"
    f" AND {_statement_account_sql('st_r.account_code')}"
    f" AND {_FAMILY_NET_SQL.format(account='st_r.account_code')} != 0"
    " AND (SELECT SUM(st_bt.amount) FROM vouchers st_lv"
    " CROSS JOIN current_voucher_bank_transactions st_vbt"
    " ON st_vbt.voucher_id = st_lv.id"
    " JOIN bank_transactions st_bt ON st_bt.id = st_vbt.bank_transaction_id"
    " JOIN bank_connections st_bc ON st_bc.id = st_bt.bank_connection_id"
    f" WHERE {_FAMILY_SQL.format(v='st_lv')}"
    " AND st_bc.account_number = st_r.account_code)"
    f" IS NOT {_FAMILY_NET_SQL.format(account='st_r.account_code')}"
)
STATEMENT_COVERED_SQL = (
    "(EXISTS (SELECT 1 FROM current_voucher_bank_transactions cov_vbt"
    " JOIN vouchers cov_v ON cov_v.id = cov_vbt.voucher_id"
    f" WHERE {_FAMILY_SQL.format(v='cov_v')})"
    f" AND NOT EXISTS (SELECT 1 {_UNCOVERED_STATEMENT_ROWS_SQL})"
    f" AND NOT {_HAS_INPUT_VAT_SQL})"
)
# Comma-separated statement accounts still without a transaction; NULL for a
# purchase (its underlag is a receipt, never a statement) or when none.
MISSING_STATEMENT_ACCOUNTS_SQL = (
    f"CASE WHEN {_HAS_INPUT_VAT_SQL} THEN NULL ELSE"
    f" (SELECT group_concat(DISTINCT st_r.account_code)"
    f" {_UNCOVERED_STATEMENT_ROWS_SQL}) END"
)

# A voucher without a document of its own: the predicate below without the
# statement coverage. A statement row documents the payment, not the business
# event, so an invoice, a receipt or a deposit slip that arrives after the
# statement still belongs to the voucher -- the interpretation sets it against
# the voucher, and an exact match links it without a decision.
MISSING_DOCUMENT_SQL = (
    "(NOT EXISTS (SELECT 1 FROM attachments a WHERE a.voucher_id = vouchers.id)"
    " AND NOT EXISTS (SELECT 1 FROM voucher_intake_sources vis"
    " WHERE vis.voucher_id = vouchers.id"
    f" AND {CURRENT_LINK_SQL.format(alias='vis')})"
    " AND vouchers.created_by != 'sie4_import'"
    " AND vouchers.correction_of IS NULL"
    f" AND NOT {CANCELLED_SQL}"
    " AND NOT EXISTS (SELECT 1 FROM voucher_source_references vsr"
    " WHERE vsr.voucher_id = vouchers.id))"
)
# A voucher that only settles a booked receivable or payable: every row on a
# bank or cash account (19xx), kundfordringar (151x), leverantörsskulder
# (244x) or öresutjämning, at least one on 151x/244x. Its business event is
# the invoice voucher. A deposit slip or a payment advice may still be its
# underlag, but a document that states VAT records a purchase or a sale and
# never is: next month's subscription invoice, dated days after the payment
# of the last one, has the same amount. `match_candidates` leaves such a
# voucher out for a document with VAT.
SETTLEMENT_SQL = (
    "(EXISTS (SELECT 1 FROM voucher_rows st_s"
    " WHERE st_s.voucher_id = vouchers.id"
    " AND (st_s.account_code BETWEEN '1510' AND '1519'"
    " OR st_s.account_code BETWEEN '2440' AND '2449'))"
    " AND NOT EXISTS (SELECT 1 FROM voucher_rows st_o"
    " WHERE st_o.voucher_id = vouchers.id"
    " AND NOT (st_o.account_code BETWEEN '1900' AND '1999'"
    " OR st_o.account_code BETWEEN '1510' AND '1519'"
    " OR st_o.account_code BETWEEN '2440' AND '2449'"
    f" OR st_o.account_code = '{ROUNDING_ACCOUNT}')))"
)
# A human's current approval to stand without underlag (migration 051). It
# takes the voucher out of the list, never out of the matching: an underlag
# that arrives later is still set against it through `MISSING_DOCUMENT_SQL`.
CURRENT_UNDERLAG_WAIVER_SQL = (
    "NOT EXISTS (SELECT 1 FROM voucher_underlag_waiver_revocations uwr"
    " WHERE uwr.waiver_id = {alias}.id)"
)
UNDERLAG_WAIVED_SQL = (
    "EXISTS (SELECT 1 FROM voucher_underlag_waivers uwx"
    " WHERE uwx.voucher_id = vouchers.id"
    f" AND {CURRENT_UNDERLAG_WAIVER_SQL.format(alias='uwx')})"
)
MISSING_ATTACHMENT_SQL = (
    f"({MISSING_DOCUMENT_SQL} AND NOT {STATEMENT_COVERED_SQL}"
    f" AND NOT {UNDERLAG_WAIVED_SQL})"
)
# Age of the business event, not of the posting: counted from vouchers.date,
# in whole days, local time.
AGE_DAYS_SQL = (
    "CAST(julianday(date('now', 'localtime')) - julianday(vouchers.date) AS INTEGER)"
)


# Every voucher read selects through this: the voucher's own columns, the two
# derived fields above, and the two correction references joined in -- `corrected_by` is the latest *posted*
# voucher whose correction_of points here; `corrects` is the voucher this one
# points at. `referenced_by` is joined the
# same way: the latest *posted* voucher whose `voucher_source_references` row
# refers to its underlag through this one -- A-121 on A-118. `vouchers` stays
# unaliased for the fragments above; a caller's WHERE must qualify its
# columns with `vouchers.`.
VOUCHER_SELECT_SQL = f"""
    SELECT vouchers.*,
           {MISSING_ATTACHMENT_SQL} AS missing_attachment,
           {AGE_DAYS_SQL} AS age_days,
           {MISSING_STATEMENT_ACCOUNTS_SQL} AS missing_statement_accounts,
           cb.id AS corrected_by_id,
           cb.series AS corrected_by_series,
           cb.number AS corrected_by_number,
           co.id AS corrects_id,
           co.series AS corrects_series,
           co.number AS corrects_number,
           rb.id AS referenced_by_id,
           rb.series AS referenced_by_series,
           rb.number AS referenced_by_number,
           (SELECT COUNT(*) FROM vouchers cc
             WHERE cc.correction_of = vouchers.id AND cc.status = 'posted')
               AS correction_count,
           uw.id AS underlag_waiver_id,
           uw.reason AS underlag_waiver_reason,
           uw.note AS underlag_waiver_note,
           uw.waived_by AS underlag_waiver_by,
           uw.created_at AS underlag_waiver_at,
           CASE WHEN uw.id IS NULL THEN 0
                ELSE ({MISSING_DOCUMENT_SQL} AND NOT {STATEMENT_COVERED_SQL})
           END AS underlag_waiver_in_effect
    FROM vouchers
    LEFT JOIN (
        SELECT id, series, number, correction_of,
               ROW_NUMBER() OVER (
                   PARTITION BY correction_of ORDER BY posted_at DESC, number DESC
               ) AS rank_in_original
        FROM vouchers
        WHERE status = 'posted' AND correction_of IS NOT NULL
    ) cb ON cb.correction_of = vouchers.id AND cb.rank_in_original = 1
    LEFT JOIN vouchers co ON co.id = vouchers.correction_of
    LEFT JOIN (
        SELECT rv.id, rv.series, rv.number, vsr.via_voucher_id,
               ROW_NUMBER() OVER (
                   PARTITION BY vsr.via_voucher_id
                   ORDER BY rv.posted_at DESC, rv.number DESC
               ) AS rank_in_via
        FROM voucher_source_references vsr
        JOIN vouchers rv ON rv.id = vsr.voucher_id
        WHERE rv.status = 'posted'
    ) rb ON rb.via_voucher_id = vouchers.id AND rb.rank_in_via = 1
    LEFT JOIN voucher_underlag_waivers uw
        ON uw.voucher_id = vouchers.id
       AND {CURRENT_UNDERLAG_WAIVER_SQL.format(alias='uw')}
"""


_IN_CHUNK = 500


@dataclass(frozen=True)
class CandidateBankTransaction:
    """The bank transaction linked to a candidate voucher through
    `voucher_bank_transactions`. Amount in
    öre, negative for money out."""

    id: str
    date: date
    amount_ore: int
    counterpart_name: Optional[str]
    description: Optional[str]


@dataclass(frozen=True)
class MatchCandidateRow:
    """One row of `match_candidates`: the facts of a posted voucher without
    underlag, as stored -- not compared with anything yet. The comparison
    with the document (`diff_ore`, `date_diff_days`, `vat.equal`) is the
    service's (`domain.interpretation.Candidate`, §7.4).

    `voucher_ore` is the sum of the debit rows (gross, §7.1); `vat_ore` the
    net debit on `vat_in` accounts, `None` when the voucher has no such row.
    """

    voucher_id: str
    voucher_number: str
    voucher_date: date
    voucher_description: str
    voucher_ore: int
    vat_ore: Optional[int]
    bank_transaction: Optional[CandidateBankTransaction]


def _ref(row, prefix: str) -> Optional[VoucherRef]:
    if row[f"{prefix}_id"] is None:
        return None
    return VoucherRef(
        id=row[f"{prefix}_id"],
        series=row[f"{prefix}_series"],
        number=row[f"{prefix}_number"],
    )


def _waiver(row, voucher_id: str) -> Optional[UnderlagWaiver]:
    """The current waiver joined into a `VOUCHER_SELECT_SQL` row, while it is
    what keeps the voucher out of the list: once an underlag is linked (a
    `later` that arrived) the voucher has its document and the waiver is
    moot."""
    if row["underlag_waiver_id"] is None or not row["underlag_waiver_in_effect"]:
        return None
    created_at = row["underlag_waiver_at"]
    return UnderlagWaiver(
        id=row["underlag_waiver_id"],
        voucher_id=voucher_id,
        reason=row["underlag_waiver_reason"],
        note=row["underlag_waiver_note"],
        waived_by=row["underlag_waiver_by"],
        created_at=(
            created_at
            if isinstance(created_at, datetime)
            else datetime.fromisoformat(created_at)
        ),
    )


def _voucher_from_row(row, rows: List[VoucherRow]) -> Voucher:
    """A `Voucher` out of one `VOUCHER_SELECT_SQL` row and its rows."""
    posted_at = row["posted_at"]
    return Voucher(
        id=row["id"],
        series=VoucherSeries(row["series"]),
        number=row["number"],
        date=datetime.fromisoformat(row["date"]).date(),
        period_id=row["period_id"],
        description=row["description"],
        status=VoucherStatus(row["status"]),
        fiscal_year_id=row["fiscal_year_id"],
        rows=rows,
        correction_of=row["correction_of"],
        created_at=datetime.fromisoformat(row["created_at"]),
        created_by=row["created_by"],
        posted_at=datetime.fromisoformat(posted_at) if posted_at else None,
        comment=row["comment"],
        missing_attachment=bool(row["missing_attachment"]),
        age_days=row["age_days"],
        # Only meaningful while the voucher lacks underlag: a receipt covers
        # it whatever the statements say.
        missing_statement_accounts=(
            sorted(row["missing_statement_accounts"].split(","))
            if row["missing_attachment"] and row["missing_statement_accounts"]
            else []
        ),
        corrected_by=_ref(row, "corrected_by"),
        corrects=_ref(row, "corrects"),
        referenced_by=_ref(row, "referenced_by"),
        correction_count=row["correction_count"],
        underlag_waiver=_waiver(row, row["id"]),
    )


class VoucherRepository:
    """Manage vouchers (Verifikationer) - append-only storage."""

    @staticmethod
    def create(
        series: str,
        date: date,
        period_id: str,
        description: str,
        fiscal_year_id: str,
        created_by: str = "system",
        _commit: bool = True,
        comment: Optional[str] = None,
    ) -> Voucher:
        """Create new draft voucher.

        A draft has no number: it gets one when it is posted (`post`), so a
        draft that is deleted or never posted leaves no gap in the series.
        """
        voucher_id = str(uuid.uuid4())
        sql = """
        INSERT INTO vouchers (id, series, date, period_id, fiscal_year_id, description, status, created_by, created_at, comment)
        VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
        """
        now = datetime.now()
        db.execute(
            sql,
            (
                voucher_id,
                series,
                date,
                period_id,
                fiscal_year_id,
                description,
                created_by,
                now,
                comment,
            ),
        )
        if _commit:
            db.commit()

        return Voucher(
            id=voucher_id,
            series=VoucherSeries(series),
            number=None,
            date=date,
            period_id=period_id,
            description=description,
            status=VoucherStatus.DRAFT,
            fiscal_year_id=fiscal_year_id,
            created_at=now,
            created_by=created_by,
            comment=comment,
        )

    @staticmethod
    def add_row(
        voucher_id: str,
        account_code: str,
        debit: int = 0,
        credit: int = 0,
        description: Optional[str] = None,
        _commit: bool = True,
    ) -> VoucherRow:
        """Add accounting row to draft voucher."""
        row_id = str(uuid.uuid4())
        sql = """
        INSERT INTO voucher_rows (id, voucher_id, account_code, debit, credit, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        now = datetime.now()
        db.execute(
            sql, (row_id, voucher_id, account_code, debit, credit, description, now)
        )
        if _commit:
            db.commit()

        return VoucherRow(
            id=row_id,
            voucher_id=voucher_id,
            account_code=account_code,
            debit=debit,
            credit=credit,
            description=description,
            created_at=now,
        )

    @staticmethod
    def get(voucher_id: str) -> Optional[Voucher]:
        """Get voucher by ID with all rows.

        The derived fields ride along in this query, so reading a voucher
        costs no more than it did before they existed.
        """
        sql = f"{VOUCHER_SELECT_SQL} WHERE vouchers.id = ? LIMIT 1"
        row = db.execute(sql, (voucher_id,)).fetchone()
        if not row:
            return None
        rows = VoucherRepository._rows_for([voucher_id])
        return _voucher_from_row(row, rows.get(voucher_id, []))

    @staticmethod
    def list_posted_corrections(
        original_ids: Sequence[str],
    ) -> Dict[str, List[Voucher]]:
        """`{original_id: [posted corrections]}` for every id, oldest posting
        first -- one query for the vouchers
        and one for their rows, however many originals a page holds."""
        ids = list(dict.fromkeys(original_ids))
        if not ids:
            return {}
        found = []
        for start in range(0, len(ids), _IN_CHUNK):
            chunk = ids[start : start + _IN_CHUNK]
            placeholders = ", ".join("?" for _ in chunk)
            found.extend(
                db.execute(
                    f"{VOUCHER_SELECT_SQL} WHERE vouchers.status = 'posted'"
                    f" AND vouchers.correction_of IN ({placeholders})"
                    " ORDER BY vouchers.posted_at, vouchers.number",
                    tuple(chunk),
                ).fetchall()
            )
        rows = VoucherRepository._rows_for([row["id"] for row in found])
        result: Dict[str, List[Voucher]] = {}
        for row in found:
            result.setdefault(row["correction_of"], []).append(
                _voucher_from_row(row, rows.get(row["id"], []))
            )
        return result

    @staticmethod
    def _rows_for(voucher_ids: Sequence[str]) -> Dict[str, List[VoucherRow]]:
        """`{voucher_id: rows}` for every id, in one query -- a page of
        vouchers reads its rows once, not once per voucher."""
        ids = list(dict.fromkeys(voucher_ids))
        if not ids:
            return {}
        found = []
        # Chunked under SQLite's host-parameter limit: an unpaged list of a
        # large ledger is still one query per 500 vouchers, not one per row.
        for start in range(0, len(ids), _IN_CHUNK):
            chunk = ids[start : start + _IN_CHUNK]
            placeholders = ", ".join("?" for _ in chunk)
            found.extend(
                db.execute(
                    f"SELECT * FROM voucher_rows WHERE voucher_id IN ({placeholders}) "
                    f"ORDER BY created_at",
                    tuple(chunk),
                ).fetchall()
            )
        by_voucher: Dict[str, List[VoucherRow]] = {}
        for row_data in found:
            by_voucher.setdefault(row_data["voucher_id"], []).append(
                VoucherRow(
                    id=row_data["id"],
                    voucher_id=row_data["voucher_id"],
                    account_code=row_data["account_code"],
                    debit=row_data["debit"],
                    credit=row_data["credit"],
                    description=row_data["description"],
                    created_at=datetime.fromisoformat(row_data["created_at"]),
                )
            )
        return by_voucher

    @staticmethod
    def list_for_period(period_id: str, status: Optional[str] = None) -> List[Voucher]:
        """List vouchers for a period."""
        sql = f"{VOUCHER_SELECT_SQL} WHERE vouchers.period_id = ?"
        params = [period_id]

        if status:
            sql += " AND vouchers.status = ?"
            params.append(status)

        sql += " ORDER BY vouchers.date, vouchers.series, vouchers.number"

        page = db.execute(sql, tuple(params)).fetchall()
        rows = VoucherRepository._rows_for([row["id"] for row in page])
        return [_voucher_from_row(row, rows.get(row["id"], [])) for row in page]

    @staticmethod
    def list_all(
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        sort_by: Optional[str] = None,
        sort_order: Optional[str] = None,
        fiscal_year_id: Optional[str] = None,
        exclude_series: Optional[List[str]] = None,
        missing_attachment: Optional[bool] = None,
    ) -> tuple[List[Voucher], int]:
        """List all vouchers across all periods.

        Returns (vouchers, total_count) to support pagination.
        When *search* is given, filters on description (LIKE) or voucher number.
        *missing_attachment* selects posted vouchers with (False) or without
        (True) a linked attachment; a draft is neither.
        *sort_order* defaults to descending, except for ``sort_by="age"`` where
        oldest first is what the caller asked for.
        """
        where_clauses = []
        params: list = []

        if status:
            where_clauses.append("vouchers.status = ?")
            params.append(status)

        if fiscal_year_id:
            where_clauses.append("vouchers.fiscal_year_id = ?")
            params.append(fiscal_year_id)

        if exclude_series:
            placeholders = ", ".join(["?"] * len(exclude_series))
            where_clauses.append(f"vouchers.series NOT IN ({placeholders})")
            params.extend(exclude_series)

        if search:
            where_clauses.append(
                "(vouchers.description LIKE ? OR CAST(vouchers.number AS TEXT) LIKE ?)"
            )
            like = f"%{search}%"
            params.extend([like, like])

        if missing_attachment is not None:
            # The flag only means something on a posted voucher: a draft
            # without an attachment is a draft, not a complement to chase.
            negation = "" if missing_attachment else "NOT "
            where_clauses.append(
                f"(vouchers.status = 'posted' AND {negation}{MISSING_ATTACHMENT_SQL})"
            )

        where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        # Total count
        count_sql = f"SELECT COUNT(*) as cnt FROM vouchers{where_sql}"
        total = db.execute(count_sql, tuple(params)).fetchone()["cnt"]

        # Sorting. The whitelist is the boundary against SQL injection in
        # ORDER BY - it stays a whitelist. "age" sorts on the same column as
        # "date"; what differs is that it defaults to oldest first.
        allowed_sort = {"date", "number", "age"}
        sort_col = sort_by if sort_by in allowed_sort else "date"
        if sort_order is None:
            sort_order = "asc" if sort_col == "age" else "desc"
        sort_dir = "ASC" if sort_order == "asc" else "DESC"
        if sort_col == "number":
            # A draft has no number. SQLite
            # puts NULL first in ASC and last in DESC; drafts go last in both
            # directions, after the posted series they have not joined yet.
            order_clause = (
                f"vouchers.number IS NULL, vouchers.series {sort_dir}, "
                f"vouchers.number {sort_dir}, vouchers.date {sort_dir}"
            )
        else:
            order_clause = f"vouchers.date {sort_dir}, vouchers.series, vouchers.number"

        # Fetch the page in one query, derived fields joined in, then every
        # row of the page in one more: no query per row.
        sql = f"{VOUCHER_SELECT_SQL}{where_sql} ORDER BY {order_clause}"
        page_params = list(params)

        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            page_params.extend([limit, offset])

        page = db.execute(sql, tuple(page_params)).fetchall()
        rows = VoucherRepository._rows_for([row["id"] for row in page])
        vouchers = [_voucher_from_row(row, rows.get(row["id"], [])) for row in page]
        return vouchers, total

    @staticmethod
    def lacks_underlag(voucher_id: str) -> bool:
        """The posted voucher has neither a document nor statement cover --
        `MISSING_ATTACHMENT_SQL` without the waiver, so a human may approve
        it without underlag (migration 051)."""
        row = db.execute(
            f"""
            SELECT 1 FROM vouchers
            WHERE vouchers.id = ? AND vouchers.status = 'posted'
              AND {MISSING_DOCUMENT_SQL} AND NOT {STATEMENT_COVERED_SQL}
            """,
            (voucher_id,),
        ).fetchone()
        return row is not None

    @staticmethod
    def count_missing_attachments(
        min_row_ore: Optional[int] = None, fiscal_year_id: Optional[str] = None
    ) -> int:
        """Posted vouchers that lack a document (the
        predicate).

        With *min_row_ore*, only vouchers with a row whose debit or credit
        exceeds it: the compliance check's 500 kr threshold is
        ``min_row_ore=50000``. `vouchers` stays unaliased for the predicate.
        With *fiscal_year_id*, only that year's vouchers.
        """
        sql = f"""
            SELECT COUNT(*) AS cnt FROM vouchers
            WHERE vouchers.status = 'posted' AND {MISSING_ATTACHMENT_SQL}
        """
        params: Tuple[Any, ...] = ()
        if fiscal_year_id is not None:
            sql += " AND vouchers.fiscal_year_id = ?"
            params = (fiscal_year_id,)
        if min_row_ore is not None:
            sql += """
            AND EXISTS (
                SELECT 1 FROM voucher_rows vr
                WHERE vr.voucher_id = vouchers.id
                AND (vr.debit > ? OR vr.credit > ?)
            )
            """
            params = params + (min_row_ore, min_row_ore)
        return db.execute(sql, params).fetchone()["cnt"]

    @staticmethod
    def match_candidates(
        document_date: Optional[date],
        total_ore: int,
        *,
        date_window: Tuple[int, int],
        amount_window_ore: int,
        include_settlements: bool = True,
    ) -> List[MatchCandidateRow]:
        """Posted vouchers an underlag could belong to,
        in one query.

        Candidates are posted, lack a document of their own
        (`MISSING_DOCUMENT_SQL`: a statement row alone does not shut a
        voucher out; so no SIE4 import, §12.5), and are not in series `IB`.
        Without *include_settlements*, a voucher that only settles a
        receivable or payable (`SETTLEMENT_SQL`) is left out too: the
        service passes it false for a document with VAT. *date_window* is
        `(days_before, days_after)` around *document_date*, both ends
        included; *amount_window_ore* bounds `|total_ore − voucher_ore|`.
        Both come from the caller (`services/interpretation.py`); there are
        no defaults here. Without *document_date* neither window applies:
        no date filter, and only `voucher_ore == total_ore` matches.

        The amount (debit sum less öresutjämning, see `_candidate_rows`),
        the `vat_in` sum and the bank transaction are joined
        in, so the query count does not grow with the candidates. A voucher
        linked to several bank transactions is still one row: it carries
        the **earliest** (`transaction_date`, then `id` for a tie).

        Unranked; ordered by date, series and number so the result is
        stable. The ranking is the service's (§7.3).
        """
        where = [
            "vouchers.status = 'posted'",
            "vouchers.series != 'IB'",
            MISSING_DOCUMENT_SQL,
        ]
        if not include_settlements:
            where.append(f"NOT {SETTLEMENT_SQL}")
        params: list = []
        if document_date is not None:
            before, after = date_window
            where.append("vouchers.date BETWEEN ? AND ?")
            params.extend(
                [
                    (document_date - timedelta(days=before)).isoformat(),
                    (document_date + timedelta(days=after)).isoformat(),
                ]
            )
            window = amount_window_ore
        else:
            window = 0
        params.extend([total_ore, window])
        return VoucherRepository._candidate_rows(
            where, params, having="ABS(voucher_ore - ?) <= ?"
        )

    @staticmethod
    def line_match_candidates(
        lines: Sequence[Tuple[date, int]], *, date_window_days: int
    ) -> List[MatchCandidateRow]:
        """Posted vouchers one dated line of an underlag could belong to, for
        all *lines* (`(date, amount_ore)`) in one query: the same candidates
        as `match_candidates` (posted, lacking a document of their own, not
        `IB`), dated within *date_window_days* of the earliest and latest
        line, with `voucher_ore` equal to one of the lines' amounts. Which
        line a row fits is the service's to decide; the window comes from
        the caller (`services/interpretation.py`)."""
        if not lines:
            return []
        dates = [line_date for line_date, _ in lines]
        amounts = sorted({amount for _, amount in lines})
        where = [
            "vouchers.status = 'posted'",
            "vouchers.series != 'IB'",
            MISSING_DOCUMENT_SQL,
            "vouchers.date BETWEEN ? AND ?",
        ]
        params: list = [
            (min(dates) - timedelta(days=date_window_days)).isoformat(),
            (max(dates) + timedelta(days=date_window_days)).isoformat(),
            *amounts,
        ]
        placeholders = ", ".join("?" for _ in amounts)
        return VoucherRepository._candidate_rows(
            where, params, having=f"voucher_ore IN ({placeholders})"
        )

    @staticmethod
    def candidate_row(voucher_id: str) -> Optional[MatchCandidateRow]:
        """One posted voucher as a `match_candidates` row -- the same
        fields, joins and bank-transaction choice, in one query -- whatever
        its date, amount or underlag. For `expected`, which is counted against the voucher the agent named even
        outside the windows. `None` for a draft or an unknown id."""
        rows = VoucherRepository._candidate_rows(
            ["vouchers.status = 'posted'", "vouchers.id = ?"], [voucher_id]
        )
        return rows[0] if rows else None

    @staticmethod
    def match_still_open(voucher_id: str, intake_source_id: str) -> bool:
        """`match.still_open`, at read time:
        the voucher still lacks a document of its own
        (`MISSING_DOCUMENT_SQL`) **and** the source has no current row in `voucher_intake_sources` (linked to
        neither this voucher nor another). Reads only."""
        row = db.execute(
            f"""
            SELECT EXISTS (
                       SELECT 1 FROM vouchers
                       WHERE vouchers.id = ? AND {MISSING_DOCUMENT_SQL}
                   )
               AND NOT EXISTS (
                       SELECT 1 FROM voucher_intake_sources vis
                       WHERE vis.intake_source_id = ?
                         AND {CURRENT_LINK_SQL.format(alias='vis')}
                   ) AS still_open
            """,
            (voucher_id, intake_source_id),
        ).fetchone()
        return bool(row["still_open"])

    @staticmethod
    def _candidate_rows(
        where: Sequence[str], params: Sequence, *, having: Optional[str] = None
    ) -> List[MatchCandidateRow]:
        """The candidate query behind `match_candidates` and
        `candidate_row`: *where* filters `vouchers` (unaliased, for the
        shared predicate), *having* optionally bounds `voucher_ore`; the
        `?`s of both are in *params*, in that order.

        `voucher_ore` is the debit sum less what is credited to
        öresutjämning (`ROUNDING_ACCOUNT`): the amount actually charged or
        paid. An AGI voucher clears 2730 in öre and credits the öre to 3740,
        a receipt rounded down to whole kronor does the same, and the
        underlag states the rounded amount. A rounding debited to 3740 is
        already in the debit sum on the paid side."""
        having_sql = f"HAVING {having}" if having else ""
        sql = f"""
            WITH totals AS (
                SELECT vouchers.id AS id,
                       vouchers.series AS series,
                       vouchers.number AS number,
                       vouchers.date AS date,
                       vouchers.description AS description,
                       SUM(vr.debit) - SUM(CASE WHEN vr.account_code = ?
                                                THEN vr.credit ELSE 0 END)
                           AS voucher_ore,
                       SUM(CASE WHEN a.account_type = 'vat_in'
                                THEN vr.debit - vr.credit END) AS vat_ore
                FROM vouchers
                JOIN voucher_rows vr ON vr.voucher_id = vouchers.id
                LEFT JOIN accounts a ON a.code = vr.account_code
                WHERE {" AND ".join(where)}
                GROUP BY vouchers.id
                {having_sql}
            ),
            bank AS (
                SELECT vbt.voucher_id AS voucher_id,
                       bt.id AS id,
                       bt.transaction_date AS date,
                       bt.amount AS amount_ore,
                       bt.counterpart_name AS counterpart_name,
                       bt.description AS description,
                       ROW_NUMBER() OVER (
                           PARTITION BY vbt.voucher_id
                           ORDER BY bt.transaction_date, bt.id
                       ) AS rank_in_voucher
                FROM current_voucher_bank_transactions vbt
                JOIN bank_transactions bt ON bt.id = vbt.bank_transaction_id
                WHERE vbt.voucher_id IN (SELECT id FROM totals)
            )
            SELECT totals.*,
                   bank.id AS bank_id,
                   bank.date AS bank_date,
                   bank.amount_ore AS bank_amount_ore,
                   bank.counterpart_name AS bank_counterpart_name,
                   bank.description AS bank_description
            FROM totals
            LEFT JOIN bank
                ON bank.voucher_id = totals.id AND bank.rank_in_voucher = 1
            ORDER BY totals.date, totals.series, totals.number
        """
        rows = db.execute(sql, (ROUNDING_ACCOUNT, *params)).fetchall()
        return [
            MatchCandidateRow(
                voucher_id=row["id"],
                voucher_number=f"{row['series']}-{row['number']}",
                voucher_date=date.fromisoformat(str(row["date"])[:10]),
                voucher_description=row["description"],
                voucher_ore=row["voucher_ore"],
                vat_ore=row["vat_ore"],
                bank_transaction=(
                    CandidateBankTransaction(
                        id=row["bank_id"],
                        date=date.fromisoformat(str(row["bank_date"])[:10]),
                        amount_ore=row["bank_amount_ore"],
                        counterpart_name=row["bank_counterpart_name"],
                        description=row["bank_description"],
                    )
                    if row["bank_id"] is not None
                    else None
                ),
            )
            for row in rows
        ]

    @staticmethod
    def numbers_for(voucher_ids: Sequence[str]) -> Dict[str, Tuple[str, int]]:
        """`{id: (series, number)}` for those of `voucher_ids` that are
        posted, in one query -- a list of drafts asks once, not once per
        row. Drafts have no number and are
        left out, as are ids with no voucher (a superseded draft's voucher
        is deleted)."""
        ids = list(dict.fromkeys(voucher_ids))
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT id, series, number FROM vouchers "
            f"WHERE status = 'posted' AND id IN ({placeholders})",
            tuple(ids),
        ).fetchall()
        return {row["id"]: (row["series"], row["number"]) for row in rows}

    @staticmethod
    def account_balances_around(voucher_id: str) -> List[Tuple[str, int, int]]:
        """Each account a posted voucher touches, once, in the order its rows
        first name it, with the account's balance (debit - credit, öre) in
        the voucher's fiscal year before and after the voucher
        (the receipt).

        *Before* sums the posted rows of vouchers in the same fiscal year
        that were posted earlier than this one (`posted_at`, then `rowid`
        for a tie), so a receipt written late -- on a resumed replay --
        still says what the posting changed when it happened. *After* is
        before plus the voucher's own net on the account. One statement: the
        correlated sum runs per touched account inside SQLite, not per
        account in a Python loop.
        """
        sql = """
            WITH v AS (
                SELECT rowid AS rid, id, fiscal_year_id, posted_at
                FROM vouchers WHERE id = ?
            ),
            touched AS (
                SELECT account_code,
                       MIN(rowid) AS first_row,
                       SUM(debit - credit) AS own
                FROM voucher_rows
                WHERE voucher_id = (SELECT id FROM v)
                GROUP BY account_code
            )
            SELECT t.account_code AS account_code,
                   COALESCE((
                       SELECT SUM(r.debit - r.credit)
                       FROM voucher_rows AS r
                       JOIN vouchers AS o ON o.id = r.voucher_id
                       WHERE r.account_code = t.account_code
                         AND o.status = 'posted'
                         AND o.series != 'IB'
                         AND o.fiscal_year_id = v.fiscal_year_id
                         AND o.id != v.id
                         AND (COALESCE(o.posted_at, '') < v.posted_at
                              OR (COALESCE(o.posted_at, '') = v.posted_at
                                  AND o.rowid < v.rid))
                   ), 0) AS before_ore,
                   t.own AS own_ore
            FROM touched AS t CROSS JOIN v
            ORDER BY t.first_row
        """
        rows = db.execute(sql, (voucher_id,)).fetchall()
        return [
            (
                row["account_code"],
                row["before_ore"],
                row["before_ore"] + row["own_ore"],
            )
            for row in rows
        ]

    @staticmethod
    def post(
        voucher_id: str, number: Optional[int] = None, _commit: bool = True
    ) -> int:
        """Post a draft voucher (make immutable - BFL varaktighet requirement).

        The number is set in the same UPDATE as the status change: *number* when given (SIE4 import keeps the
        file's numbers), otherwise MAX(number) + 1 over posted vouchers in the
        same series and fiscal year. One statement, so the read and the write
        cannot land in different transactions; UNIQUE(series, number,
        fiscal_year_id) is the backstop. Returns the number assigned.
        """
        sql = """
            UPDATE vouchers
            SET status = 'posted',
                posted_at = ?,
                number = COALESCE(?, (
                    SELECT COALESCE(MAX(p.number), 0) + 1
                    FROM vouchers AS p
                    WHERE p.series = vouchers.series
                      AND p.fiscal_year_id = vouchers.fiscal_year_id
                      AND p.status = 'posted'
                ))
            WHERE id = ? AND status = 'draft'
        """
        cursor = db.execute(sql, (datetime.now(), number, voucher_id))
        if cursor.rowcount != 1:
            raise ValueError(f"Voucher {voucher_id} is not a draft")
        assigned = db.execute(
            "SELECT number FROM vouchers WHERE id = ?", (voucher_id,)
        ).fetchone()["number"]
        if _commit:
            db.commit()
        return assigned

    @staticmethod
    def create_correction(
        original_voucher_id: str,
        series: str = "B",
        created_by: str = "system",
        period_id_override: Optional[str] = None,
        _commit: bool = True,
        voucher_date: Optional[date] = None,
        description: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> Voucher:
        """Create correction voucher (B-series) for an original voucher.

        If period_id_override is given, the correction is booked into that
        period instead of the original's (needed when the original period
        is locked). `voucher_date` and `description` default to the
        original's date and `Correction of voucher …`.
        """
        # Get original voucher
        original = VoucherRepository.get(original_voucher_id)
        if not original:
            raise ValueError("Original voucher not found")

        target_period_id = period_id_override or original.period_id

        # The fiscal year of the target period; the number is set at posting
        period_row = db.execute(
            "SELECT fiscal_year_id FROM periods WHERE id = ?", (target_period_id,)
        ).fetchone()
        fiscal_year_id = period_row["fiscal_year_id"] if period_row else ""

        # Create new B-series voucher referencing the original
        correction_id = str(uuid.uuid4())

        sql = """
        INSERT INTO vouchers (id, series, date, period_id, fiscal_year_id, description, status, correction_of, created_by, created_at, comment)
        VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)
        """
        now = datetime.now()
        if description is None:
            description = (
                f"Correction of voucher {original.series}{original.number:06d}"
            )
        if voucher_date is None:
            voucher_date = original.date

        db.execute(
            sql,
            (
                correction_id,
                series,
                voucher_date,
                target_period_id,
                fiscal_year_id,
                description,
                original_voucher_id,
                created_by,
                now,
                comment,
            ),
        )
        if _commit:
            db.commit()

        return Voucher(
            id=correction_id,
            series=VoucherSeries(series),
            number=None,
            date=voucher_date,
            period_id=target_period_id,
            description=description,
            status=VoucherStatus.DRAFT,
            fiscal_year_id=fiscal_year_id,
            correction_of=original_voucher_id,
            created_at=now,
            created_by=created_by,
            comment=comment,
        )

    @staticmethod
    def delete_draft(voucher_id: str, _commit: bool = True) -> bool:
        """Delete draft voucher (before posting).

        `_commit=False` lets a caller replace a draft inside its own
        transaction (`DraftService.propose`).
        """
        voucher = VoucherRepository.get(voucher_id)
        if not voucher or voucher.is_posted():
            raise ValueError("Can only delete draft vouchers")

        # Delete rows
        db.execute("DELETE FROM voucher_rows WHERE voucher_id = ?", (voucher_id,))
        # Delete voucher
        db.execute("DELETE FROM vouchers WHERE id = ?", (voucher_id,))
        if _commit:
            db.commit()
        return True

    @staticmethod
    def count_attachments(voucher_id: str) -> int:
        """Files attached to the voucher. `attachments` cascades on a deleted
        voucher, so a draft is not discarded while it has any."""
        row = db.execute(
            "SELECT COUNT(*) AS n FROM attachments WHERE voucher_id = ?",
            (voucher_id,),
        ).fetchone()
        return int(row["n"])

    @staticmethod
    def update_description(
        voucher_id: str, description: str, _commit: bool = True
    ) -> None:
        """Update voucher description."""
        db.execute(
            "UPDATE vouchers SET description = ? WHERE id = ?",
            (description, voucher_id),
        )
        if _commit:
            db.commit()

    @staticmethod
    def replace_rows(
        voucher_id: str,
        rows_data: List[Dict],
        _commit: bool = True,
    ) -> List[VoucherRow]:
        """Replace all rows on a voucher (delete + re-insert)."""
        db.execute("DELETE FROM voucher_rows WHERE voucher_id = ?", (voucher_id,))
        new_rows = []
        now = datetime.now()
        for rd in rows_data:
            row_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO voucher_rows
                   (id, voucher_id, account_code, debit, credit, description, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    row_id,
                    voucher_id,
                    rd["account"],
                    rd.get("debit", 0),
                    rd.get("credit", 0),
                    rd.get("description"),
                    now,
                ),
            )
            new_rows.append(
                VoucherRow(
                    id=row_id,
                    voucher_id=voucher_id,
                    account_code=rd["account"],
                    debit=rd.get("debit", 0),
                    credit=rd.get("credit", 0),
                    description=rd.get("description"),
                    created_at=now,
                )
            )
        if _commit:
            db.commit()
        return new_rows

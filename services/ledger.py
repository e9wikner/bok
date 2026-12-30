"""Ledger service - core accounting logic."""

import logging
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

from domain.models import Account, FiscalYear, Period, Voucher, VoucherRow
from domain.types import AccountType, AuditAction, VoucherSeries, VoucherStatus
from domain.validation import (
    FiscalYearValidator,
    PeriodValidator,
    ValidationError,
    VoucherValidator,
    validate_complete_voucher,
)
from repositories.account_repo import AccountRepository
from repositories.audit_repo import AuditRepository
from repositories.period_repo import PeriodRepository
from repositories.voucher_repo import VoucherRepository

logger = logging.getLogger(__name__)


def run_statement_match_after_posting() -> None:
    """Link statement transactions to vouchers posted since the last run
    (`services/statement_match.py`). Never raises: the posting already
    succeeded. Deferred import (AGENTS.md: service-to-service imports wait
    until the method runs)."""
    from services.statement_match import StatementMatchService

    StatementMatchService().run_quietly()


def _today() -> date:
    """The server's date, for where a correction is booked.
    A function so tests can fix it."""
    return date.today()


class LedgerService:
    """Core accounting service (Bokföringssystem)."""

    def __init__(self):
        self.vouchers = VoucherRepository()
        self.periods = PeriodRepository()
        self.accounts = AccountRepository()
        self.audit = AuditRepository()

    def create_voucher(
        self,
        series: str,
        date: date,
        period_id: str,
        description: str,
        rows_data: List[Dict],
        created_by: str = "system",
        _commit: bool = True,
        comment: Optional[str] = None,
    ) -> Voucher:
        """Create new draft voucher with rows.

        Validates all business rules before persisting to ensure
        no invalid data is written to the database.

        A draft has no number; `post_voucher` sets it. An explicit number, as in the SIE4
        import, is passed to `post_voucher`.
        """
        # IB is opening state, not a voucher (services/opening_balance.py).
        # An `IB`-series voucher would be ignored by every report.
        if series == VoucherSeries.IB.value:
            raise ValidationError(
                "opening_balance_not_a_voucher",
                "Opening balances are not booked as vouchers",
                "state the first fiscal year's opening balance with PUT "
                "/api/v1/fiscal-years/{id}/opening-balances; later years "
                "derive theirs from the previous year",
            )

        # Get period to verify it's open
        period = self.periods.get_period(period_id)
        if not period:
            raise ValidationError(
                "period_not_found", "Period not found", f"period_id={period_id}"
            )

        PeriodValidator.validate_period_closed(period)

        # Get all accounts for validation
        all_accounts = self.accounts.get_all_as_dict()

        # Build in-memory voucher for validation BEFORE persisting
        temp_voucher = Voucher(
            id="temp",
            series=VoucherSeries(series),
            number=None,
            date=date,
            period_id=period_id,
            description=description,
            status=VoucherStatus.DRAFT,
            created_by=created_by,
        )
        for row_data in rows_data:
            temp_voucher.rows.append(
                VoucherRow(
                    id="temp",
                    voucher_id="temp",
                    account_code=row_data["account"],
                    debit=row_data.get("debit", 0),
                    credit=row_data.get("credit", 0),
                    description=row_data.get("description"),
                )
            )

        # Validate BEFORE writing to database
        validate_complete_voucher(temp_voucher, period, all_accounts)

        def persist_voucher() -> Voucher:
            voucher = self.vouchers.create(
                series=series,
                date=date,
                period_id=period_id,
                description=description,
                fiscal_year_id=period.fiscal_year_id,
                created_by=created_by,
                _commit=False,
                comment=comment,
            )
            for row_data in rows_data:
                row = self.vouchers.add_row(
                    voucher_id=voucher.id,
                    account_code=row_data["account"],
                    debit=row_data.get("debit", 0),
                    credit=row_data.get("credit", 0),
                    description=row_data.get("description"),
                    _commit=False,
                )
                voucher.rows.append(row)
            return voucher

        if _commit:
            from db.database import db

            with db.transaction():
                voucher = persist_voucher()
        else:
            voucher = persist_voucher()

        # Log
        self.audit.log(
            entity_type="voucher",
            entity_id=voucher.id,
            action=AuditAction.CREATED.value,
            actor=created_by,
            payload={
                "series": voucher.series.value,
                "number": voucher.number,
                "date": voucher.date.isoformat(),
                "rows_count": len(voucher.rows),
            },
            _commit=_commit,
        )

        return voucher

    def post_voucher(
        self,
        voucher_id: str,
        auto_post: bool = False,
        actor: str = "system",
        _commit: bool = True,
        number: int | None = None,
    ) -> Voucher:
        """Post voucher (make immutable - BFL varaktighet requirement).

        The voucher gets its number here, in the same UPDATE as the status
        change: *number* if given (SIE4 import keeps the file's numbers),
        otherwise the next among posted vouchers in the series and fiscal
        year.
        """
        voucher = self.vouchers.get(voucher_id)
        if not voucher:
            raise ValidationError(
                "voucher_not_found", "Voucher not found", f"voucher_id={voucher_id}"
            )

        # Get period
        period = self.periods.get_period(voucher.period_id)
        if not period:
            raise ValidationError(
                "period_not_found", "Period not found", f"period_id={voucher.period_id}"
            )

        # Validate can post
        VoucherValidator.validate_can_post(voucher, period)

        # Post (make immutable) and number it
        voucher.number = self.vouchers.post(voucher.id, number=number, _commit=_commit)

        # Log
        self.audit.log(
            entity_type="voucher",
            entity_id=voucher.id,
            action=AuditAction.POSTED.value,
            actor=actor,
            payload={
                "series": voucher.series.value,
                "number": voucher.number,
                "total_debit": voucher.get_total_debit(),
                "total_credit": voucher.get_total_credit(),
            },
            _commit=_commit,
        )

        # A statement imported earlier may hold this voucher's underlag. Only
        # once committed: inside a caller's transaction the caller runs it
        # after its own commit (`run_statement_match_after_posting`). A SIE4
        # import's documents live in the old system.
        if _commit and actor != "sie4_import":
            run_statement_match_after_posting()

        # Reload to get updated status
        return self.vouchers.get(voucher.id)

    def create_correction(
        self,
        original_voucher_id: str,
        correction_rows: List[Dict],
        actor: str = "system",
        _commit: bool = True,
        voucher_date: Optional[date] = None,
        description: Optional[str] = None,
        comment: Optional[str] = None,
    ) -> Voucher:
        """Create correction voucher (B-series) for an original voucher.

        Booked in the original's
        period if open, otherwise the latest open period in the same fiscal
        year. `voucher_date` defaults to the date `correction_target` derives
        for today -- never the original's date, which lies outside the target
        period when the original's is locked (F12) -- and `description` to
        `Correction of voucher …`. A thread proposal passes its own date
        (the same rule, its own clock) and the agent's description, which the
        human sees on the card before posting.

        `ValidationError(no_open_period)` when no date is given and the
        fiscal year has no open period.
        """
        original = self.vouchers.get(original_voucher_id)
        if not original:
            raise ValidationError("voucher_not_found", "Original voucher not found")

        if not original.is_posted():
            raise ValidationError(
                "not_posted",
                "Can only correct posted vouchers",
                "original voucher must be in 'posted' status",
            )

        # Find an unlocked period for the correction.
        # If the original period is locked, use the latest unlocked period
        # in the same fiscal year (BFL: corrections go in current period).
        if voucher_date is None:
            target, voucher_date = self.correction_target(original, _today())
        else:
            target = self._target_correction_period(original)
        target_period_id = target.id if target else original.period_id

        # Create B-series correction voucher
        correction = self.vouchers.create_correction(
            original_voucher_id=original.id,
            series="B",
            created_by=actor,
            period_id_override=target_period_id,
            _commit=_commit,
            voucher_date=voucher_date,
            description=description,
            comment=comment,
        )

        # Get period and accounts for validation
        period = self.periods.get_period(target_period_id)
        all_accounts = self.accounts.get_all_as_dict()

        # Add correction rows (typically reversal + corrected entries)
        for row_data in correction_rows:
            row = self.vouchers.add_row(
                voucher_id=correction.id,
                account_code=row_data["account"],
                debit=row_data.get("debit", 0),
                credit=row_data.get("credit", 0),
                description=row_data.get("description", "Correction"),
                _commit=_commit,
            )
            correction.rows.append(row)

        # Validate
        validate_complete_voucher(correction, period, all_accounts)

        # Log
        self.audit.log(
            entity_type="voucher",
            entity_id=correction.id,
            action=AuditAction.CORRECTED.value,
            actor=actor,
            payload={
                "correcting": original.id,
                "original_series": original.series.value,
                "original_number": original.number,
            },
            _commit=_commit,
        )

        return correction

    def create_posted_correction(
        self,
        original_voucher_id: str,
        corrected_rows: List[Dict],
        reason: str | None = None,
        actor: str = "system",
        _commit: bool = True,
    ) -> Voucher:
        """Create and post a B-series correction for a posted voucher.

        The posted correction contains reversal rows for the original voucher
        followed by the corrected rows supplied by the caller, dated and
        booked by `correction_target`.

        The voucher, its number and the correction history are one unit: a
        failure writing the history rolls the correction back (F12). With
        `_commit=False` the caller's transaction is that unit; by default
        this method opens one of its own.
        """
        if _commit:
            from db.database import db

            with db.transaction():
                correction = self.create_posted_correction(
                    original_voucher_id,
                    corrected_rows,
                    reason=reason,
                    actor=actor,
                    _commit=False,
                )
            return correction

        original = self.vouchers.get(original_voucher_id)
        if not original:
            raise ValidationError("voucher_not_found", "Original voucher not found")
        if not original.is_posted():
            raise ValidationError(
                "not_posted",
                "Can only correct posted vouchers",
                "original voucher must be in 'posted' status",
            )

        target_period, voucher_date = self.correction_target(original, _today())
        correction_rows = self.reversal_rows(original) + corrected_rows

        self._validate_correction_rows(
            original, target_period, voucher_date, correction_rows
        )
        correction = self.create_correction(
            original_voucher_id=original.id,
            correction_rows=correction_rows,
            actor=actor,
            _commit=_commit,
            voucher_date=voucher_date,
        )
        correction = self.post_voucher(correction.id, actor=actor, _commit=_commit)

        self.record_correction_history(
            original=original,
            correction=correction,
            corrected_rows=corrected_rows,
            reason=reason,
            actor=actor,
            _commit=_commit,
        )
        return correction

    def update_voucher(
        self,
        voucher_id: str,
        rows_data: List[Dict],
        description: str | None = None,
        reason: str | None = None,
        actor: str = "system",
    ) -> Voucher:
        """Update a voucher's rows (and optionally description) in-place.

        Records old and new state in the audit log so changes are fully
        traceable.  Works for both draft and posted vouchers.
        """
        voucher = self.vouchers.get(voucher_id)
        if not voucher:
            raise ValidationError("voucher_not_found", "Voucher not found")

        VoucherValidator.validate_can_edit(voucher)

        # Snapshot old state for audit
        old_rows = [
            {"account": r.account_code, "debit": r.debit, "credit": r.credit}
            for r in voucher.rows
        ]
        old_description = voucher.description

        # Validate new rows against accounts + period
        period = self.periods.get_period(voucher.period_id)
        all_accounts = self.accounts.get_all_as_dict()

        new_description = (
            description if description is not None else voucher.description
        )

        # Build temp voucher for validation
        temp = Voucher(
            id=voucher.id,
            series=voucher.series,
            number=voucher.number,
            date=voucher.date,
            period_id=voucher.period_id,
            description=new_description,
            status=voucher.status,
            created_by=voucher.created_by,
        )
        for rd in rows_data:
            temp.rows.append(
                VoucherRow(
                    id="temp",
                    voucher_id=voucher.id,
                    account_code=rd["account"],
                    debit=rd.get("debit", 0),
                    credit=rd.get("credit", 0),
                )
            )

        validate_complete_voucher(temp, period, all_accounts)

        # Persist
        from db.database import db

        with db.transaction():
            if description is not None and description != old_description:
                self.vouchers.update_description(voucher_id, description, _commit=False)
            self.vouchers.replace_rows(voucher_id, rows_data, _commit=False)

        # Audit log with before/after
        new_rows = [
            {
                "account": rd["account"],
                "debit": rd.get("debit", 0),
                "credit": rd.get("credit", 0),
            }
            for rd in rows_data
        ]
        self.audit.log(
            entity_type="voucher",
            entity_id=voucher_id,
            action=AuditAction.CORRECTED.value,
            actor=actor,
            payload={
                "reason": reason or "Korrigering",
                "old_description": old_description,
                "new_description": new_description,
                "old_rows": old_rows,
                "new_rows": new_rows,
            },
        )

        return self.vouchers.get(voucher_id)

    @staticmethod
    def reversal_rows(original: Voucher) -> List[Dict]:
        """The reversal of `original`: each of its rows, debit and credit
        swapped. Mechanical, so that it cannot be wrong because a model
        counted; `/correct` and a thread's
        correction proposal both build it here."""
        return [
            {
                "account": row.account_code,
                "debit": row.credit,
                "credit": row.debit,
                "description": f"Återföring {original.series.value}{original.number}",
            }
            for row in original.rows
        ]

    def correction_target(self, original: Voucher, today: date) -> Tuple[Period, date]:
        """Where a correction of `original` is booked, and on which date:
        the original's period if open,
        otherwise the latest open period in the same fiscal year; `today` if
        it lies in that period, otherwise its last day -- and never before
        the original's own date: an AGI booked on its due date the 12th and
        corrected on the 5th is corrected on the 12th, not a week before the
        voucher it corrects.

        `ValidationError(no_open_period)` when the fiscal year has no open
        period -- a correction across the year end is out of scope."""
        period = self._target_correction_period(original)
        if period is None or period.locked:
            raise ValidationError(
                "no_open_period",
                "No open period in the original voucher's fiscal year",
                details=f"voucher_id={original.id}, period_id={original.period_id}",
            )
        if period.start_date <= today <= period.end_date:
            voucher_date = today
        else:
            voucher_date = period.end_date
        if voucher_date < original.date <= period.end_date:
            voucher_date = original.date
        return period, voucher_date

    def _target_correction_period(self, original: Voucher) -> Period:
        original_period = self.periods.get_period(original.period_id)
        if original_period and original_period.locked:
            unlocked = self._find_unlocked_period(original.period_id)
            return unlocked if unlocked else original_period
        return original_period

    def _validate_correction_rows(
        self,
        original: Voucher,
        period: Period,
        voucher_date: date,
        correction_rows: List[Dict],
    ) -> None:
        all_accounts = self.accounts.get_all_as_dict()
        temp = Voucher(
            id="temp",
            series=VoucherSeries.B,
            number=None,
            date=voucher_date,
            period_id=period.id,
            description=f"Correction of voucher {original.series.value}{original.number:06d}",
            status=VoucherStatus.DRAFT,
            created_by="system",
            correction_of=original.id,
        )
        for row_data in correction_rows:
            temp.rows.append(
                VoucherRow(
                    id="temp",
                    voucher_id="temp",
                    account_code=row_data["account"],
                    debit=row_data.get("debit", 0),
                    credit=row_data.get("credit", 0),
                    description=row_data.get("description"),
                )
            )
        validate_complete_voucher(temp, period, all_accounts)

    def record_correction_history(
        self,
        original: Voucher,
        correction: Voucher,
        corrected_rows: List[Dict],
        reason: str | None,
        actor: str,
        _commit: bool = True,
    ) -> None:
        """The `correction_history` row for a posted correction: the
        original as it was (`original_data`) and as it should have been
        (`corrected_data`: the original's description with the corrected
        rows -- never the reversal).

        Raises on failure. It used to swallow every exception, which let a
        correction be posted without its history; the posting's transaction
        now rolls back instead.
        """
        from repositories.accounting_correction_repo import (
            AccountingCorrectionRepository,
        )

        AccountingCorrectionRepository.create(
            original_voucher_id=original.id,
            corrected_voucher_id=correction.id,
            original_data=self._voucher_snapshot(original),
            corrected_data={
                "description": original.description,
                "rows": [
                    {
                        "account_code": row["account"],
                        "debit": row.get("debit", 0),
                        "credit": row.get("credit", 0),
                        "description": row.get("description"),
                    }
                    for row in corrected_rows
                ],
                "correction_voucher_id": correction.id,
            },
            change_type="multiple",
            corrected_by=actor,
            correction_reason=reason,
            _commit=_commit,
        )

    def _voucher_snapshot(self, voucher: Voucher) -> Dict:
        return {
            "id": voucher.id,
            "series": voucher.series.value,
            "number": voucher.number,
            "description": voucher.description,
            "rows": [
                {
                    "account_code": row.account_code,
                    "debit": row.debit,
                    "credit": row.credit,
                    "description": row.description,
                }
                for row in voucher.rows
            ],
        }

    def _find_unlocked_period(self, original_period_id: str):
        """Find the latest unlocked period in the same fiscal year."""
        original_period = self.periods.get_period(original_period_id)
        if not original_period:
            return None
        periods = self.periods.list_periods(original_period.fiscal_year_id)
        # Return the latest unlocked period
        unlocked = [p for p in periods if not p.locked]
        return unlocked[-1] if unlocked else None

    def create_account(
        self,
        code: str,
        name: str,
        account_type: str,
        vat_code: Optional[str] = None,
        sru_code: Optional[str] = None,
        active: bool = True,
        actor: str = "system",
    ) -> Account:
        """Add an account to the kontoplan, audit-logged.

        The kontoplan is not räkenskapsinformation the way a posted voucher
        is: adding an account changes no balance and no voucher, so the
        agent may do it. An existing code is never overwritten; its name
        is corrected with `rename_account`.
        """
        from domain.invoice_validation import VATCalculator

        code = code.strip()
        name = name.strip()
        if not (len(code) == 4 and code.isdigit() and "1000" <= code <= "8999"):
            raise ValidationError(
                "invalid_account_code",
                "Kontokoden ska vara fyra siffror mellan 1000 och 8999 (BAS)",
                details=f"code={code!r}",
            )
        if not name:
            raise ValidationError("invalid_account_name", "Kontot behöver ett namn")
        try:
            parsed_type = AccountType(account_type)
        except ValueError:
            raise ValidationError(
                "invalid_account_type",
                f"Okänd kontotyp {account_type!r}",
                details=f"giltiga: {[t.value for t in AccountType]}",
            )
        if vat_code is not None and vat_code not in VATCalculator.VAT_PERCENT:
            raise ValidationError(
                "invalid_vat_code",
                f"Okänd momskod {vat_code!r}",
                details=f"giltiga: {sorted(VATCalculator.VAT_PERCENT)}",
            )
        existing = self.accounts.get(code)
        if existing is not None:
            raise ValidationError(
                "account_exists",
                f"Konto {code} finns redan ({existing.name}"
                f"{'' if existing.active else ', inaktivt'})",
            )

        account = self.accounts.create(
            code=code,
            name=name,
            account_type=parsed_type.value,
            vat_code=vat_code,
            sru_code=sru_code,
            active=active,
        )
        self.audit.log(
            entity_type="account",
            entity_id=code,
            action=AuditAction.CREATED.value,
            actor=actor,
            payload={
                "name": name,
                "account_type": parsed_type.value,
                "vat_code": vat_code,
                "sru_code": sru_code,
                "active": active,
            },
        )
        return account

    def rename_account(self, code: str, name: str, actor: str = "system") -> Account:
        """Correct an account's name, audit-logged with the old and the new.

        Only the name: vouchers refer to the code, so no posting or balance
        changes. The type, VAT code and SRU code decide where the balances
        end up in the reports and the declarations, and stay as they are.
        """
        from db.database import db

        code = code.strip()
        name = name.strip()
        if not name:
            raise ValidationError("invalid_account_name", "Kontot behöver ett namn")
        account = self.accounts.get(code)
        if account is None:
            raise ValidationError("account_not_found", f"Konto {code} finns inte")
        if account.name == name:
            return account

        with db.transaction():
            self.accounts.rename(code, name)
            self.audit.log(
                entity_type="account",
                entity_id=code,
                action=AuditAction.UPDATED.value,
                actor=actor,
                payload={"old_name": account.name, "name": name},
                _commit=False,
            )
        account.name = name
        return account

    def lock_period(self, period_id: str, actor: str = "system") -> Period:
        """Lock period: no new vouchers can be posted in it.

        Posted vouchers are immutable whether or not their period is locked
        (the SQL triggers); the lock stops *new* ones, e.g. after the VAT
        return for the month has been filed. A human can open it again
        (`unlock_period`); the agent cannot.
        """
        period = self.periods.get_period(period_id)
        if not period:
            raise ValidationError("period_not_found", "Period not found")

        PeriodValidator.validate_can_lock(period)

        from db.database import db

        with db.transaction():
            marked = self._lock_period_in_transaction(period, actor)

        self._after_periods_locked({period_id: marked}, actor)
        return self.periods.get_period(period_id)

    def lock_fiscal_year(self, fy_id: str, actor: str = "system") -> FiscalYear:
        """Lock a fiscal year and every period in it that is still open, in
        one transaction: a period with drafts stops the whole lock
        (`draft_vouchers_exist`, naming the periods), so a year is never
        left half locked."""
        fiscal_year = self.periods.get_fiscal_year(fy_id)
        if not fiscal_year:
            raise ValidationError("fiscal_year_not_found", "Fiscal year not found")

        FiscalYearValidator.validate_can_lock(fiscal_year)

        from db.database import db

        open_periods = [p for p in self.periods.list_periods(fy_id) if not p.locked]
        marked_by_period = {}
        with db.transaction():
            self.periods.lock_fiscal_year(fy_id, _commit=False)
            blocked = []
            for period in open_periods:
                try:
                    marked_by_period[period.id] = self._lock_period_in_transaction(
                        period, actor
                    )
                except ValidationError as exc:
                    if exc.code != "draft_vouchers_exist":
                        raise
                    blocked.append(f"{period.year}-{period.month:02d}")
            if blocked:
                raise ValidationError(
                    "draft_vouchers_exist",
                    f"Cannot lock fiscal year - draft vouchers exist in {', '.join(blocked)}",
                    "all vouchers must be posted or deleted before locking",
                )
            self.audit.log(
                entity_type="fiscal_year",
                entity_id=fy_id,
                action=AuditAction.LOCKED.value,
                actor=actor,
                payload={
                    "fiscal_year": f"{fiscal_year.start_date} - {fiscal_year.end_date}",
                    "periods_locked": [p.id for p in open_periods],
                },
                _commit=False,
            )

        self._after_periods_locked(marked_by_period, actor)
        return self.periods.get_fiscal_year(fy_id)

    def unlock_period(self, period_id: str, actor: str) -> Period:
        """Open a locked period again. Only a human does this -- the agent
        has no tool for it and the route refuses the agent's API key."""
        period = self.periods.get_period(period_id)
        if not period:
            raise ValidationError("period_not_found", "Period not found")

        PeriodValidator.validate_can_unlock(
            period, self.periods.get_fiscal_year(period.fiscal_year_id)
        )

        from db.database import db

        with db.transaction():
            self.periods.unlock_period(period_id, _commit=False)
            self._log_unlock(period, actor)

        return self.periods.get_period(period_id)

    def unlock_fiscal_year(self, fy_id: str, actor: str) -> FiscalYear:
        """Open a locked fiscal year again, and every period in it."""
        fiscal_year = self.periods.get_fiscal_year(fy_id)
        if not fiscal_year:
            raise ValidationError("fiscal_year_not_found", "Fiscal year not found")

        FiscalYearValidator.validate_can_unlock(fiscal_year)

        from db.database import db

        locked_periods = [p for p in self.periods.list_periods(fy_id) if p.locked]
        with db.transaction():
            self.periods.unlock_fiscal_year(fy_id, _commit=False)
            for period in locked_periods:
                self.periods.unlock_period(period.id, _commit=False)
                self._log_unlock(period, actor)
            self.audit.log(
                entity_type="fiscal_year",
                entity_id=fy_id,
                action=AuditAction.UNLOCKED.value,
                actor=actor,
                payload={
                    "fiscal_year": f"{fiscal_year.start_date} - {fiscal_year.end_date}",
                    "periods_unlocked": [p.id for p in locked_periods],
                },
                _commit=False,
            )

        return self.periods.get_fiscal_year(fy_id)

    def _log_unlock(self, period: Period, actor: str) -> None:
        self.audit.log(
            entity_type="period",
            entity_id=period.id,
            action=AuditAction.UNLOCKED.value,
            actor=actor,
            payload={
                "period": f"{period.year}-{period.month:02d}",
                "was_locked_at": (
                    period.locked_at.isoformat() if period.locked_at else None
                ),
                "was_locked_by": period.locked_by,
            },
            _commit=False,
        )

    def _lock_period_in_transaction(self, period: Period, actor: str) -> list:
        """Lock one period inside the caller's transaction and return the
        pending thread drafts it marked `period_locked`."""
        # Deferred import (AGENTS.md: service-to-service imports wait until
        # the method runs).
        from repositories.thread_draft_repo import ThreadDraftRepository
        from services.draft_service import DraftService

        # Lock first, recording who did it: the
        # write lock is then held, so the drafts read below are the ones
        # the lock applies to.
        self.periods.lock_period(period.id, actor=actor, _commit=False)

        # A pending thread proposal does not stop the lock: it is marked
        # `period_locked` instead (flode-verifikationer F16, beslut
        # 2026-09-24). Every other draft still does.
        proposals = {
            d.voucher_id for d in ThreadDraftRepository.pending_in_period(period.id)
        }
        drafts = [
            d
            for d in self.vouchers.list_for_period(period.id, status="draft")
            if d.id not in proposals
        ]
        if drafts:
            raise ValidationError(
                "draft_vouchers_exist",
                f"Cannot lock period - {len(drafts)} draft vouchers exist",
                "all vouchers must be posted or deleted before locking",
            )
        marked = DraftService.mark_period_locked(period.id)

        self.audit.log(
            entity_type="period",
            entity_id=period.id,
            action=AuditAction.LOCKED.value,
            actor=actor,
            payload={
                "period": f"{period.year}-{period.month:02d}",
                "locked_at": datetime.now().isoformat(),
                "drafts_marked": [d.voucher_id for d in marked],
            },
            _commit=False,
        )
        return marked

    def _after_periods_locked(
        self, marked_by_period: Dict[str, list], actor: str
    ) -> None:
        """After the commit: the thread's side. It must never undo the lock."""
        from services.draft_service import DraftService

        drafts_service = DraftService()
        for period_id, marked in marked_by_period.items():
            if not marked:
                continue
            try:
                drafts_service.on_period_locked(period_id, marked, actor=actor)
            except Exception:
                logger.exception("Thread posts for locked period %s failed", period_id)

    def get_trial_balance(self, period_id: str) -> Dict[str, Dict]:
        """Get trial balance (råbalans) for a period."""
        # Get all vouchers posted up to and including this period
        period = self.periods.get_period(period_id)
        if not period:
            raise ValidationError("period_not_found", "Period not found")

        # Get all periods up to and including this one in same fiscal year
        all_periods = self.periods.list_periods(period.fiscal_year_id)
        relevant_periods = [
            p.id
            for p in all_periods
            if (
                p.year < period.year
                or (p.year == period.year and p.month <= period.month)
            )
        ]

        from services.opening_balance import OpeningBalanceService

        # Opening balance first (services/opening_balance.py); a posted
        # `IB`-series voucher predates migration 033 and is not a movement.
        balances = {
            code: {"debit": max(amount, 0), "credit": max(-amount, 0)}
            for code, amount in OpeningBalanceService()
            .balances(period.fiscal_year_id)
            .items()
        }

        for period_id_item in relevant_periods:
            vouchers = self.vouchers.list_for_period(period_id_item, status="posted")

            for voucher in vouchers:
                if voucher.series == VoucherSeries.IB:
                    continue
                for row in voucher.rows:
                    if row.account_code not in balances:
                        balances[row.account_code] = {"debit": 0, "credit": 0}

                    balances[row.account_code]["debit"] += row.debit
                    balances[row.account_code]["credit"] += row.credit

        return balances

    def get_account_ledger(self, account_code: str, period_id: str) -> List[Dict]:
        """Get account ledger (huvudbok) for a specific account."""
        period = self.periods.get_period(period_id)
        if not period:
            raise ValidationError("period_not_found", "Period not found")

        # Get all periods up to and including this one
        all_periods = self.periods.list_periods(period.fiscal_year_id)
        relevant_periods = [
            p.id
            for p in all_periods
            if (
                p.year < period.year
                or (p.year == period.year and p.month <= period.month)
            )
        ]

        from services.opening_balance import OpeningBalanceService

        ledger_rows = []
        running_balance = (
            OpeningBalanceService().balances(period.fiscal_year_id).get(account_code, 0)
        )
        if running_balance:
            fiscal_year = self.periods.get_fiscal_year(period.fiscal_year_id)
            ledger_rows.append(
                {
                    "date": fiscal_year.start_date.isoformat(),
                    "voucher_series": "IB",
                    "voucher_number": "",
                    "description": "Ingående balans",
                    "debit": max(running_balance, 0),
                    "credit": max(-running_balance, 0),
                    "balance": running_balance,
                }
            )

        for period_id_item in relevant_periods:
            vouchers = self.vouchers.list_for_period(period_id_item, status="posted")

            for voucher in vouchers:
                if voucher.series == VoucherSeries.IB:
                    continue
                for row in voucher.rows:
                    if row.account_code == account_code:
                        debit = row.debit
                        credit = row.credit
                        running_balance += debit - credit

                        ledger_rows.append(
                            {
                                "date": voucher.date.isoformat(),
                                "voucher_series": voucher.series.value,
                                "voucher_number": f"{voucher.number:06d}",
                                "description": voucher.description,
                                "debit": debit,
                                "credit": credit,
                                "balance": running_balance,
                            }
                        )

        return ledger_rows

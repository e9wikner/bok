"""Payroll repositories."""

import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from db.database import db
from domain.payroll_models import Employee, EmployeeSalarySetting, PayrollRun, Payslip
from repositories.dates import req_date


def _dt(value) -> datetime:
    return datetime.fromisoformat(value) if value else datetime.now()


class EmployeeRepository:
    @staticmethod
    def create(
        name: str,
        personal_number: Optional[str] = None,
        email: Optional[str] = None,
        bank_account: Optional[str] = None,
    ) -> Employee:
        employee_id = str(uuid.uuid4())
        now = datetime.now()
        db.execute(
            """INSERT INTO employees
               (id, name, personal_number, email, bank_account, active, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 1, ?, ?)""",
            (employee_id, name, personal_number, email, bank_account, now, now),
        )
        db.commit()
        return Employee(
            employee_id, name, personal_number, email, bank_account, True, now, now
        )

    @staticmethod
    def get(employee_id: str) -> Optional[Employee]:
        row = db.execute(
            "SELECT * FROM employees WHERE id = ?", (employee_id,)
        ).fetchone()
        return EmployeeRepository._row_to_employee(row) if row else None

    @staticmethod
    def list_all(
        active_only: bool = False, search: Optional[str] = None
    ) -> List[Employee]:
        sql = "SELECT * FROM employees WHERE 1=1"
        params = []
        if active_only:
            sql += " AND active = 1"
        if search:
            sql += " AND (LOWER(name) LIKE ? OR personal_number LIKE ? OR LOWER(email) LIKE ?)"
            needle = f"%{search.lower()}%"
            params.extend([needle, f"%{search}%", needle])
        sql += " ORDER BY active DESC, name"
        return [
            EmployeeRepository._row_to_employee(row)
            for row in db.execute(sql, tuple(params)).fetchall()
        ]

    @staticmethod
    def update(
        employee_id: str,
        name: str,
        personal_number: Optional[str],
        email: Optional[str],
        bank_account: Optional[str],
        active: bool,
    ) -> Optional[Employee]:
        db.execute(
            """UPDATE employees
               SET name = ?, personal_number = ?, email = ?, bank_account = ?, active = ?, updated_at = ?
               WHERE id = ?""",
            (
                name,
                personal_number,
                email,
                bank_account,
                int(active),
                datetime.now(),
                employee_id,
            ),
        )
        db.commit()
        return EmployeeRepository.get(employee_id)

    @staticmethod
    def _row_to_employee(row) -> Employee:
        return Employee(
            id=row["id"],
            name=row["name"],
            personal_number=row["personal_number"],
            email=row["email"],
            bank_account=row["bank_account"],
            active=bool(row["active"]),
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )


class SalarySettingRepository:
    @staticmethod
    def upsert(
        employee_id: str,
        gross_monthly_salary: int,
        preliminary_tax: int,
        employer_fee_rate_bp: Optional[int],
        employer_fee_amount: Optional[int],
        payment_day: int,
        active: bool = True,
    ) -> EmployeeSalarySetting:
        existing = SalarySettingRepository.get_for_employee(employee_id)
        now = datetime.now()
        if existing:
            db.execute(
                """UPDATE employee_salary_settings
                   SET gross_monthly_salary = ?, preliminary_tax = ?, employer_fee_rate_bp = ?,
                       employer_fee_amount = ?, payment_day = ?, active = ?, updated_at = ?
                   WHERE employee_id = ?""",
                (
                    gross_monthly_salary,
                    preliminary_tax,
                    employer_fee_rate_bp,
                    employer_fee_amount,
                    payment_day,
                    int(active),
                    now,
                    employee_id,
                ),
            )
        else:
            db.execute(
                """INSERT INTO employee_salary_settings
                   (id, employee_id, gross_monthly_salary, preliminary_tax, employer_fee_rate_bp,
                    employer_fee_amount, payment_day, active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(uuid.uuid4()),
                    employee_id,
                    gross_monthly_salary,
                    preliminary_tax,
                    employer_fee_rate_bp,
                    employer_fee_amount,
                    payment_day,
                    int(active),
                    now,
                    now,
                ),
            )
        db.commit()
        setting = SalarySettingRepository.get_for_employee(employee_id)
        assert setting is not None  # written just above
        return setting

    @staticmethod
    def get_for_employee(employee_id: str) -> Optional[EmployeeSalarySetting]:
        row = db.execute(
            "SELECT * FROM employee_salary_settings WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        return SalarySettingRepository._row_to_setting(row) if row else None

    @staticmethod
    def list_active() -> List[EmployeeSalarySetting]:
        rows = db.execute("""SELECT s.* FROM employee_salary_settings s
               JOIN employees e ON e.id = s.employee_id
               WHERE s.active = 1 AND e.active = 1
               ORDER BY e.name""").fetchall()
        return [SalarySettingRepository._row_to_setting(row) for row in rows]

    @staticmethod
    def _row_to_setting(row) -> EmployeeSalarySetting:
        return EmployeeSalarySetting(
            id=row["id"],
            employee_id=row["employee_id"],
            gross_monthly_salary=row["gross_monthly_salary"],
            preliminary_tax=row["preliminary_tax"],
            employer_fee_rate_bp=row["employer_fee_rate_bp"],
            employer_fee_amount=row["employer_fee_amount"],
            payment_day=row["payment_day"],
            active=bool(row["active"]),
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )


class PayrollRunRepository:
    @staticmethod
    def create(
        year: int, month: int, payment_date: date, created_by: str = "system"
    ) -> PayrollRun:
        run_id = str(uuid.uuid4())
        now = datetime.now()
        db.execute(
            """INSERT INTO payroll_runs (id, year, month, payment_date, status, created_at, created_by)
               VALUES (?, ?, ?, ?, 'draft', ?, ?)""",
            (run_id, year, month, payment_date.isoformat(), now, created_by),
        )
        db.commit()
        return PayrollRun(run_id, year, month, payment_date, "draft", now, created_by)

    @staticmethod
    def get(run_id: str) -> Optional[PayrollRun]:
        row = db.execute(
            "SELECT * FROM payroll_runs WHERE id = ?", (run_id,)
        ).fetchone()
        return PayrollRunRepository._row_to_run(row) if row else None

    @staticmethod
    def list_all(
        date_from: Optional[date] = None, date_to: Optional[date] = None
    ) -> List[PayrollRun]:
        """Every run, newest first; with `date_from`/`date_to` (inclusive, a
        fiscal year) only runs paid out between them -- the payment date is
        the salary voucher's date, so the run lies in that voucher's year."""
        sql = "SELECT * FROM payroll_runs WHERE 1 = 1"
        params: List[Any] = []
        if date_from is not None:
            sql += " AND payment_date >= ?"
            params.append(date_from.isoformat())
        if date_to is not None:
            sql += " AND payment_date <= ?"
            params.append(date_to.isoformat())
        sql += " ORDER BY year DESC, month DESC, payment_date DESC"
        return [
            PayrollRunRepository._row_to_run(row)
            for row in db.execute(sql, tuple(params)).fetchall()
        ]

    @staticmethod
    def list_for_period(year: int, month: int) -> List[PayrollRun]:
        rows = db.execute(
            "SELECT * FROM payroll_runs WHERE year = ? AND month = ? ORDER BY payment_date DESC",
            (year, month),
        ).fetchall()
        return [PayrollRunRepository._row_to_run(row) for row in rows]

    @staticmethod
    def delete(run_id: str) -> None:
        db.execute("DELETE FROM payroll_runs WHERE id = ?", (run_id,))
        db.commit()

    @staticmethod
    def set_status(run_id: str, status: str) -> None:
        generated_at = datetime.now() if status == "generated" else None
        if generated_at:
            db.execute(
                "UPDATE payroll_runs SET status = ?, generated_at = ? WHERE id = ?",
                (status, generated_at, run_id),
            )
        else:
            db.execute(
                "UPDATE payroll_runs SET status = ? WHERE id = ?", (status, run_id)
            )
        db.commit()

    @staticmethod
    def _row_to_run(row) -> PayrollRun:
        return PayrollRun(
            id=row["id"],
            year=row["year"],
            month=row["month"],
            payment_date=req_date(row["payment_date"]),
            status=row["status"],
            created_at=_dt(row["created_at"]),
            created_by=row["created_by"],
            generated_at=(
                datetime.fromisoformat(row["generated_at"])
                if row["generated_at"]
                else None
            ),
        )


class PayslipRepository:
    @staticmethod
    def create(
        payroll_run_id: str,
        employee_id: str,
        period_year: int,
        period_month: int,
        payment_date: date,
        gross_salary: int,
        preliminary_tax: int,
        employer_fee: int,
    ) -> Payslip:
        net_salary = gross_salary - preliminary_tax
        total_employer_cost = gross_salary + employer_fee
        payslip_id = str(uuid.uuid4())
        now = datetime.now()
        db.execute(
            """INSERT INTO payslips
               (id, payroll_run_id, employee_id, period_year, period_month, payment_date,
                gross_salary, preliminary_tax, employer_fee, net_salary, total_employer_cost,
                status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'generated', ?)""",
            (
                payslip_id,
                payroll_run_id,
                employee_id,
                period_year,
                period_month,
                payment_date.isoformat(),
                gross_salary,
                preliminary_tax,
                employer_fee,
                net_salary,
                total_employer_cost,
                now,
            ),
        )
        db.commit()
        payslip = PayslipRepository.get(payslip_id)
        assert payslip is not None  # written just above
        return payslip

    @staticmethod
    def get(payslip_id: str) -> Optional[Payslip]:
        row = db.execute(
            "SELECT * FROM payslips WHERE id = ?", (payslip_id,)
        ).fetchone()
        return PayslipRepository._row_to_payslip(row) if row else None

    @staticmethod
    def get_by_voucher(voucher_id: str) -> Optional[Payslip]:
        """The payslip *voucher_id* booked, if it booked one."""
        row = db.execute(
            "SELECT * FROM payslips WHERE voucher_id = ? LIMIT 1", (voucher_id,)
        ).fetchone()
        return PayslipRepository._row_to_payslip(row) if row else None

    @staticmethod
    def list_for_run(payroll_run_id: str) -> List[Payslip]:
        rows = db.execute(
            "SELECT * FROM payslips WHERE payroll_run_id = ? ORDER BY created_at",
            (payroll_run_id,),
        ).fetchall()
        return [PayslipRepository._row_to_payslip(row) for row in rows]

    @staticmethod
    def list_paid_in(year: int, month: int) -> List[Payslip]:
        """Payslips with a payment date in *year*-*month*: the AGI's
        redovisningsperiod is the month the salary is paid."""
        prefix = f"{year:04d}-{month:02d}-"
        rows = db.execute(
            "SELECT * FROM payslips WHERE payment_date LIKE ? ORDER BY payment_date, created_at",
            (prefix + "%",),
        ).fetchall()
        return [PayslipRepository._row_to_payslip(row) for row in rows]

    @staticmethod
    def list_paid_between(start: date, end: date) -> List[Payslip]:
        """Payslips with a payment date from *start* through *end*: a fiscal
        year's, for its archive (services/year_archive.py)."""
        rows = db.execute(
            "SELECT * FROM payslips WHERE payment_date >= ? AND payment_date <= ?"
            " ORDER BY payment_date, created_at",
            (start.isoformat(), end.isoformat()),
        ).fetchall()
        return [PayslipRepository._row_to_payslip(row) for row in rows]

    @staticmethod
    def list_unbooked() -> List[Payslip]:
        rows = db.execute(
            "SELECT * FROM payslips WHERE voucher_id IS NULL ORDER BY payment_date, created_at"
        ).fetchall()
        return [PayslipRepository._row_to_payslip(row) for row in rows]

    @staticmethod
    def mark_sent(payslip_id: str) -> Optional[Payslip]:
        db.execute(
            "UPDATE payslips SET status = CASE WHEN status = 'generated' THEN 'sent' ELSE status END, pdf_sent_at = ? WHERE id = ?",
            (datetime.now(), payslip_id),
        )
        db.commit()
        return PayslipRepository.get(payslip_id)

    @staticmethod
    def link_booking(
        payslip_id: str,
        bank_transaction_id: Optional[str],
        voucher_id: str,
        _commit: bool = True,
    ) -> Optional[Payslip]:
        db.execute(
            "UPDATE payslips SET status = 'booked', bank_transaction_id = ?, voucher_id = ? WHERE id = ?",
            (bank_transaction_id, voucher_id, payslip_id),
        )
        if _commit:
            db.commit()
        return PayslipRepository.get(payslip_id)

    @staticmethod
    def store_pdf(payslip_id: str, pdf_path: str, pdf_sha256: str) -> None:
        """Record the stored PDF. Written once (migration 050's trigger)."""
        db.execute(
            "UPDATE payslips SET pdf_path = ?, pdf_sha256 = ? WHERE id = ?",
            (pdf_path, pdf_sha256, payslip_id),
        )
        db.commit()

    @staticmethod
    def set_intake_source(payslip_id: str, intake_source_id: str) -> None:
        """The intake source the stored PDF became, inside the caller's
        transaction. Written once (migration 050's trigger)."""
        db.execute(
            "UPDATE payslips SET intake_source_id = ? WHERE id = ?",
            (intake_source_id, payslip_id),
        )

    @staticmethod
    def _row_to_payslip(row) -> Payslip:
        employee = EmployeeRepository.get(row["employee_id"])
        return Payslip(
            id=row["id"],
            payroll_run_id=row["payroll_run_id"],
            employee_id=row["employee_id"],
            period_year=row["period_year"],
            period_month=row["period_month"],
            payment_date=req_date(row["payment_date"]),
            gross_salary=row["gross_salary"],
            preliminary_tax=row["preliminary_tax"],
            employer_fee=row["employer_fee"],
            net_salary=row["net_salary"],
            total_employer_cost=row["total_employer_cost"],
            status=row["status"],
            pdf_sent_at=(
                datetime.fromisoformat(row["pdf_sent_at"])
                if row["pdf_sent_at"]
                else None
            ),
            bank_transaction_id=row["bank_transaction_id"],
            voucher_id=row["voucher_id"],
            created_at=_dt(row["created_at"]),
            employee=employee,
            pdf_path=row["pdf_path"],
            pdf_sha256=row["pdf_sha256"],
            intake_source_id=row["intake_source_id"],
        )


class AgiBookingRepository:
    """`payroll_agi_bookings`: append-only (migration 037)."""

    @staticmethod
    def create(
        year: int,
        month: int,
        kind: str,
        voucher_id: str,
        created_by: str,
        _commit: bool = True,
    ) -> str:
        booking_id = str(uuid.uuid4())
        db.execute(
            """INSERT INTO payroll_agi_bookings
               (id, year, month, kind, voucher_id, created_at, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (booking_id, year, month, kind, voucher_id, datetime.now(), created_by),
        )
        if _commit:
            db.commit()
        return booking_id

    @staticmethod
    def get_by_voucher(voucher_id: str) -> Optional[Dict[str, Any]]:
        """`{year, month, kinds}` of the AGI parts *voucher_id* booked, if
        any: both when they were booked together, one for a voucher booked
        alone (a part booked again after a reversal, or an older booking)."""
        rows = db.execute(
            "SELECT year, month, kind FROM payroll_agi_bookings WHERE voucher_id = ? "
            "ORDER BY created_at ASC",
            (voucher_id,),
        ).fetchall()
        if not rows:
            return None
        return {
            "year": rows[0]["year"],
            "month": rows[0]["month"],
            "kinds": [row["kind"] for row in rows],
        }

    @staticmethod
    def current_voucher_ids(year: int, month: int) -> Dict[str, str]:
        """kind -> the voucher booking that part of *year*-*month*'s AGI,
        for each part whose booking has not been reversed by a posted
        correction."""
        rows = db.execute(
            """
            SELECT b.kind, b.voucher_id
            FROM payroll_agi_bookings b
            WHERE b.year = ? AND b.month = ?
              AND NOT EXISTS (
                  SELECT 1 FROM vouchers c
                  WHERE c.correction_of = b.voucher_id AND c.status = 'posted'
              )
            ORDER BY b.created_at ASC
            """,
            (year, month),
        ).fetchall()
        return {row["kind"]: row["voucher_id"] for row in rows}


class PayrollAutoBookingRepository:
    """`payroll_auto_booking_settings`: append-only (migration 054). The
    current choice is the newest row; no row means off."""

    @staticmethod
    def current() -> Optional[Dict[str, Any]]:
        row = db.execute(
            "SELECT id, enabled, set_by, created_at "
            "FROM payroll_auto_booking_settings "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "enabled": bool(row["enabled"]),
            "set_by": row["set_by"],
            "created_at": _dt(row["created_at"]),
        }

    @staticmethod
    def record(enabled: bool, set_by: str, _commit: bool = True) -> str:
        setting_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO payroll_auto_booking_settings "
            "(id, enabled, set_by, created_at) VALUES (?, ?, ?, ?)",
            (setting_id, 1 if enabled else 0, set_by, datetime.now()),
        )
        if _commit:
            db.commit()
        return setting_id

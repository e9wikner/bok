"""Reports endpoints (income statement, balance sheet, trial balance)"""

from datetime import date as date_type
from typing import Optional

from fastapi import APIRouter, Query

from repositories.account_repo import AccountRepository
from repositories.period_repo import PeriodRepository
from services.reports import (
    ReportService,
    filter_posted_vouchers,
    parse_voucher_date,
    period_label,
)

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])

MONTH_LABELS = {
    1: "Januari",
    2: "Februari",
    3: "Mars",
    4: "April",
    5: "Maj",
    6: "Juni",
    7: "Juli",
    8: "Augusti",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "December",
}


def _ören_to_kr(amount: int) -> float:
    """Convert ören to kronor."""
    return round(amount / 100, 2)


@router.get("/options")
async def get_report_options():
    """Return fiscal years and month options used by report views and agents."""
    fiscal_years = PeriodRepository.list_fiscal_years()
    years = []
    for fy in fiscal_years:
        start_year = fy.start_date.year
        end_year = fy.end_date.year
        if start_year not in years:
            years.append(start_year)
        if end_year not in years:
            years.append(end_year)
    if not years:
        years.append(date_type.today().year)

    return {
        "years": sorted(years, reverse=True),
        "months": [{"value": 0, "label": "Hela året"}]
        + [{"value": month, "label": label} for month, label in MONTH_LABELS.items()],
        "fiscal_years": [
            {
                "id": fy.id,
                "start_date": fy.start_date,
                "end_date": fy.end_date,
                "start_year": fy.start_date.year,
                "end_year": fy.end_date.year,
            }
            for fy in fiscal_years
        ],
    }


@router.get("/income-statement")
async def get_income_statement(
    fiscal_year_id: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
):
    """Get income statement (resultaträkning) for a specific period.

    Revenue (intäkter) = credit - debit on accounts 3000-3999
    Costs (kostnader) = debit - credit on accounts 4000-7999
    Profit = revenue - costs

    All amounts returned in ören (divide by 100 for kronor).
    """
    return ReportService().income_statement(
        fiscal_year_id=fiscal_year_id, year=year, month=month
    )


@router.get("/balance-sheet")
async def get_balance_sheet(
    fiscal_year_id: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    as_of_date: Optional[str] = Query(None),
):
    """Get balance sheet (balansräkning) with 3 columns: IB, Förändring, UB.

    Assets (tillgångar) = debit - credit on accounts 1000-1999
    Liabilities (skulder) = credit - debit on accounts 2000-2999
    Equity (eget kapital) = subset of 2000-2999

    All amounts in ören.
    """
    return ReportService().balance_sheet(
        fiscal_year_id=fiscal_year_id, year=year, as_of_date=as_of_date
    )


def _ledger_opening(
    account_code: str,
    fiscal_year_id: Optional[str],
    year: Optional[int],
    month: Optional[int],
) -> int:
    """The account's position (öre, debit positive) when the ledger's period
    starts. IB is not a voucher, so it comes from OpeningBalanceService.

    A fiscal year starts at its IB (0 for a result account); a month in it
    adds the year's movements before the month. A calendar year starts at
    the position on 1 January. Without a period, the first fiscal year's IB.
    """
    from services.opening_balance import OpeningBalanceService, is_balance_account

    service = OpeningBalanceService()
    if fiscal_year_id:
        fiscal_year = PeriodRepository.get_fiscal_year(fiscal_year_id)
        if fiscal_year is None:
            return 0
        opening = service.balances(fiscal_year.id).get(account_code, 0)
        if month:
            starts = [
                date_type(y, month, 1)
                for y in range(
                    fiscal_year.start_date.year, fiscal_year.end_date.year + 1
                )
                if fiscal_year.start_date
                <= date_type(y, month, 1)
                <= fiscal_year.end_date
            ]
            if starts:
                opening += service.repo.movements(fiscal_year.id, before=starts[0]).get(
                    account_code, 0
                )
        return opening
    if not is_balance_account(account_code):
        return 0
    if year:
        return service.position_at(date_type(year, month or 1, 1)).get(account_code, 0)
    fiscal_years = PeriodRepository.list_fiscal_years()
    if not fiscal_years:
        return 0
    first = min(fiscal_years, key=lambda fy: fy.start_date)
    return service.balances(first.id).get(account_code, 0)


@router.get("/general-ledger/{account_code}")
async def get_general_ledger(
    account_code: str,
    fiscal_year_id: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
):
    """Get general ledger (huvudbok) for a specific account.

    Returns all transactions for the account with running balance. The
    balance starts at `opening_balance`, the account's position when the
    period starts (debit positive), so `closing_balance` of a balance
    account is the balance sheet's.
    """
    vouchers = filter_posted_vouchers(
        fiscal_year_id=fiscal_year_id, year=year, month=month
    )

    # Sort by date
    vouchers.sort(key=lambda v: parse_voucher_date(v))

    # Look up account info
    all_accounts = AccountRepository.get_all_as_dict()
    account = all_accounts.get(account_code)
    account_name = account.name if account else account_code

    opening_balance = _ledger_opening(account_code, fiscal_year_id, year, month)

    # A corrected voucher and its correction read as a pair, as in the
    # voucher list: the client strikes out what the correction removed.
    from services.correction_view import correction_summaries

    corrections = correction_summaries(vouchers, all_accounts)

    # Collect transactions for this account
    transactions = []
    running_balance = opening_balance

    for voucher in vouchers:
        for row in voucher.rows:
            if row.account_code == account_code:
                debit = row.debit or 0
                credit = row.credit or 0
                running_balance += debit - credit

                transactions.append(
                    {
                        "date": parse_voucher_date(voucher).isoformat(),
                        "voucher_id": voucher.id,
                        "voucher_number": f"{voucher.series.value}{voucher.number}",
                        "series": voucher.series.value,
                        "number": voucher.number,
                        "description": row.description or voucher.description,
                        # The row's own text is often the bank's ("Kortbetalning
                        # Visa"); what the transaction was is the voucher's.
                        "voucher_description": voucher.description,
                        "row_description": row.description,
                        "debit": debit,
                        "credit": credit,
                        "balance": running_balance,
                        "correction": corrections.get(voucher.id),
                    }
                )

    total_debit = sum(t["debit"] for t in transactions)
    total_credit = sum(t["credit"] for t in transactions)

    return {
        "account_code": account_code,
        "account_name": account_name,
        "transactions": transactions,
        "opening_balance": opening_balance,
        "total_debit": total_debit,
        "total_credit": total_credit,
        "closing_balance": running_balance,
        "transaction_count": len(transactions),
        "period": period_label(year, month, fiscal_year_id),
    }

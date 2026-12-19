"""Resultat- och balansräkning (öre), read by `/api/v1/reports/*` and by
the agent's read tools (`las_resultatrakning`, `las_balansrakning`).

Moved here from `api/routes/reports.py` unchanged, so the HTTP answer and
the tool answer are the same figures. Read-only.
"""

from datetime import date as date_type
from datetime import datetime
from typing import Optional

from repositories.account_repo import AccountRepository
from repositories.period_repo import PeriodRepository
from repositories.voucher_repo import VoucherRepository


def parse_voucher_date(v) -> date_type:
    """Safely extract a date object from a voucher's date field."""
    d = v.date
    if isinstance(d, str):
        return date_type.fromisoformat(d)
    if isinstance(d, datetime):
        return d.date()
    return d  # already a date


def period_label(
    year: Optional[int], month: Optional[int], fiscal_year_id: Optional[str]
) -> str:
    if fiscal_year_id:
        fy = PeriodRepository.get_fiscal_year(fiscal_year_id)
        if fy:
            label = f"{fy.start_date.isoformat()} - {fy.end_date.isoformat()}"
            return f"{label}, månad {month:02d}" if month else label
        return fiscal_year_id
    return f"{year}-{month:02d}" if year and month else str(year) if year else "all"


def filter_posted_vouchers(
    fiscal_year_id: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    # A posted `IB`-series voucher predates migration 033: opening state,
    # not a movement (services/opening_balance.py). The year is filtered in
    # SQL, so a report reads its own year, not the whole ledger.
    vouchers, _ = VoucherRepository.list_all(
        status="posted", fiscal_year_id=fiscal_year_id or None, exclude_series=["IB"]
    )
    if not fiscal_year_id and year:
        vouchers = [v for v in vouchers if parse_voucher_date(v).year == year]
    if month:
        vouchers = [v for v in vouchers if parse_voucher_date(v).month == month]
    return vouchers


class ReportService:
    def income_statement(
        self,
        fiscal_year_id: Optional[str] = None,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> dict:
        """Get income statement (resultaträkning) for a specific period.

        Revenue (intäkter) = credit - debit on accounts 3000-3999
        Costs (kostnader) = debit - credit on accounts 4000-7999
        Profit = revenue - costs

        All amounts returned in ören (divide by 100 for kronor).
        """
        vouchers = filter_posted_vouchers(
            fiscal_year_id=fiscal_year_id, year=year, month=month
        )

        revenue = 0  # Intäkter (3000-3999) - normally credited
        costs = 0  # Kostnader (4000-7999) - normally debited
        financial = 0  # Finansiella poster (8000-8999)

        revenue_details: dict[str, int] = {}  # Per-account breakdown
        cost_details: dict[str, int] = {}
        financial_details: dict[str, int] = {}

        for voucher in vouchers:
            for row in voucher.rows:
                account = int(row.account_code) if row.account_code.isdigit() else 0
                debit = row.debit or 0
                credit = row.credit or 0

                if 3000 <= account <= 3999:
                    # Revenue: credit increases, debit decreases
                    amount = credit - debit
                    revenue += amount
                    key = row.account_code
                    revenue_details[key] = revenue_details.get(key, 0) + amount

                elif 4000 <= account <= 7999:
                    # Costs: debit increases, credit decreases
                    amount = debit - credit
                    costs += amount
                    key = row.account_code
                    cost_details[key] = cost_details.get(key, 0) + amount

                elif 8000 <= account <= 8999:
                    # Financial items
                    amount = debit - credit  # expenses positive, income negative
                    financial += amount
                    key = row.account_code
                    financial_details[key] = financial_details.get(key, 0) + amount

        # Look up account names
        all_accounts = AccountRepository.get_all_as_dict()

        def _format_details(details):
            return [
                {
                    "code": code,
                    "name": all_accounts[code].name if code in all_accounts else code,
                    "amount": amount,
                }
                for code, amount in sorted(details.items())
                if amount != 0
            ]

        operating_profit = revenue - costs
        profit_before_tax = operating_profit - financial

        return {
            "revenue": revenue,
            "costs": costs,
            "financial": financial,
            "operating_profit": operating_profit,
            "profit": profit_before_tax,
            "revenue_details": _format_details(revenue_details),
            "cost_details": _format_details(cost_details),
            "financial_details": _format_details(financial_details),
            "period": period_label(year, month, fiscal_year_id),
            "voucher_count": len(vouchers),
        }

    def balance_sheet(
        self,
        fiscal_year_id: Optional[str] = None,
        year: Optional[int] = None,
        as_of_date: Optional[str] = None,
    ) -> dict:
        """Get balance sheet (balansräkning) with 3 columns: IB, Förändring, UB.

        Assets (tillgångar) = debit - credit on accounts 1000-1999
        Liabilities (skulder) = credit - debit on accounts 2000-2999
        Equity (eget kapital) = subset of 2000-2999

        Returns data in 3 columns:
        - opening_balance (IB): Balance at start of year
        - change: Sum of year's transactions
        - closing_balance (UB): IB + change

        All amounts in ören.
        """
        target_year = year
        fiscal_year = (
            PeriodRepository.get_fiscal_year(fiscal_year_id) if fiscal_year_id else None
        )
        # The year in SQL; the loop below still sorts out IB and the year.
        vouchers, _ = VoucherRepository.list_all(
            status="posted",
            fiscal_year_id=fiscal_year.id if fiscal_year else None,
            exclude_series=["IB"],
        )
        if as_of_date and not year:
            target_year = date_type.fromisoformat(as_of_date).year

        from services.opening_balance import (
            SOURCE_DERIVED,
            SOURCE_NONE,
            OpeningBalanceService,
        )

        # A posted `IB`-series voucher predates migration 033: opening state,
        # never a movement. The opening balance comes from OpeningBalanceService.
        opening_service = OpeningBalanceService()
        regular_vouchers = []
        for voucher in vouchers:
            if voucher.series.value == "IB":
                continue
            voucher_date = parse_voucher_date(voucher)
            if fiscal_year:
                if voucher.fiscal_year_id == fiscal_year.id:
                    regular_vouchers.append(voucher)
            elif target_year is None or voucher_date.year == target_year:
                regular_vouchers.append(voucher)

        if fiscal_year:
            opening = opening_service.get(fiscal_year.id)
            opening_net = opening.balances
            opening_source = opening.source
        elif target_year is not None:
            opening_net = opening_service.position_at(date_type(target_year, 1, 1))
            opening_source = SOURCE_DERIVED if opening_net else SOURCE_NONE
        else:
            # All posted vouchers: opening is the first fiscal year's stated IB.
            fiscal_years = PeriodRepository.list_fiscal_years()
            opening_net, opening_source = {}, SOURCE_NONE
            if fiscal_years:
                first = min(fiscal_years, key=lambda fy: fy.start_date)
                opening = opening_service.get(first.id)
                opening_net, opening_source = opening.balances, opening.source

        all_accounts = AccountRepository.get_all_as_dict()

        opening_balances = {
            code: {"debit": max(amount, 0), "credit": max(-amount, 0)}
            for code, amount in opening_net.items()
        }

        # Calculate changes from regular vouchers
        change_balances = {}
        for voucher in regular_vouchers:
            for row in voucher.rows:
                code = row.account_code
                if code not in change_balances:
                    change_balances[code] = {"debit": 0, "credit": 0}
                change_balances[code]["debit"] += row.debit or 0
                change_balances[code]["credit"] += row.credit or 0

        # Helper functions
        def _get_net(balances, code, is_liability=False):
            """Get net balance for an account."""
            if code not in balances:
                return 0
            bal = balances[code]
            net = bal["debit"] - bal["credit"]
            return -net if is_liability else net

        def _calc_category(balances, ranges, is_liability=False):
            """Calculate total for a category range."""
            total = 0
            for code, bal in balances.items():
                try:
                    num = int(code)
                    for min_r, max_r in ranges:
                        if min_r <= num <= max_r:
                            net = bal["debit"] - bal["credit"]
                            total += -net if is_liability else net
                            break
                except ValueError:
                    continue
            return total

        # Category ranges
        asset_ranges = [
            (1000, 1199),
            (1200, 1299),
            (1300, 1399),
            (1400, 1599),
            (1600, 1899),
            (1900, 1999),
        ]
        liability_ranges = [(2000, 2299), (2300, 2399), (2400, 2999)]
        # BAS: 10xx-13xx are fixed assets (13xx financial ones), 14xx-15xx
        # inventory and receivables, 16xx-18xx other current assets, 19xx cash.
        # 20xx-22xx equity, untaxed reserves and provisions, 23xx long-term
        # liabilities, 24xx-29xx current liabilities.
        fixed_ranges = [(1000, 1399)]
        current_ranges = [(1600, 1899)]
        long_term_ranges = [(2300, 2399)]
        current_liab_ranges = [(2400, 2999)]

        # Calculate totals
        opening_assets = _calc_category(opening_balances, asset_ranges, False)
        opening_liabilities = _calc_category(opening_balances, liability_ranges, True)
        change_assets = _calc_category(change_balances, asset_ranges, False)
        change_liabilities = _calc_category(change_balances, liability_ranges, True)
        closing_assets = opening_assets + change_assets
        closing_liabilities = opening_liabilities + change_liabilities
        # Until the result is booked to 2099 it sits in the result accounts
        # (3000-8999), and class 2 alone falls short of the assets by exactly
        # that. Once 8999 is booked against 2099 the movement here nets to 0.
        unbooked_result = _calc_category(change_balances, [(3000, 8999)], True)

        # Build account details with 3 columns
        all_codes = set(opening_balances.keys()) | set(change_balances.keys())

        def _build_details(codes, ranges, is_liability=False):
            """Build account details with opening, change, and closing balances."""
            details = []
            for code in sorted(codes):
                try:
                    num = int(code)
                    if not any(min_r <= num <= max_r for min_r, max_r in ranges):
                        continue
                except ValueError:
                    continue

                opening = _get_net(opening_balances, code, is_liability)
                change = _get_net(change_balances, code, is_liability)
                closing = opening + change

                if opening != 0 or change != 0 or closing != 0:
                    acct = all_accounts.get(code)
                    details.append(
                        {
                            "code": code,
                            "name": acct.name if acct else code,
                            "opening_balance": opening,
                            "change": change,
                            "closing_balance": closing,
                        }
                    )
            return details

        # Calculate sub-categories for assets
        opening_current_assets = _calc_category(opening_balances, current_ranges, False)
        opening_receivables = _calc_category(opening_balances, [(1400, 1599)], False)
        opening_fixed_assets = _calc_category(opening_balances, fixed_ranges, False)
        opening_bank = _calc_category(opening_balances, [(1900, 1999)], False)

        change_current_assets = _calc_category(change_balances, current_ranges, False)
        change_receivables = _calc_category(change_balances, [(1400, 1599)], False)
        change_fixed_assets = _calc_category(change_balances, fixed_ranges, False)
        change_bank = _calc_category(change_balances, [(1900, 1999)], False)

        # Calculate sub-categories for liabilities/equity
        opening_equity = _calc_category(opening_balances, [(2000, 2299)], True)
        opening_long_term = _calc_category(opening_balances, long_term_ranges, True)
        opening_current_liab = _calc_category(
            opening_balances, current_liab_ranges, True
        )

        change_equity = _calc_category(change_balances, [(2000, 2299)], True)
        change_long_term = _calc_category(change_balances, long_term_ranges, True)
        change_current_liab = _calc_category(change_balances, current_liab_ranges, True)

        return {
            # Summary totals with 3 columns
            "opening_assets": opening_assets,
            "opening_equity_liabilities": opening_liabilities,
            "change_assets": change_assets,
            "change_equity_liabilities": change_liabilities,
            "closing_assets": closing_assets,
            "closing_equity_liabilities": closing_liabilities,
            # Class 2 only; the result not yet booked to 2099 is apart.
            "unbooked_result": unbooked_result,
            "balanced": abs(closing_assets - closing_liabilities - unbooked_result)
            < 100,
            "period": as_of_date or period_label(year, None, fiscal_year_id),
            # "stated" (the first year's, entered or imported), "derived" (from
            # the previous year) or "none".
            "opening_balance_source": opening_source,
            # Deprecated: read by the old reports page. True when there is any IB.
            "has_ib_vouchers": opening_source != SOURCE_NONE,
            # Asset categories with 3 columns
            "opening_current_assets": opening_current_assets,
            "opening_receivables": opening_receivables,
            "opening_fixed_assets": opening_fixed_assets,
            "opening_bank_and_cash": opening_bank,
            "change_current_assets": change_current_assets,
            "change_receivables": change_receivables,
            "change_fixed_assets": change_fixed_assets,
            "change_bank_and_cash": change_bank,
            "closing_current_assets": opening_current_assets + change_current_assets,
            "closing_receivables": opening_receivables + change_receivables,
            "closing_fixed_assets": opening_fixed_assets + change_fixed_assets,
            "closing_bank_and_cash": opening_bank + change_bank,
            # Liability/equity categories with 3 columns
            "opening_equity": opening_equity,
            "opening_long_term_liabilities": opening_long_term,
            "opening_current_liabilities": opening_current_liab,
            "change_equity": change_equity,
            "change_long_term_liabilities": change_long_term,
            "change_current_liabilities": change_current_liab,
            "closing_equity": opening_equity + change_equity,
            "closing_long_term_liabilities": opening_long_term + change_long_term,
            "closing_current_liabilities": opening_current_liab + change_current_liab,
            # Per-account details with 3 columns
            "fixed_assets_details": _build_details(all_codes, fixed_ranges, False),
            "receivables_details": _build_details(all_codes, [(1400, 1599)], False),
            "bank_and_cash_details": _build_details(all_codes, [(1900, 1999)], False),
            "current_assets_details": _build_details(all_codes, current_ranges, False),
            "equity_details": _build_details(all_codes, [(2000, 2299)], True),
            "long_term_liabilities_details": _build_details(
                all_codes, long_term_ranges, True
            ),
            "current_liabilities_details": _build_details(
                all_codes, current_liab_ranges, True
            ),
            # Backward compatibility
            "total_assets": closing_assets,
            "total_equity_liabilities": closing_liabilities,
            "current_assets": opening_current_assets + change_current_assets,
            "fixed_assets": opening_fixed_assets + change_fixed_assets,
            "receivables": opening_receivables + change_receivables,
            "bank_and_cash": opening_bank + change_bank,
            "equity": opening_equity + change_equity,
            "long_term_liabilities": opening_long_term + change_long_term,
            "current_liabilities": opening_current_liab + change_current_liab,
        }

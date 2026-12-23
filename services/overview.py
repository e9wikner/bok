"""Översikt — the counters behind the three page tabs.

One read, all three pages. The server decides what is waiting and writes the
meta line; the client formats and counts nothing (datakontraktet regel 1 och 2).

Read-only by construction: nothing here writes, locks or persists, unlike
POST /compliance/check which saves the issues it finds.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from repositories.company_info_repo import CompanyInfoRepository
from repositories.invoice_repo import InvoiceRepository
from repositories.payroll_repo import PayrollRunRepository
from repositories.period_repo import PeriodRepository
from repositories.voucher_repo import VoucherRepository

# The three pages of the information architecture, in the order the design
# draws them. A list, not a mapping: the order is the design's to decide.
PAGE_TITLES = [
    ("bocker", "Bokföring"),
    ("betala", "Fakturor och löner"),
    ("bokslut", "Bokslut"),
]

# Payroll runs that have not been booked yet.
_PAYROLL_UNBOOKED = ("draft", "generated")

# The intake statuses that used to be summed here live on as
# `_INTAKE_OPEN_STATUSES` in `services/decision_service.py`, which owns the
# union `open_decisions` is counted from now.


@dataclass
class PageCounters:
    """The same counters on every page, so a counter can move home."""

    open_decisions: int = 0
    overdue_invoices: int = 0
    payroll_waiting: int = 0
    missing_attachments: int = 0
    # Bokslut: the year-end checks still to do (`_closing_checks`).
    closing_checks: int = 0

    def as_dict(self) -> Dict[str, int]:
        return {
            "open_decisions": self.open_decisions,
            "overdue_invoices": self.overdue_invoices,
            "payroll_waiting": self.payroll_waiting,
            "missing_attachments": self.missing_attachments,
            "closing_checks": self.closing_checks,
        }

    def any_waiting(self) -> bool:
        return any(value != 0 for value in self.as_dict().values())


@dataclass
class OverviewPage:
    key: str
    title: str
    waiting: bool
    meta: str
    counters: Dict[str, int] = field(default_factory=dict)


@dataclass
class FiscalYearSummary:
    id: str
    label: str
    start: str
    end: str


@dataclass
class PeriodStateSummary:
    current_period_id: str
    label: str
    locked: bool


@dataclass
class ViewWaiting:
    """What waits on the human in one view, in the counted year."""

    key: str
    waiting: int


@dataclass
class ClosingView:
    """The year-end checks left to do in one Bokslut view, and what they say.

    Shown under that view, not under the page: the human goes to the view
    where the thing is done."""

    key: str
    waiting: int
    meta: str


@dataclass
class OtherYearWaiting:
    """Another fiscal year where something waits on the human."""

    id: str
    label: str
    waiting: int
    meta: str


@dataclass
class Overview:
    fiscal_year: Optional[FiscalYearSummary]
    period_state: Optional[PeriodStateSummary]
    pages: List[OverviewPage]
    # The year the counters are for: the asked one, else `fiscal_year`.
    counted_fiscal_year_id: Optional[str] = None
    views: List[ViewWaiting] = field(default_factory=list)
    other_years: List[OtherYearWaiting] = field(default_factory=list)
    closing_views: List[ClosingView] = field(default_factory=list)
    # The company's name as saved in Företaget; None until it is.
    company_name: Optional[str] = None


class OverviewService:
    """Aggregates the page counters. Reads only."""

    def get_overview(
        self, today: Optional[date] = None, fiscal_year_id: Optional[str] = None
    ) -> Overview:
        """The counters are for one fiscal year: `fiscal_year_id`, else the
        current one (`fiscal_year`). What waits in another year is not in
        the pages' numbers -- it is listed in `other_years`, so the human
        sees where it is instead of a count that the views of the year on
        screen cannot show.

        `fiscal_year` and `period_state` stay the current year's whatever
        year is counted: they are what the header calls "now".
        """
        today = today or date.today()

        fiscal_year = self._current_fiscal_year(today)
        period = self._current_period(fiscal_year, today) if fiscal_year else None
        counted = fiscal_year
        if fiscal_year_id is not None:
            counted = PeriodRepository.get_fiscal_year(fiscal_year_id)
            if counted is None:
                raise ValueError(f"unknown fiscal year: {fiscal_year_id!r}")

        views = self._views_waiting(counted)
        closing = self._closing_checks(today, counted)
        per_page = {
            key: sum(v.waiting for v in views if v.key.startswith(f"{key}."))
            for key, _ in PAGE_TITLES
        }
        counters = {
            "bocker": PageCounters(
                open_decisions=per_page["bocker"],
                missing_attachments=VoucherRepository.count_missing_attachments(
                    fiscal_year_id=counted.id if counted else None
                ),
            ),
            "betala": PageCounters(
                open_decisions=per_page["betala"],
                overdue_invoices=self._count_overdue_invoices(today, counted),
                payroll_waiting=self._count_payroll_waiting(counted),
            ),
            "bokslut": PageCounters(
                open_decisions=per_page["bokslut"],
                closing_checks=len(closing),
            ),
        }

        return Overview(
            fiscal_year=self._fiscal_year_payload(fiscal_year),
            period_state=self._period_payload(period),
            pages=[self._page(key, title, counters[key]) for key, title in PAGE_TITLES],
            counted_fiscal_year_id=counted.id if counted else None,
            views=views,
            other_years=self._other_years(counted),
            closing_views=self._closing_views(closing),
            company_name=CompanyInfoRepository.get_all().get("name"),
        )

    # -- counters ---------------------------------------------------------

    def _views_waiting(self, fiscal_year) -> List[ViewWaiting]:
        """`DecisionService.count_waiting` per view, in the year: open
        decisions plus pending proposals, each thing once.
        A page's `open_decisions` is
        the sum of its views, so the number by the page and the numbers by
        its tabs always add up. Without any fiscal year, every year.

        Deferred import, per AGENTS.md's service-to-service rule.
        """
        from domain.types import ThreadViewKey
        from services.decision_service import DecisionService

        service = DecisionService()
        return [
            ViewWaiting(
                key=key.value,
                waiting=service.count_waiting(key.value, fiscal_year=fiscal_year),
            )
            for key in ThreadViewKey
        ]

    def _other_years(self, counted) -> List[OtherYearWaiting]:
        """Every other fiscal year where something waits on the human,
        newest first."""
        from services.decision_service import DecisionService

        if counted is None:
            return []
        service = DecisionService()
        out = []
        for fiscal_year in PeriodRepository.list_fiscal_years():
            if fiscal_year.id == counted.id:
                continue
            waiting = service.count_waiting(fiscal_year=fiscal_year)
            if waiting:
                out.append(
                    OtherYearWaiting(
                        id=fiscal_year.id,
                        label=self._label(fiscal_year),
                        waiting=waiting,
                        meta=f"{waiting} väntar på dig",
                    )
                )
        return out

    def _count_overdue_invoices(self, today: date, fiscal_year=None) -> int:
        """Same predicate as the invoice list summary — see
        Invoice.counts_as_overdue. Only invoices dated in `fiscal_year`."""
        return sum(
            1
            for invoice in InvoiceRepository.list_all()
            if invoice.counts_as_overdue(today)
            and (
                fiscal_year is None
                or fiscal_year.start_date
                <= invoice.invoice_date
                <= fiscal_year.end_date
            )
        )

    def _count_payroll_waiting(self, fiscal_year=None) -> int:
        """Approximation until lönens fyra spår exist (out of scope, ANALYS §2).

        "Not booked yet" is true but coarser than the four tracks the design
        asks for (payment file, AGI, payslips, booking).
        """
        return sum(
            1
            for run in PayrollRunRepository.list_all()
            if run.status in _PAYROLL_UNBOOKED
            and (
                fiscal_year is None
                or fiscal_year.start_date
                <= date(run.year, run.month, 1)
                <= fiscal_year.end_date
            )
        )

    def _closing_checks(self, today: date, fiscal_year) -> List[Dict[str, str]]:
        """What is left of the year-end closing, once there is one to do.

        A year that has ended and is not locked: its errors and warnings
        (`BokslutService.overview`), the same list Bokslut's Översikt shows.
        During the year most of those are expected (the result is not booked
        yet), so only last year's undisposed result counts -- the årsstämma
        decides it in the first half of the year. A locked year has none.
        """
        from services.bokslut import BokslutService

        if fiscal_year is None or getattr(fiscal_year, "locked", False):
            return []
        service = BokslutService()
        if today <= fiscal_year.end_date:
            checks = service.disposition_checks(fiscal_year.id)
        else:
            checks = service.overview(fiscal_year.id)["kontroller"]
        return [k for k in checks if k["niva"] in ("fel", "varning")]

    @staticmethod
    def _closing_views(checks: List[Dict[str, str]]) -> List[ClosingView]:
        """The checks grouped by the view they belong to (`BokslutService`'s
        `del`), in the order they first appear. One check is named by its
        title; several are counted."""
        by_view: Dict[str, List[Dict[str, str]]] = {}
        for k in checks:
            by_view.setdefault(k["del"], []).append(k)
        out = []
        for key, items in by_view.items():
            if len(items) == 1:
                meta = items[0]["titel"]
            else:
                meta = f"{len(items)} att åtgärda"
            out.append(ClosingView(key=key, waiting=len(items), meta=meta))
        return out

    # -- period ------------------------------------------------------------

    def _current_fiscal_year(self, today: date):
        fiscal_years = PeriodRepository.list_fiscal_years()
        for fiscal_year in fiscal_years:
            if fiscal_year.start_date <= today <= fiscal_year.end_date:
                return fiscal_year
        # list_fiscal_years is newest first; fall back to the latest one.
        return fiscal_years[0] if fiscal_years else None

    def _current_period(self, fiscal_year, today: date):
        period = PeriodRepository.get_period_by_date(fiscal_year.id, today)
        if period:
            return period
        periods = PeriodRepository.list_periods(fiscal_year.id)
        return periods[-1] if periods else None

    def _fiscal_year_payload(self, fiscal_year) -> Optional[FiscalYearSummary]:
        if not fiscal_year:
            return None
        return FiscalYearSummary(
            id=fiscal_year.id,
            label=self._label(fiscal_year),
            start=fiscal_year.start_date.isoformat(),
            end=fiscal_year.end_date.isoformat(),
        )

    @staticmethod
    def _label(fiscal_year) -> str:
        start, end = fiscal_year.start_date, fiscal_year.end_date
        return str(start.year) if start.year == end.year else f"{start.year}/{end.year}"

    def _period_payload(self, period) -> Optional[PeriodStateSummary]:
        if not period:
            return None
        return PeriodStateSummary(
            current_period_id=period.id,
            label=f"{period.year}-{period.month:02d}",
            locked=period.locked,
        )

    # -- presentation ------------------------------------------------------

    def _page(self, key: str, title: str, counters: PageCounters) -> OverviewPage:
        return OverviewPage(
            key=key,
            title=title,
            waiting=counters.any_waiting(),
            meta=self._meta(counters),
            counters=counters.as_dict(),
        )

    def _meta(self, counters: PageCounters) -> str:
        """The server's wording, in Swedish. The client only renders it."""
        parts = []
        if counters.open_decisions:
            parts.append(f"{counters.open_decisions} väntar på dig")
        if counters.overdue_invoices:
            parts.append(
                f"{counters.overdue_invoices} förfallen faktura"
                if counters.overdue_invoices == 1
                else f"{counters.overdue_invoices} förfallna fakturor"
            )
        if counters.payroll_waiting:
            parts.append(
                f"{counters.payroll_waiting} lönekörning väntar"
                if counters.payroll_waiting == 1
                else f"{counters.payroll_waiting} lönekörningar väntar"
            )
        if counters.missing_attachments:
            parts.append(f"{counters.missing_attachments} saknar underlag")
        if counters.closing_checks:
            parts.append(f"{counters.closing_checks} att åtgärda i bokslutet")

        return " · ".join(parts) if parts else "Inget väntar"

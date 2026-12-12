"""Bokslutsposterna som förslag (`foresla_bokslutsposter`, issue #72).

The checks in `services/bokslut.py` already know every closing entry's
amount. Here the server lays the next remaining one out as a card in the
Bokslut thread (`bokslut.rapporter`), one at a time, and a logged-in human
posts it with one press:

1. momsavräkningen -- 2610-2649 zeroed against 2650;
2. periodiseringsfonden -- a choice: set aside the largest amount, or none;
   the set-aside is then a draft, 8811 against 212X;
3. skatten -- 8910 against 2512, on the överskott after the set-aside;
4. årets resultat -- 8999 against 2099.

The disposition of last year's result (2099 against 2091 and 2898) is
offered once the previous year's årsstämma date is stated, dated that day.

One at a time because each amount depends on the one before: the tax on the
set-aside, the result on the tax. When a closing draft is posted the next
card is laid out (`on_posted`), so every amount is read from posted figures.

Amounts never come from the model: the tool takes only the fiscal year. A
draft goes through `DraftService.propose`, the same validation and card as
`foresla_verifikation`. Only a logged-in human may post one
(`requires_human_posting`); the press also records the underlag waiver
`none`, since a closing entry is its own document.

Layering (AGENTS.md): no SQL here, no HTTP.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from config import settings
from domain.models import BokslutEntry, Decision, Thread, Voucher
from domain.types import ThreadViewKey
from domain.validation import ValidationError
from repositories.bokslut_entry_repo import BokslutEntryRepository

logger = logging.getLogger(__name__)

YEAR_END_KINDS = ("moms", "periodiseringsfond", "skatt", "resultat")
DRAFT_KINDS = ("moms", "periodiseringsfond", "skatt", "resultat", "disposition")
CHOICE_KIND = "periodiseringsfond_val"

SET_ASIDE_TITLE = "Sätt av {belopp} kr"
NO_SET_ASIDE_TITLE = "Ingen avsättning"

#: Actors that are not a logged-in human (`api/deps.py`, the agent, the
#: server itself).
NON_HUMAN_ACTORS = frozenset({"api", "agent", "system", "review_key"})

#: The BAS accounts the entries book on, created if the kontoplan lacks them.
_ACCOUNTS = {
    "2091": ("Balanserad vinst eller förlust", "equity"),
    "2099": ("Årets resultat", "equity"),
    "2512": ("Beräknad inkomstskatt", "liability"),
    "2650": ("Redovisningskonto för moms", "liability"),
    "2898": ("Outtagen vinstutdelning", "liability"),
    "8811": ("Avsättning till periodiseringsfond", "expense"),
    "8910": ("Skatt som belastar årets resultat", "expense"),
    "8999": ("Årets resultat", "expense"),
}


def _row(account: str, signed: int, description: Optional[str] = None) -> dict:
    """A row with *signed* öre: positive is debit, negative credit."""
    row: Dict[str, Any] = {
        "account": account,
        "debit": signed if signed > 0 else 0,
        "credit": -signed if signed < 0 else 0,
    }
    if description:
        row["description"] = description
    return row


def _kr(ore: int) -> str:
    return f"{ore // 100:,}".replace(",", " ")


class BokslutEntryService:
    # -- the tool ----------------------------------------------------------

    def propose_next(self, fiscal_year_id: str, *, actor: str = "agent") -> dict:
        """Lay out the year's next closing entry, or return the one still
        pending. Never two cards at once."""
        from services.bokslut import BokslutService

        fy = BokslutService()._fiscal_year(fiscal_year_id)
        pending = self._pending(fy.id)
        if pending is not None:
            return self._result(fy, "already_pending", pending)

        remaining, waiting = self.remaining(fy.id)
        if not remaining:
            if date.today() <= fy.end_date and not waiting:
                raise ValidationError(
                    "bokslut_year_running",
                    f"The fiscal year ends {fy.end_date.isoformat()}; its closing "
                    "entries are laid out after that",
                    details=f"fiscal_year_id={fy.id}",
                )
            return {
                "status": "nothing_remaining",
                "fiscal_year_id": fy.id,
                "remaining": [],
                "waiting": waiting,
            }

        kind = remaining[0]
        if kind == "moms":
            entry = self._propose_moms(fy, actor)
        elif kind == "periodiseringsfond":
            entry = self._raise_choice(fy, actor)
        elif kind == "skatt":
            entry = self._propose_skatt(fy, actor)
        elif kind == "resultat":
            entry = self._propose_resultat(fy, actor)
        else:
            entry = self._propose_disposition(fy, actor)
        return self._result(fy, "pending", entry)

    def remaining(self, fiscal_year_id: str) -> Tuple[List[str], List[str]]:
        """(the entries still to book, in order; what waits on the human).

        The disposition comes first when it can be booked: it belongs to the
        year it is decided in, before that year's own closing entries. The
        year-end entries only once the year has ended.
        """
        from services.bokslut import BokslutService

        bokslut = BokslutService()
        fy = bokslut._fiscal_year(fiscal_year_id)
        out: List[str] = []
        waiting: List[str] = []

        if bokslut.undisposed_result(fy.id):
            if self._disposition_decision(fy) is not None:
                out.append("disposition")
            else:
                waiting.append("disposition_needs_decision")

        if date.today() <= fy.end_date:
            return out, waiting

        if bokslut.moms_balances(fy.id):
            out.append("moms")
        skatt = bokslut.skatt_figures(fy.id)
        if (
            skatt["max_avsattning_periodiseringsfond"] > 0
            and skatt["bokford_avsattning"] == 0
            and not self._declined_set_aside(fy.id)
        ):
            out.append("periodiseringsfond")
        if skatt["bokford_skatt"] == 0 and skatt["beraknad_skatt"] > 0:
            out.append("skatt")
        if bokslut.unclosed_result(fy.id):
            out.append("resultat")
        return out, waiting

    # -- the posting -------------------------------------------------------

    @staticmethod
    def is_closing_draft(voucher_id: str) -> bool:
        return BokslutEntryRepository.get_by_voucher(voucher_id) is not None

    @staticmethod
    def requires_human_posting(voucher_id: str) -> bool:
        """Only a logged-in human posts a closing entry (issue #72)."""
        return BokslutEntryService.is_closing_draft(voucher_id)

    def on_posting(self, voucher: Voucher, *, actor: str) -> None:
        """Inside the posting's transaction: refuse anyone but a human, and
        record the waiver `none` -- a closing entry is its own document."""
        entry = BokslutEntryRepository.get_by_voucher(voucher.id)
        if entry is None:
            return
        if actor in NON_HUMAN_ACTORS:
            raise ValidationError(
                "human_only",
                "A closing entry is posted by a logged-in user",
                details=f"voucher_id={voucher.id}, actor={actor}",
            )
        from repositories.voucher_repo import VoucherRepository
        from services.underlag_waiver import UnderlagWaiverService

        if VoucherRepository.lacks_underlag(voucher.id):
            UnderlagWaiverService().waive(
                voucher.id,
                reason="none",
                note="Bokslutspost: verifikationen är sitt eget underlag.",
                actor=actor,
                _commit=False,
            )

    def on_posted(self, voucher: Voucher, *, actor: str) -> None:
        """After the commit: lay out the next entry. Best-effort -- the
        posting is already the answer."""
        entry = BokslutEntryRepository.get_by_voucher(voucher.id)
        if entry is None:
            return
        try:
            self.propose_next(entry.fiscal_year_id, actor="system")
        except ValidationError as exc:
            logger.info(
                "No next closing entry after %s: %s (%s)",
                voucher.id,
                exc.code,
                exc.message,
            )
        except Exception:
            logger.exception("Next closing entry after %s failed", voucher.id)

    # -- the periodiseringsfond card ----------------------------------------

    @staticmethod
    def requires_human(decision_id: str) -> bool:
        entry = BokslutEntryRepository.get_by_decision(decision_id)
        return entry is not None and entry.kind == CHOICE_KIND

    def on_decision_answered(self, decision: Decision, *, actor: str) -> None:
        entry = BokslutEntryRepository.get_by_decision(decision.id)
        if entry is None or entry.kind != CHOICE_KIND:
            return
        if decision.answer_option_id is None:
            return  # free text: the agent's turn takes it from here
        from services.bokslut import BokslutService

        fy = BokslutService()._fiscal_year(entry.fiscal_year_id)
        try:
            if decision.answer_option_id == entry.set_aside_option_id:
                self._propose_set_aside(fy, entry.amount_ore or 0, actor="system")
            else:
                self.propose_next(fy.id, actor="system")
        except ValidationError as exc:
            logger.info(
                "Closing entry after decision %s not laid out: %s (%s)",
                decision.id,
                exc.code,
                exc.message,
            )

    # -- the entries -------------------------------------------------------

    def _propose_moms(self, fy, actor: str) -> BokslutEntry:
        from services.bokslut import BokslutService

        balances = BokslutService().moms_balances(fy.id)
        rows = [_row(code, -v) for code, v in balances.items()]
        net = sum(balances.values())
        if net:  # in- and output VAT that cancel leave nothing for 2650
            rows.append(_row("2650", net, "Momsskuld"))
        return self._propose_draft(
            fy,
            "moms",
            f"Momsavräkning {fy.end_date.year}",
            rows,
            fy.end_date,
            "Momskontona 2610–2649 förs till 2650, med saldona ur bokslutets "
            "momskontroll.",
            actor,
        )

    def _raise_choice(self, fy, actor: str) -> BokslutEntry:
        from services.bokslut import BokslutService
        from services.decision_service import DecisionService

        skatt = BokslutService().skatt_figures(fy.id)
        amount_kr = skatt["max_avsattning_periodiseringsfond"]
        account = self._fund_account(fy)  # refuse before the card, not after
        decision = DecisionService().create(
            self._thread(fy),
            title="Avsättning till periodiseringsfond?",
            reason=(
                f"Högst {_kr(amount_kr * 100)} kr kan sättas av för "
                f"{fy.end_date.year}: 25 % av överskottet "
                f"{_kr((skatt['overskott'] + skatt['bokford_avsattning']) * 100)} kr "
                "före avsättning."
            ),
            consequence=(
                f"En avsättning bokförs 8811 mot {account} och sänker årets skatt. "
                "Fonden återförs senast det sjätte året. Utan avsättning går "
                "bokslutet vidare till skatten."
            ),
            kind="approval",
            amount_ore=amount_kr * 100,
            options=[
                {
                    "title": SET_ASIDE_TITLE.format(belopp=_kr(amount_kr * 100)),
                    "rationale": "Lägger fram verifikationen med det största "
                    "beloppet, för dig att posta.",
                    "recommended": True,
                },
                {
                    "title": NO_SET_ASIDE_TITLE,
                    "rationale": "Ingen fond i år; nästa post är skatten.",
                    "is_exit": True,
                },
            ],
            actor=actor,
        )
        try:
            return BokslutEntryRepository.create(
                fiscal_year_id=fy.id,
                kind=CHOICE_KIND,
                decision_id=decision.id,
                set_aside_option_id=decision.options[0].id,
                amount_ore=amount_kr * 100,
                created_by=actor,
            )
        except Exception:
            # A card without its row could be pressed to no effect.
            DecisionService().supersede(decision.id)
            raise

    def _propose_set_aside(self, fy, amount_ore: int, actor: str) -> BokslutEntry:
        account = self._fund_account(fy)
        return self._propose_draft(
            fy,
            "periodiseringsfond",
            f"Avsättning till periodiseringsfond {fy.end_date.year}",
            [_row("8811", amount_ore), _row(account, -amount_ore)],
            fy.end_date,
            "Det största belopp som får sättas av, enligt bokslutets "
            "skatteberäkning (25 % av överskottet före avsättning).",
            actor,
        )

    def _propose_skatt(self, fy, actor: str) -> BokslutEntry:
        from services.bokslut import BokslutService

        skatt = BokslutService().skatt_figures(fy.id)
        amount = skatt["beraknad_skatt"] * 100
        return self._propose_draft(
            fy,
            "skatt",
            f"Beräknad bolagsskatt {fy.end_date.year}",
            [_row("8910", amount), _row("2512", -amount)],
            fy.end_date,
            f"20,6 % av skatteunderlaget {_kr(skatt['underlag'] * 100)} kr, enligt "
            "bokslutets skatteberäkning.",
            actor,
        )

    def _propose_resultat(self, fy, actor: str) -> BokslutEntry:
        from services.bokslut import BokslutService

        result = BokslutService().unclosed_result(fy.id)
        return self._propose_draft(
            fy,
            "resultat",
            f"Årets resultat {fy.end_date.year}",
            [_row("8999", result), _row("2099", -result)],
            fy.end_date,
            "Det som ligger kvar på resultatkontona 3000–8999 förs till 2099.",
            actor,
        )

    def _propose_disposition(self, fy, actor: str) -> BokslutEntry:
        from services.bokslut import BokslutService

        decided = self._disposition_decision(fy)
        if decided is None:
            raise ValidationError(
                "disposition_needs_decision",
                "State the årsstämma's date and dividend for last year first",
            )
        stamma, utdelning_ore, prev_year = decided
        kvar = BokslutService().undisposed_result(fy.id)
        rows = [_row("2099", kvar)]
        if utdelning_ore:
            rows.append(_row("2898", -utdelning_ore, "Beslutad utdelning"))
        if kvar - utdelning_ore:
            rows.append(_row("2091", -(kvar - utdelning_ore)))
        return self._propose_draft(
            fy,
            "disposition",
            f"Disposition av {prev_year} års resultat",
            rows,
            stamma,
            f"Enligt årsstämmans beslut {stamma.isoformat()}: utdelning "
            f"{_kr(utdelning_ore)} kr, resten balanseras.",
            actor,
        )

    # -- helpers -----------------------------------------------------------

    def _propose_draft(
        self,
        fy,
        kind: str,
        description: str,
        rows: List[dict],
        day: date,
        footnote: str,
        actor: str,
    ) -> BokslutEntry:
        from repositories.period_repo import PeriodRepository
        from services.draft_service import DraftService

        period = PeriodRepository.get_period_by_date(fy.id, day)
        if period is None:
            raise ValidationError(
                "period_not_found",
                f"No period of the fiscal year holds {day.isoformat()}",
                details=f"fiscal_year_id={fy.id}",
            )
        for row in rows:
            self._ensure_account(row["account"], actor)
        drafts = DraftService()
        result = drafts.propose(
            self._thread(fy),
            description=description,
            rows=rows,
            date=day,
            period_id=period.id,
            footnote=footnote,
            actor=actor,
        )
        try:
            return BokslutEntryRepository.create(
                fiscal_year_id=fy.id,
                kind=kind,
                voucher_id=result["draft_id"],
                created_by=actor,
            )
        except Exception:
            drafts.reject(result["draft_id"], actor=actor)
            raise

    @staticmethod
    def _thread(fy) -> Thread:
        from repositories.thread_repo import ThreadRepository

        return ThreadRepository.get_or_create(
            view_key=ThreadViewKey.BOKSLUT_RAPPORTER.value,
            fiscal_year_id=fy.id,
            model=settings.llm_default_model,
        )

    @staticmethod
    def _ensure_account(code: str, actor: str) -> None:
        from repositories.account_repo import AccountRepository
        from services.ledger import LedgerService

        if code in AccountRepository.get_all_as_dict(active_only=False):
            return
        if code not in _ACCOUNTS:
            return  # the validator answers for it
        name, account_type = _ACCOUNTS[code]
        LedgerService().create_account(
            code=code, name=name, account_type=account_type, actor=actor
        )

    def _fund_account(self, fy) -> str:
        """BAS 212X, X the last digit of the tax year, named for that year:
        `services/tax_adjustments.py` reads the year from the name. Created
        if missing; one named for another year is refused."""
        from repositories.account_repo import AccountRepository
        from services.ledger import LedgerService
        from services.tax_adjustments import ar_ur_kontonamn

        year = fy.end_date.year
        code = f"212{year % 10}"
        account = AccountRepository.get_all_as_dict(active_only=False).get(code)
        if account is None:
            LedgerService().create_account(
                code=code,
                name=f"Periodiseringsfond {year}",
                account_type="liability",
                actor="system",
            )
            return code
        named = ar_ur_kontonamn(account.name)
        if named is not None and named != year:
            raise ValidationError(
                "periodiseringsfond_account_for_other_year",
                f"{code} is named for {named}, not {year}",
                details=(
                    f"{code} {account.name}: rename it in the kontoplan, or book "
                    "the set-aside by hand"
                ),
            )
        return code

    def _pending(self, fiscal_year_id: str) -> Optional[BokslutEntry]:
        from repositories.decision_repo import DecisionRepository
        from repositories.thread_draft_repo import ThreadDraftRepository

        for entry in reversed(BokslutEntryRepository.list_for_year(fiscal_year_id)):
            if entry.voucher_id is not None:
                draft = ThreadDraftRepository.get(entry.voucher_id)
                if draft is not None and draft.status == "pending":
                    return entry
            elif entry.decision_id is not None:
                decision = DecisionRepository.get(entry.decision_id)
                if decision is not None and decision.status == "open":
                    return entry
        return None

    def _declined_set_aside(self, fiscal_year_id: str) -> bool:
        from repositories.decision_repo import DecisionRepository

        for entry in BokslutEntryRepository.list_for_year(fiscal_year_id):
            if entry.kind != CHOICE_KIND or entry.decision_id is None:
                continue
            decision = DecisionRepository.get(entry.decision_id)
            if (
                decision is not None
                and decision.answer_option_id is not None
                and decision.answer_option_id != entry.set_aside_option_id
            ):
                return True
        return False

    @staticmethod
    def _disposition_decision(fy) -> Optional[Tuple[date, int, int]]:
        """(stämmans datum, utdelning i öre, förra årets slutår) when the
        previous year's årsstämma is stated and falls in *fy*."""
        from repositories.period_repo import PeriodRepository
        from services.bokslut_inputs import BokslutInputsService

        prev = next(
            (
                y
                for y in PeriodRepository.list_fiscal_years()
                if y.end_date == fy.start_date - timedelta(days=1)
            ),
            None,
        )
        if prev is None:
            return None
        values, _ = BokslutInputsService().resolve(prev.id)
        stamma = values.get("ar.stamma_datum")
        if not stamma:
            return None
        day = date.fromisoformat(str(stamma))
        if not fy.start_date <= day <= fy.end_date:
            return None
        utdelning = int(values.get("ar.utdelning") or 0)
        return day, utdelning * 100, prev.end_date.year

    def _result(self, fy, status: str, entry: BokslutEntry) -> dict:
        remaining, waiting = self.remaining(fy.id)
        out: Dict[str, Any] = {
            "status": status,
            "fiscal_year_id": fy.id,
            "kind": entry.kind,
            "remaining": remaining,
            "waiting": waiting,
        }
        if entry.voucher_id is not None:
            out["draft_id"] = entry.voucher_id
        if entry.decision_id is not None:
            out["decision_id"] = entry.decision_id
        return out

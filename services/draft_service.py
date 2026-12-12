"""Draft vouchers proposed in a thread.

`foresla_verifikation` lands here. A proposal is three writes that only make
sense together -- the draft voucher (no number), the `draft` post
that shows it in the thread, and the `thread_drafts` row that ties the two
and follows the draft until it is posted or replaced -- so they are made in
**one** transaction, on the same thread-local connection, the pattern
`ThreadService.record_outcome` uses for a `decision` post and its row.

What this module deliberately does not do:

- Post. The human's press on `Posta` is the approval; a proposal only
  prepares what that press will post (§5.1, §5.4).
- Link traceability at proposal time. `intake_source_ids` and the bank ids
  are checked here with the same checks a direct posting runs, then kept on
  the row (migration 029). A link marks the source processed and the
  transaction booked, which is only true once the voucher is posted, so
  `on_posting` links them, inside the posting's transaction (§8.1, F8).
- Build a reversal. A correction proposal (`correction_of`, §7) carries
  only the agent's corrected rows; `LedgerService.reversal_rows` and
  `create_correction` build the B draft, the same code `/correct` uses.

Layering (AGENTS.md): no SQL here -- every write goes through a repository or
`LedgerService` -- and no HTTP. Errors are `ValidationError`s with the
`{code, message, details}` shape the session already renders for the model.
"""

import logging
from dataclasses import dataclass
from datetime import date as DateType
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from db.database import db
from domain.models import Account, Period, Thread, ThreadDraft, ThreadPost, Voucher
from domain.types import IntakeStatus
from domain.validation import ValidationError, VoucherValidator
from repositories.account_repo import AccountRepository
from repositories.decision_repo import DecisionRepository
from repositories.intake_repo import IntakeRepository
from repositories.period_repo import PeriodRepository
from repositories.thread_draft_repo import (
    ThreadDraftRepository,
    ThreadDraftTransitionError,
)
from repositories.thread_repo import ThreadRepository
from repositories.voucher_repo import VoucherRepository
from services.idempotency import IdempotencyOutcome, IdempotencyService

logger = logging.getLogger(__name__)

#: Idempotency-key endpoint scope for proposals (§5.5). Its own namespace, so
#: a proposal and a posting from the same user post can never collide.
FORESLA_VERIFIKATION_ENDPOINT = "TOOL foresla_verifikation"

#: The series a proposal gets. The model does not choose it: `A` without
#: `correction_of`, `B` with (§5.2).
_SERIES = "A"
_CORRECTION_SERIES = "B"

#: Mirrors fastapi.status.HTTP_201_CREATED for the stored idempotency
#: response; services/ must not import fastapi.status.
_HTTP_201_CREATED = 201

_MONTHS = (
    "januari",
    "februari",
    "mars",
    "april",
    "maj",
    "juni",
    "juli",
    "augusti",
    "september",
    "oktober",
    "november",
    "december",
)


class DraftError(ValidationError):
    """A proposal refused by one of §5.3's checks that `VoucherValidator`
    does not already own."""


class SourceAlreadyBookedError(DraftError):
    """The posting of a thread draft met an underlag or a bank transaction
    that another voucher has booked while the proposal waited (F6's open
    risk). Raised inside the posting's transaction, so the whole posting --
    number, status, links -- rolls back with it."""

    def __init__(
        self,
        *,
        source_kind: str,
        source_id: str,
        voucher_id: Optional[str],
        voucher_number: Optional[str],
    ):
        self.source_kind = source_kind
        self.source_id = source_id
        self.voucher_id = voucher_id
        self.voucher_number = voucher_number
        super().__init__(
            "source_already_booked",
            "The draft's source material is already booked on another voucher",
            details=(
                f"{source_kind}={source_id}, voucher_id={voucher_id}, "
                f"voucher_number={voucher_number}"
            ),
        )

    def booked_by(self) -> dict:
        return {
            "source_kind": self.source_kind,
            "source_id": self.source_id,
            "voucher_id": self.voucher_id,
            "voucher_number": self.voucher_number,
        }


class SourceNotLinkableError(DraftError):
    """The posting of a thread draft met an underlag or bank input that can
    no longer be linked for another reason than being booked (removed,
    rejected). Rolls the posting back like `SourceAlreadyBookedError`."""

    def __init__(self, *, source_kind: str, source_id: str, exc: Any):
        self.source_kind = source_kind
        self.source_id = source_id
        super().__init__(
            "source_not_linkable",
            "The draft's source material can no longer be linked to a voucher",
            details=f"{source_kind}={source_id}, {exc.code}: {exc.message}",
        )


def period_name(period: Period) -> str:
    """`september 2026` -- how a period is named to the human."""
    return f"{_MONTHS[period.month - 1]} {period.year}"


def draft_meta(series: str, voucher_date: DateType) -> str:
    """§5.6: there is no number yet to show, so the meta line says what the
    card is instead."""
    return f"Förslag · {series} · {voucher_date.isoformat()}"


def _today() -> DateType:
    """The server's today, from which §7.2 dates a correction. A function of
    its own so a test can fix it."""
    return DateType.today()


def draft_consequence(
    series: str, period: Period, correction: Optional[str] = None
) -> str:
    """§5.6: the server's line, since it is fact about the period and the
    series, not the agent's reasoning. A correction gets §7.2's line after
    it, on a line of its own (`correction_line`)."""
    state = "låst" if period.locked else "öppen"
    line = (
        f"Låses vid postning · får nästa nummer i {series}-serien · "
        f"period {period_name(period)} {state}"
    )
    return line if correction is None else f"{line}\n{correction}"


def correction_line(original: Voucher, original_period: Period, target: Period) -> str:
    """§7.2: what the correction corrects, and -- when the original's period
    is locked and the correction is booked elsewhere -- both periods, said
    explicitly before the press: `Rättar A-118 (juni 2026, låst sedan
    2026-07-05) · bokförs i september 2026, inte i juni 2026`."""
    label = f"Rättar {voucher_label(original)}"
    if target.id == original_period.id:
        return label
    locked = (
        f"låst sedan {original_period.locked_at.date().isoformat()}"
        if original_period.locked_at
        else "låst"
    )
    return (
        f"{label} ({period_name(original_period)}, {locked}) · bokförs i "
        f"{period_name(target)}, inte i {period_name(original_period)}"
    )


def card_rows(
    rows: Sequence[Mapping[str, Any]],
    accounts: Mapping[str, Account],
    names: Optional[Mapping[str, str]] = None,
) -> List[dict]:
    """A voucher's rows as a card shows them (`KonteringsRad`): account,
    name, and exactly one of debit and credit in öre. The same table on every
    card that posts -- a voucher proposal, a payroll card, an invoice
    proposal -- so what will be booked always looks the same. A row with
    neither side is left out; *names* is the fallback for an account not yet
    in the chart (a payroll account created when it is booked)."""
    out = []
    for row in rows:
        if not (row.get("debit") or row.get("credit")):
            continue
        code = row["account"]
        account = accounts.get(code)
        out.append(
            {
                "account": code,
                "name": account.name if account else (names or {}).get(code, ""),
                "debit_ore": row.get("debit") or None,
                "credit_ore": row.get("credit") or None,
            }
        )
    return out


def draft_body(
    *,
    draft_id: str,
    title: str,
    series: str,
    voucher_date: DateType,
    rows: Sequence[Mapping[str, Any]],
    accounts: Mapping[str, Account],
    footnote: Optional[str],
    period: Period,
    decision_id: Optional[str],
    correction: Optional[str] = None,
    comment: Optional[str] = None,
) -> dict:
    """The `draft` post's body -- exactly the client's keys, which
    `tests/test_flode_verifikationer.py` reads out of the client's fixture.
    `correction` is `correction_line`'s text for a correction proposal."""
    return {
        "draft_id": draft_id,
        "kind": "voucher",
        "title": title,
        "meta": draft_meta(series, voucher_date),
        "rows": card_rows(rows, accounts),
        "footnote": footnote,
        "comment": comment,
        "consequence": draft_consequence(series, period, correction),
        "decision_id": decision_id,
    }


#: Trace chips on a receipt (§8.2). Same `{tool, label, detail?,
#: voucher_id?}` shape as `services/thread_service.build_trace`; `tool` names
#: what happened, since no agent tool ran -- the human pressed Posta.
RECEIPT_POSTED_TOOL = "posta_utkast"
RECEIPT_FLAG_TOOL = "kompletteringsflagga"
RECEIPT_WAITING_TOOL = "vantar"
RECEIPT_CORRECTS_TOOL = "rattar"


def voucher_label(voucher: Voucher) -> str:
    """`A-118`: series and number, as the thread names a posted voucher."""
    return f"{voucher.series.value}-{voucher.number}"


def receipt_body(
    voucher: Voucher,
    accounts: Mapping[str, Account],
    corrects: Optional[Voucher] = None,
) -> dict:
    """The `receipt` post's body, which
    `tests/test_flode_verifikationer.py` reads out of the client's fixture.

    One row per account, in the voucher's order, both numbers always: the
    account's balance in the fiscal year before and after (§8.2). A
    correction names what it corrects: `B-7 postad · rättar A-118`."""
    title = f"{voucher_label(voucher)} postad"
    if corrects is not None:
        title += f" · rättar {voucher_label(corrects)}"
    return {
        "title": title,
        "labels": ["var", "blir"],
        "rows": [
            {
                "key": code,
                "text": accounts[code].name if code in accounts else code,
                "left_ore": before,
                "right_ore": after,
            }
            for code, before, after in VoucherRepository.account_balances_around(
                voucher.id
            )
        ],
        "voucher_id": voucher.id,
    }


def receipt_traces(
    voucher: Voucher, waiting: int, corrects: Optional[Voucher] = None
) -> List[dict]:
    """§8.2's chips. `waiting` is `DecisionService.count_waiting` for the
    thread's view, counted after the posting (§11.3): its `{n} kvar` chip
    comes last. A correction's `rättar {serie}-{nummer}` follows
    `verifikation postad`, pointing at the original."""
    traces: List[dict] = [
        {
            "tool": RECEIPT_POSTED_TOOL,
            "label": "verifikation postad",
            "detail": voucher_label(voucher),
            "voucher_id": voucher.id,
        }
    ]
    if corrects is not None:
        traces.append(
            {
                "tool": RECEIPT_CORRECTS_TOOL,
                "label": f"rättar {voucher_label(corrects)}",
                "detail": voucher_label(corrects),
                "voucher_id": corrects.id,
            }
        )
    # Derived, like `MISSING_ATTACHMENT_SQL` in
    # repositories/voucher_repo.py.
    if voucher.missing_attachment:
        traces.append({"tool": RECEIPT_FLAG_TOOL, "label": "kompletteringsflagga satt"})
    traces.append({"tool": RECEIPT_WAITING_TOOL, "label": f"{waiting} kvar"})
    return traces


#: The consequence every failed posting shares: the posting rolled back.
_NOTHING_CHANGED = "Ingenting har ändrats i bokföringen."

#: The code a posting in a locked period gets, and the one a lock of the
#: period marks its pending drafts with (F16).
_PERIOD_LOCKED = "period_locked"

#: Failures that are not failures for the thread: the voucher is posted, and
#: the receipt path (`on_posted`) owns what the thread says.
_NOT_A_FAILURE = frozenset({"already_posted"})


def posting_error_body(error: ValidationError, voucher_id: str) -> dict:
    """The `error` post's body for a failed posting of a thread draft (§9.1):
    cause and consequence in bookkeeping terms, built from the failure and
    the ledger's current state -- never a status code. `retry_draft_id` is
    always `None`: none of these can succeed by pressing again."""
    cause, consequence = _posting_error_texts(error, voucher_id)
    return {"cause": cause, "consequence": consequence, "retry_draft_id": None}


def _posting_error_texts(error: ValidationError, voucher_id: str) -> tuple:
    if error.code == "period_locked":
        voucher = VoucherRepository.get(voucher_id)
        period = PeriodRepository.get_period(voucher.period_id) if voucher else None
        if period is not None:
            return _period_locked_texts(period)
    if isinstance(error, SourceAlreadyBookedError):
        return _already_booked_texts(error)
    if isinstance(error, SourceNotLinkableError):
        return (
            f"{_source_phrase(error.source_kind, error.source_id)} kan inte längre "
            "kopplas till en verifikation.",
            f"{_NOTHING_CHANGED} Förslaget ligger kvar men kan inte postas med "
            "det underlaget.",
        )
    as_written = (
        f"{_NOTHING_CHANGED} Förslaget ligger kvar men kan inte postas som det står."
    )
    account = _account_code(error.details)
    if error.code == "inactive_account" and account:
        known = AccountRepository.get(account)
        name = f" {known.name}" if known is not None else ""
        return (
            f"Konto {account}{name} har inaktiverats i kontoplanen sedan "
            "förslaget lades fram.",
            as_written,
        )
    if error.code == "account_not_found" and account:
        return (f"Konto {account} finns inte längre i kontoplanen.", as_written)
    if error.code == "correction_note_mismatch":
        return (
            "Korrigeringsnoteringen som rättelsen svarar på är inte längre öppen.",
            as_written,
        )
    if error.code == "voucher_date_outside_period":
        return ("Verifikationens datum ligger utanför dess period.", as_written)
    return (
        f"Förslaget klarade inte bokföringens kontroller vid postningen "
        f"({error.message}).",
        as_written,
    )


def _period_locked_texts(period: Period) -> tuple:
    name = period_name(period)
    when = f" {period.locked_at.strftime('%Y-%m-%d %H:%M')}" if period.locked_at else ""
    # A lock from before migration 023 has no recorded actor: say nothing
    # rather than guess.
    who = f" av {period.locked_by}" if period.locked_by else ""
    return (
        f"Perioden {name} låstes{when}{who} medan förslaget låg.",
        f"{_NOTHING_CHANGED} Förslaget ligger kvar men kan inte postas i {name}.",
    )


def _already_booked_texts(error: SourceAlreadyBookedError) -> tuple:
    number = error.voucher_number
    on = f"verifikation {number}" if number else "en annan verifikation"
    kept = number or "Den verifikationen"
    return (
        f"{_source_phrase(error.source_kind, error.source_id)} bokfördes på {on} "
        "medan förslaget låg.",
        f"{_NOTHING_CHANGED} Samma underlag bokförs inte två gånger: {kept} står "
        "kvar och förslaget ligger kvar opostat.",
    )


def _source_phrase(source_kind: str, source_id: str) -> str:
    """`Underlaget kvitto.pdf`, `Banktransaktionen` -- the thing, as the
    human knows it."""
    if source_kind == "intake_source":
        source = IntakeRepository.get_source(source_id)
        if source is not None and source.original_filename:
            return f"Underlaget {source.original_filename}"
        return "Underlaget"
    if source_kind == "bank_transaction":
        return "Banktransaktionen"
    return "Bankunderlaget"


def _account_code(details: Optional[str]) -> Optional[str]:
    """`VoucherValidator`'s account errors carry `account_code=6110`."""
    prefix = "account_code="
    if details and details.startswith(prefix):
        return details[len(prefix) :]
    return None


#: `GET /drafts?status=` (§10): the table's four states, or every one.
DRAFT_LIST_STATUSES = ("pending", "posted", "superseded", "rejected", "all")

#: Statuses `GET /drafts` accepts once invoice proposals are in it:
#: `posted` is vouchers only, `issued` invoices only.
VIEW_DRAFT_STATUSES = ("pending", "posted", "superseded", "issued", "rejected", "all")


@dataclass
class DraftListItem:
    """One row of `GET /drafts` (§10): the `thread_drafts` row and, when it
    is posted, the number the ledger gave it."""

    draft: ThreadDraft
    series: Optional[str] = None
    number: Optional[int] = None


class DraftService:
    """Orchestrates thread drafts: `propose` (F6), the posting's two hooks
    `on_posting`/`on_posted` (F8) and its failure, `on_posting_failed` (F9),
    and the list the card reads its state from, `list_drafts` (F10). A
    proposal with `correction_of` is a B draft (§7, F11)."""

    # -- the list (§10) ---------------------------------------------------

    def list_drafts(
        self, *, view_key: str, status: str = "all", limit: Optional[int] = None
    ) -> Tuple[List[DraftListItem], int]:
        """One view's thread drafts, oldest first, and the total before
        `limit`. A posted row carries its series and number, read from the
        ledger in one query for the whole page -- never one per row.

        An unknown `status` is `ValidationError(code="unknown_status")`, the
        same code `DecisionService.list_decisions` uses."""
        if status not in DRAFT_LIST_STATUSES:
            raise ValidationError(
                code="unknown_status",
                message=f"Unknown status: {status!r}",
                details="expected one of: " + ", ".join(DRAFT_LIST_STATUSES),
            )
        drafts, total = ThreadDraftRepository.list(
            view_key=view_key, status=status, limit=limit
        )
        numbers = VoucherRepository.numbers_for(
            [d.voucher_id for d in drafts if d.status == "posted"]
        )
        items = []
        for draft in drafts:
            series, number = (
                numbers.get(draft.voucher_id, (None, None))
                if draft.status == "posted"
                else (None, None)
            )
            items.append(DraftListItem(draft=draft, series=series, number=number))
        return items, total

    def list_view_drafts(
        self, *, view_key: str, status: str = "all", limit: Optional[int] = None
    ) -> Tuple[List[Tuple[str, Any]], int]:
        """`GET /drafts` with both kinds:
        `("voucher", DraftListItem)` and `("invoice", (InvoiceProposal,
        invoice block))`, oldest first over both, and the total before
        `limit`."""
        if status not in VIEW_DRAFT_STATUSES:
            raise ValidationError(
                code="unknown_status",
                message=f"Unknown status: {status!r}",
                details="expected one of: " + ", ".join(VIEW_DRAFT_STATUSES),
            )
        rows: List[Tuple[Any, str, Any]] = []
        total = 0
        if status in DRAFT_LIST_STATUSES:
            vouchers, n = self.list_drafts(view_key=view_key, status=status)
            total += n
            rows += [(v.draft.created_at, "voucher", v) for v in vouchers]
        if status != "posted":
            from services.invoice_proposal import InvoiceProposalService

            invoices, n = InvoiceProposalService.list_proposals(
                view_key=view_key, status=status
            )
            total += n
            rows += [(p.created_at, "invoice", (p, block)) for p, block in invoices]
        rows.sort(key=lambda r: r[0])
        if limit is not None:
            rows = rows[:limit]
        return [(kind, item) for _, kind, item in rows], total

    # -- posting hooks (§8.1) ---------------------------------------------

    def on_posting(
        self, voucher: Voucher, *, actor: str, _commit: bool = False
    ) -> Optional[ThreadDraft]:
        """Steps 1-3 of §8.1, inside the posting's transaction.

        `voucher` is the just-posted voucher (status and number already set
        in the same, uncommitted transaction). A draft that is not a thread's,
        or whose row is no longer `pending`, is left alone: returns `None`.

        Any failure raises and must roll the posting back with it -- in
        particular `SourceAlreadyBookedError` when the intake flow booked the
        same underlag or bank transaction while the proposal waited: no
        number is taken, the draft stays a draft, the row stays `pending`.
        """
        draft = ThreadDraftRepository.get(voucher.id)
        if draft is None or draft.status != "pending":
            return None

        # 0. The chart of accounts as it is now, not as it was when the
        #    proposal was checked (§9: "kontoplanen ändrad sedan förslaget").
        #    `post_voucher` does not re-run these checks.
        accounts = AccountRepository.get_all_as_dict(active_only=False)
        VoucherValidator.validate_accounts_exist(voucher, accounts)
        VoucherValidator.validate_accounts_active(voucher, accounts)

        # 1. pending -> posted.
        draft = ThreadDraftRepository.mark_posted(
            voucher.id, voucher.posted_at or datetime.now(), _commit=False
        )
        # 2. A correction: its history and, when it answers one, the note
        #    `applied` (§7.1 step 5, §7.3) -- in the same transaction, so a
        #    failure in either leaves the voucher unposted.
        if draft.correction_of is not None:
            self._record_correction(draft, voucher, actor)
        # 3. Traceability, as a direct posting links it.
        self._link_traceability(draft, voucher, actor)
        # 3b. A difference proposed on a
        #     decision that based a link refers to the receipt through the
        #     linked voucher -- the server's lookup, never the agent's claim.
        self._record_source_reference(draft, voucher)
        # 3c. A closing entry (issue #72): posted by a human only, and its
        #     own underlag -- the waiver `none` in the same transaction.
        from services.bokslut_entries import BokslutEntryService

        BokslutEntryService().on_posting(voucher, actor=actor)

        if _commit:
            db.commit()
        return draft

    def on_posted(self, voucher: Voucher, *, actor: str) -> Optional[ThreadPost]:
        """Steps 4-5 of §8.1, after the posting has committed.

        Idempotent and resumable: does nothing unless the row is `posted`
        and has no receipt yet, so the route can call it again on every
        replay (`Idempotent-Replay`, `409 already_posted`). Never two
        receipts: the post and `receipt_post_id` commit together, and
        `set_receipt` refuses a second one.

        The caller must not let an exception from here change the posting's
        answer -- the voucher is already committed.
        """
        draft = ThreadDraftRepository.get(voucher.id)
        if (
            draft is None
            or draft.status != "posted"
            or draft.receipt_post_id is not None
        ):
            return None
        post = self._write_receipt(voucher, actor=actor)
        if post is None:
            return None

        from services.thread_stream import (
            EVENT_MESSAGE_COMPLETED,
            EVENT_VIEW_CHANGED,
            get_broker,
            post_event_payload,
        )

        broker = get_broker()
        broker.publish(
            draft.thread_id, EVENT_MESSAGE_COMPLETED, post_event_payload(post)
        )
        broker.publish(
            draft.thread_id,
            EVENT_VIEW_CHANGED,
            {
                "view_key": draft.view_key,
                "changed": {"voucher_id": voucher.id, "kind": "voucher_posted"},
            },
        )
        return post

    def on_posting_failed(
        self, voucher_id: str, error: ValidationError, *, actor: str
    ) -> Optional[ThreadPost]:
        """§9: a refused posting of a thread draft, after the posting's
        transaction has rolled back. Writes one `error` post (§9.1) and
        `last_error_code`/`last_error_post_id`, in a transaction of their own,
        and publishes `message.completed`.

        **One post per draft and code**: when the row already points at a
        post for the same code, nothing is written. `None` then, and for a
        draft that is not a thread's or no longer `pending`.

        The caller must not let an exception from here change the posting's
        answer.
        """
        if error.code in _NOT_A_FAILURE:
            return None
        draft = ThreadDraftRepository.get(voucher_id)
        if draft is None or not _needs_error_post(draft, error.code):
            return None
        body = posting_error_body(error, voucher_id)
        try:
            with db.transaction():
                current = ThreadDraftRepository.get(voucher_id)
                if current is None or not _needs_error_post(current, error.code):
                    return None
                post = ThreadRepository.add_post(
                    thread_id=draft.thread_id,
                    post_type="error",
                    actor=actor,
                    body=body,
                    _commit=False,
                )
                ThreadDraftRepository.set_error(
                    voucher_id, error.code, post.id, _commit=False
                )
        except ThreadDraftTransitionError:
            logger.info("Draft %s left pending meanwhile; no error post", voucher_id)
            return None

        from services.thread_stream import (
            EVENT_MESSAGE_COMPLETED,
            get_broker,
            post_event_payload,
        )

        get_broker().publish(
            draft.thread_id, EVENT_MESSAGE_COMPLETED, post_event_payload(post)
        )
        return post

    # -- the period lock (F16) --------------------------------------------

    @staticmethod
    def mark_period_locked(period_id: str) -> List[ThreadDraft]:
        """The pending drafts in `period_id` get `last_error_code=
        'period_locked'`, inside `LedgerService.lock_period`'s transaction:
        never commits. They stay `pending` -- still drafts, so the agent can
        replace them with `replaces_draft_id` in an open period (§6.2).

        A draft that already has its `period_locked` post is left as it is
        (§9.1: one post per draft and code). Returns the marked rows, for
        `on_period_locked` after the commit."""
        marked = []
        for draft in ThreadDraftRepository.pending_in_period(period_id):
            if not _needs_error_post(draft, _PERIOD_LOCKED):
                continue
            marked.append(
                ThreadDraftRepository.set_error(
                    draft.voucher_id, _PERIOD_LOCKED, None, _commit=False
                )
            )
        return marked

    def on_period_locked(
        self, period_id: str, drafts: Sequence[ThreadDraft], *, actor: str
    ) -> List[ThreadPost]:
        """After the lock has committed: one `error` post per marked draft,
        with the text a refused posting in a locked period gets (§9.1, vem
        och när), published as `message.completed` by `on_posting_failed`,
        and one `view.changed` per thread so the card and the view follow.

        Best-effort per draft: a failure is logged and leaves the lock, and
        the row's `last_error_post_id` stays empty -- so the next press on
        `Posta` writes the post instead (§9.1)."""
        error = ValidationError(
            _PERIOD_LOCKED,
            "Period is locked - cannot post vouchers in it",
            f"period_id={period_id}",
        )
        posts = []
        for draft in drafts:
            try:
                post = self.on_posting_failed(draft.voucher_id, error, actor=actor)
            except Exception:
                logger.exception(
                    "Error post for draft %s in locked period %s failed",
                    draft.voucher_id,
                    period_id,
                )
                continue
            if post is not None:
                posts.append(post)

        from services.thread_stream import EVENT_VIEW_CHANGED, get_broker

        threads = dict.fromkeys((d.thread_id, d.view_key) for d in drafts)
        for thread_id, view_key in threads:
            try:
                get_broker().publish(
                    thread_id,
                    EVENT_VIEW_CHANGED,
                    {
                        "view_key": view_key,
                        "changed": {"period_id": period_id, "kind": "period_locked"},
                    },
                )
            except Exception:
                logger.exception("view.changed for thread %s failed", thread_id)
        return posts

    # -- discarding (migration 052) ---------------------------------------

    def reject(self, draft_id: str, *, actor: str) -> ThreadDraft:
        """A human's `Kasta` on a pending card: the row goes `rejected` and
        the draft voucher is deleted, in one transaction -- the way a
        superseded draft goes (§6.2). It never took a number, so no gap is
        left; the `draft` post stays and the card reads the new state from
        `GET /drafts`. A correction note the draft answered stays open.

        `draft_not_pending` (`DraftError`) for a row that is posted,
        superseded or already rejected, `draft_not_found` for none."""
        from repositories.audit_repo import AuditRepository

        draft = ThreadDraftRepository.get(draft_id)
        if draft is None:
            raise DraftError(
                "draft_not_found",
                "No thread draft with that id",
                details=f"draft_id={draft_id}",
            )
        try:
            with db.transaction():
                rejected = ThreadDraftRepository.mark_rejected(
                    draft_id, datetime.now(), actor, _commit=False
                )
                VoucherRepository.delete_draft(draft_id, _commit=False)
                AuditRepository.log(
                    entity_type="thread_draft",
                    entity_id=draft_id,
                    action="rejected",
                    actor=actor,
                    payload={
                        "thread_id": draft.thread_id,
                        "post_id": draft.post_id,
                        "correction_of": draft.correction_of,
                    },
                    _commit=False,
                )
        except ThreadDraftTransitionError as exc:
            raise DraftError(
                "draft_not_pending",
                "Only a pending draft can be discarded",
                details=f"draft_id={draft_id}, status={exc.current_status}",
            )

        from services.thread_stream import EVENT_VIEW_CHANGED, get_broker

        try:
            get_broker().publish(
                draft.thread_id,
                EVENT_VIEW_CHANGED,
                {
                    "view_key": draft.view_key,
                    "changed": {"draft_id": draft_id, "kind": "draft_rejected"},
                },
            )
        except Exception:
            logger.exception("view.changed for rejected draft %s failed", draft_id)
        return rejected

    def discard(self, voucher_id: str, *, actor: str) -> Voucher:
        """`Kasta utkast` on the voucher's own page: any draft voucher, in a
        thread or not. A thread's draft goes through `reject`, so its card
        says `Kastat`. Any other draft -- a correction made with
        `/correction-draft`, say -- is deleted with its rows; a correction
        note that suggested it goes back to `pending`. Audit-logged.

        `draft_not_found`, `draft_not_pending` (posted, or a thread draft
        that is no longer pending), `draft_has_attachments` (the files would
        go with it: `attachments` cascades) and `draft_referenced` (another
        row points at it)."""
        import sqlite3

        from repositories.audit_repo import AuditRepository
        from repositories.correction_note_repo import CorrectionNoteRepository

        voucher = VoucherRepository.get(voucher_id)
        if voucher is None:
            raise DraftError(
                "draft_not_found",
                "No voucher with that id",
                details=f"voucher_id={voucher_id}",
            )
        if voucher.is_posted():
            raise DraftError(
                "draft_not_pending",
                "A posted voucher is never deleted; correct it in the B series",
                details=f"voucher_id={voucher_id}",
            )
        if VoucherRepository.count_attachments(voucher_id) > 0:
            raise DraftError(
                "draft_has_attachments",
                "The draft has attached files; remove them first",
                details=f"voucher_id={voucher_id}",
            )
        if ThreadDraftRepository.get(voucher_id) is not None:
            self.reject(voucher_id, actor=actor)
            return voucher
        try:
            with db.transaction():
                notes = CorrectionNoteRepository.unsuggest_for_voucher(
                    voucher_id, _commit=False
                )
                VoucherRepository.delete_draft(voucher_id, _commit=False)
                AuditRepository.log(
                    entity_type="voucher",
                    entity_id=voucher_id,
                    action="deleted",
                    actor=actor,
                    payload={
                        "series": voucher.series,
                        "date": voucher.date.isoformat(),
                        "description": voucher.description,
                        "correction_of": voucher.correction_of,
                        "correction_notes_reopened": notes,
                    },
                    _commit=False,
                )
        except sqlite3.IntegrityError as exc:
            raise DraftError(
                "draft_referenced",
                "Another record points at the draft; it cannot be discarded",
                details=f"voucher_id={voucher_id}: {exc}",
            )
        return voucher

    def _write_receipt(self, voucher: Voucher, *, actor: str) -> Optional[ThreadPost]:
        """The `receipt` post and `receipt_post_id`, in one transaction.
        `None` when another request wrote the receipt first."""
        draft = ThreadDraftRepository.get(voucher.id)
        if draft is None:
            return None
        corrects = (
            VoucherRepository.get(draft.correction_of)
            if draft.correction_of is not None
            else None
        )
        body = receipt_body(voucher, AccountRepository.get_all_as_dict(), corrects)
        from services.decision_service import DecisionService

        # After the posting's commit: this draft no longer waits (§8.2).
        traces = receipt_traces(
            voucher, DecisionService().count_waiting(draft.view_key), corrects
        )
        try:
            with db.transaction():
                post = ThreadRepository.add_post(
                    thread_id=draft.thread_id,
                    post_type="receipt",
                    actor=actor,
                    body=body,
                    traces=traces,
                    _commit=False,
                )
                ThreadDraftRepository.set_receipt(voucher.id, post.id, _commit=False)
        except ThreadDraftTransitionError:
            logger.info("Receipt for %s already written; skipped", voucher.id)
            return None
        return post

    @staticmethod
    def _record_correction(draft: ThreadDraft, voucher: Voucher, actor: str) -> None:
        """Step 2 of §8.1 for a correction, inside the posting's transaction.

        The history row gets the original, the posted B voucher and the
        corrected rows: the B draft's rows after the reversal, which is always
        the first `len(original.rows)` (§7.1). Its `correction_reason` is the
        description the human saw on the card and posted -- plus the note's
        text when the correction answers one, the human's own words. Raises
        on failure, so the posting rolls back (testfall 38).

        The note goes `pending -> suggested -> applied` here and not earlier:
        a note left `pending` at proposal time cannot be approved through the
        old page's `correction-notes/…/approve`, which would post the draft
        past these hooks (§7.3). A note closed meanwhile (dismissed,
        rejected, applied by another correction) refuses the posting with
        `correction_note_mismatch`: a posted correction must close its note.
        """
        from repositories.correction_note_repo import CorrectionNoteRepository
        from services.ledger import LedgerService

        original = VoucherRepository.get(draft.correction_of or "")
        if original is None:
            raise ValidationError(
                "voucher_not_found",
                "Original voucher not found",
                details=f"voucher_id={draft.correction_of}",
            )
        corrected_rows = [
            {
                "account": row.account_code,
                "debit": row.debit,
                "credit": row.credit,
                "description": row.description,
            }
            for row in voucher.rows[len(original.rows) :]
        ]
        reason = voucher.description
        note = None
        if draft.correction_note_id is not None:
            note = CorrectionNoteRepository.get(draft.correction_note_id)
            if note is not None:
                reason = f"{voucher.description} · notering: {note.note_text}"
        LedgerService().record_correction_history(
            original=original,
            correction=voucher,
            corrected_rows=corrected_rows,
            reason=reason,
            actor=actor,
            _commit=False,
        )

        if draft.correction_note_id is None:
            return
        if note is not None and note.status == "pending":
            note = CorrectionNoteRepository.set_suggested(
                note.id, voucher.id, _commit=False
            )
        if note is not None and note.status == "suggested":
            note = CorrectionNoteRepository.set_applied(note.id, _commit=False)
        if note is None or note.status != "applied":
            raise DraftError(
                "correction_note_mismatch",
                "The correction note is no longer open: the correction would "
                "leave it as it is",
                details=(
                    f"correction_note_id={draft.correction_note_id}, "
                    f"status={note.status if note else 'missing'}"
                ),
            )

    @staticmethod
    def _record_source_reference(draft: ThreadDraft, voucher: Voucher) -> None:
        """A row in `voucher_source_references` when the draft's
        `decision_id` is an `intake_link_basis.decision_id`:
        *voucher* has its underlag through
        the voucher that carries the link. Uncommitted, in the posting's
        transaction -- a failure rolls the posting back with it."""
        if draft.decision_id is None:
            return
        from domain.intake_link import VoucherSourceReference
        from repositories.intake_link_repo import (
            IntakeLinkRepository,
            VoucherSourceReferenceRepository,
        )

        basis = IntakeLinkRepository.get_by_decision(draft.decision_id)
        if basis is None:
            return
        VoucherSourceReferenceRepository.insert(
            VoucherSourceReference(
                voucher_id=voucher.id,
                intake_source_id=basis.intake_source_id,
                via_voucher_id=basis.voucher_id,
                decision_id=draft.decision_id,
            ),
            _commit=False,
        )

    @staticmethod
    def _link_traceability(draft: ThreadDraft, voucher: Voucher, actor: str) -> None:
        """Link the row's underlag and bank transactions to the posted
        voucher, `_commit=False`, exactly as `post_agent_voucher` does. The
        services run their own checks again; a refusal because the thing
        is already booked becomes `SourceAlreadyBookedError`, any other
        refusal a `DraftError` carrying the service's code."""
        from services.bank_inputs import BankInputError, BankInputService
        from services.intake import IntakeError, IntakeService

        intake = IntakeService()
        for source_id in draft.intake_source_ids:
            if source_id in draft.shared_intake_sources:
                try:
                    intake.link_shared_source(
                        source_id,
                        voucher.id,
                        known_voucher_ids=draft.shared_intake_sources[source_id],
                        actor=actor,
                        summary=voucher.description,
                        link_reason="thread_draft_posted_shared",
                        _commit=False,
                    )
                except IntakeError as exc:
                    if exc.code == "intake_already_linked":
                        known = draft.shared_intake_sources[source_id]
                        later = [
                            v
                            for v in intake.supported_vouchers(source_id)
                            if v not in known
                        ]
                        raise _already_booked(
                            "intake_source", source_id, later[0] if later else None
                        )
                    raise _not_linkable("intake_source", source_id, exc)
                continue
            try:
                intake.link_existing_voucher(
                    source_id=source_id,
                    voucher_id=voucher.id,
                    actor=actor,
                    summary=voucher.description,
                    link_reason="thread_draft_posted",
                    _commit=False,
                )
            except IntakeError as exc:
                link = IntakeRepository.get_link_by_source_id(source_id)
                if link is not None:
                    raise _already_booked("intake_source", source_id, link.voucher_id)
                raise _not_linkable("intake_source", source_id, exc)

        if not (draft.bank_input_ids or draft.bank_transaction_ids):
            return
        bank_inputs = BankInputService()
        try:
            bank_inputs.link_posted_voucher(
                voucher_id=voucher.id,
                bank_input_ids=draft.bank_input_ids,
                bank_transaction_ids=draft.bank_transaction_ids,
                actor=actor,
                _commit=False,
            )
        except BankInputError as exc:
            for transaction_id in draft.bank_transaction_ids:
                transaction = bank_inputs.bank.get_transaction(transaction_id)
                if transaction is not None and (
                    transaction.status == "booked"
                    or transaction.matched_voucher_id is not None
                ):
                    raise _already_booked(
                        "bank_transaction",
                        transaction_id,
                        transaction.matched_voucher_id,
                    )
            raise _not_linkable("bank_input", ",".join(draft.bank_input_ids), exc)

    # -- proposal (§5) ----------------------------------------------------

    def propose(
        self,
        thread: Thread,
        *,
        description: str,
        rows: Sequence[Mapping[str, Any]],
        date: Optional[DateType] = None,
        period_id: Optional[str] = None,
        footnote: Optional[str] = None,
        decision_id: Optional[str] = None,
        replaces_draft_id: Optional[str] = None,
        correction_of: Optional[str] = None,
        correction_note_id: Optional[str] = None,
        intake_source_ids: Sequence[str] = (),
        bank_input_ids: Sequence[str] = (),
        bank_transaction_ids: Sequence[str] = (),
        actor: str = "agent",
        idempotency_key: Optional[str] = None,
        comment: Optional[str] = None,
        valuta: Optional[Mapping[str, Any]] = None,
    ) -> dict:
        """Check (§5.3), then write draft, post and row in one transaction.

        With `idempotency_key` (the thread path's
        `thread:{thread_id}:{post_id}:{n}`, §5.5) the key is reserved under
        `FORESLA_VERIFIKATION_ENDPOINT` *before* the checks, so a turn run
        again after a crash replays the draft it already made -- even if the
        period has since been locked -- and completed inside the same
        transaction as the writes. A failure releases it.

        Returns the tool result: `draft_id`, `post_id`, `status`, `series`,
        `date`, `period_id`, `description`, `meta`, `consequence`,
        `decision_id`, `replaced_draft_id` (and `idempotent_replay: True` on
        a replay).
        """
        request = {
            "description": description,
            "rows": [dict(row) for row in rows],
            "date": date.isoformat() if date is not None else None,
            "period_id": period_id,
            "footnote": footnote,
            "decision_id": decision_id,
            "replaces_draft_id": replaces_draft_id,
            "correction_of": correction_of,
            "correction_note_id": correction_note_id,
            "intake_source_ids": list(intake_source_ids),
            "bank_input_ids": list(bank_input_ids),
            "bank_transaction_ids": list(bank_transaction_ids),
            "comment": comment,
            "valuta": dict(valuta) if valuta else None,
        }

        idempotency = IdempotencyService()
        if idempotency_key:
            outcome = idempotency.begin(
                key=idempotency_key,
                endpoint=FORESLA_VERIFIKATION_ENDPOINT,
                body={"thread_id": thread.id, **request},
                actor=actor,
            )
            if outcome.kind == IdempotencyOutcome.REPLAY:
                payload = dict(outcome.response_payload or {})
                payload["idempotent_replay"] = True
                return payload
            if outcome.kind == IdempotencyOutcome.MISMATCH:
                raise DraftError(
                    "idempotency_key_reuse",
                    "This proposal slot in the turn was already used for "
                    "different arguments",
                    details=outcome.original_fingerprint,
                )
            if outcome.kind == IdempotencyOutcome.IN_FLIGHT:
                raise DraftError(
                    "request_in_flight",
                    "Another attempt is already writing this proposal",
                )

        try:
            return self._propose(
                thread,
                request=request,
                date=date,
                actor=actor,
                idempotency=idempotency,
                idempotency_key=idempotency_key,
            )
        except Exception:
            if idempotency_key:
                idempotency.release(idempotency_key, FORESLA_VERIFIKATION_ENDPOINT)
            raise

    # -- internals ---------------------------------------------------------

    def _propose(
        self,
        thread: Thread,
        *,
        request: Dict[str, Any],
        date: Optional[DateType],
        actor: str,
        idempotency: IdempotencyService,
        idempotency_key: Optional[str],
    ) -> dict:
        correction: Optional[_Correction] = None
        if request["correction_of"] is not None:
            correction = self._check_correction(request)
            period, date = correction.period, correction.date
            series = _CORRECTION_SERIES
        else:
            if request["correction_note_id"] is not None:
                raise DraftError(
                    "correction_note_mismatch",
                    "correction_note_id belongs to a correction: give "
                    "correction_of too",
                    details=f"correction_note_id={request['correction_note_id']}",
                )
            if date is None or request["period_id"] is None:
                raise DraftError(
                    "draft_requires_date_and_period",
                    "A proposal without correction_of needs date and period_id",
                )
            period = self._open_period(request["period_id"])
            series = _SERIES
        accounts = AccountRepository.get_all_as_dict()
        self._check_decision(thread, request["decision_id"])
        self._check_replaceable(thread, request["replaces_draft_id"])
        shared = self._check_traceability(request)
        footnote = _with_shared_note(request["footnote"], shared)
        agent_rows: List[Dict[str, Any]] = request["rows"]
        # Migration 045: a foreign amount is converted at Riksbank's rate,
        # the settlement row must carry it, and the rate line leads the
        # comment the voucher keeps when it is posted.
        from services.exchange_rates import ExchangeRateService

        comment, _conversion = ExchangeRateService().apply(
            request.get("valuta"), agent_rows, request.get("comment")
        )

        # Deferred import (AGENTS.md: service-to-service imports wait until
        # the method runs).
        from services.ledger import LedgerService

        ledger = LedgerService()
        with db.transaction():
            # Both paths validate the whole voucher with
            # `validate_complete_voucher` -- the same `VoucherValidator` the
            # posting runs -- so an unbalanced or unknown-account proposal
            # raises with the validator's own code and, the transaction
            # rolling back, nothing written.
            if correction is not None:
                # §7.1: the reversal of the original, then the agent's rows.
                rows = ledger.reversal_rows(correction.original) + agent_rows
                voucher = ledger.create_correction(
                    original_voucher_id=correction.original.id,
                    correction_rows=rows,
                    actor="agent",
                    voucher_date=date,
                    description=request["description"],
                    _commit=False,
                    comment=comment,
                )
            else:
                rows = agent_rows
                voucher = ledger.create_voucher(
                    series=series,
                    date=date,
                    period_id=period.id,
                    description=request["description"],
                    rows_data=rows,
                    created_by="agent",
                    _commit=False,
                    comment=comment,
                )
            post = ThreadRepository.add_post(
                thread_id=thread.id,
                post_type="draft",
                actor=actor,
                body=draft_body(
                    draft_id=voucher.id,
                    title=request["description"],
                    series=series,
                    voucher_date=date,
                    rows=rows,
                    accounts=accounts,
                    footnote=footnote,
                    period=period,
                    decision_id=request["decision_id"],
                    correction=correction.line if correction is not None else None,
                    comment=comment,
                ),
                _commit=False,
            )
            ThreadDraftRepository.create(
                voucher_id=voucher.id,
                thread_id=thread.id,
                post_id=post.id,
                view_key=thread.view_key,
                decision_id=request["decision_id"],
                correction_of=request["correction_of"],
                correction_note_id=request["correction_note_id"],
                intake_source_ids=_unique(request["intake_source_ids"]),
                bank_input_ids=_unique(request["bank_input_ids"]),
                bank_transaction_ids=_unique(request["bank_transaction_ids"]),
                shared_intake_sources=shared,
                _commit=False,
            )
            replaced = request["replaces_draft_id"]
            if replaced is not None:
                # §6.2: row first (it guards `pending` itself), then the old
                # draft. No number was ever taken, so no gap is left.
                ThreadDraftRepository.mark_superseded(
                    replaced, voucher.id, _commit=False
                )
                VoucherRepository.delete_draft(replaced, _commit=False)

            result = {
                "draft_id": voucher.id,
                "post_id": post.id,
                "status": "pending",
                "series": series,
                "date": date.isoformat(),
                "period_id": period.id,
                "description": request["description"],
                "meta": post.body["meta"],
                "consequence": post.body["consequence"],
                "decision_id": request["decision_id"],
                "replaced_draft_id": replaced,
            }
            if idempotency_key:
                idempotency.complete(
                    key=idempotency_key,
                    endpoint=FORESLA_VERIFIKATION_ENDPOINT,
                    response_status=_HTTP_201_CREATED,
                    response_payload=result,
                    entity_type="voucher",
                    entity_id=voucher.id,
                    _commit=False,
                )
        return result

    @staticmethod
    def _check_correction(request: Mapping[str, Any]) -> "_Correction":
        """§7.4's checks, in order, before anything is written; returns the
        original and where §7.2 books its correction."""
        original_id = request["correction_of"]
        if request["date"] is not None or request["period_id"] is not None:
            raise DraftError(
                "correction_period_is_derived",
                "A correction's date and period are chosen by the server: "
                "leave date and period_id out",
                details=f"correction_of={original_id}",
            )
        original = VoucherRepository.get(original_id)
        if original is None:
            raise ValidationError(
                "voucher_not_found",
                "Original voucher not found",
                details=f"voucher_id={original_id}",
            )
        # A correction may itself be corrected (§7.4), as through `/correct`.
        if not original.is_posted():
            raise ValidationError(
                "not_posted",
                "Can only correct posted vouchers",
                details=f"voucher_id={original_id}",
            )

        note_id = request["correction_note_id"]
        if note_id is not None:
            from repositories.correction_note_repo import CorrectionNoteRepository

            note = CorrectionNoteRepository.get(note_id)
            if (
                note is None
                or note.voucher_id != original.id
                or note.status not in ("pending", "suggested")
            ):
                raise DraftError(
                    "correction_note_mismatch",
                    "The correction note is not an open note on the voucher "
                    "being corrected",
                    details=(
                        f"correction_note_id={note_id}, "
                        f"voucher_id={note.voucher_id if note else None}, "
                        f"status={note.status if note else 'missing'}"
                    ),
                )

        pending = ThreadDraftRepository.pending_for_correction_of(original.id)
        if pending is not None and pending.voucher_id != request["replaces_draft_id"]:
            raise DraftError(
                "correction_already_pending",
                "A proposal already corrects this voucher: replace it with "
                "replaces_draft_id instead",
                details=f"draft_id={pending.voucher_id}",
            )

        from services.ledger import LedgerService

        period, voucher_date = LedgerService().correction_target(original, _today())
        original_period = PeriodRepository.get_period(original.period_id)
        return _Correction(
            original=original,
            period=period,
            date=voucher_date,
            line=correction_line(original, original_period or period, period),
        )

    @staticmethod
    def _open_period(period_id: str) -> Period:
        period = PeriodRepository.get_period(period_id)
        if period is None:
            raise ValidationError(
                "period_not_found", "Period not found", f"period_id={period_id}"
            )
        if period.locked:
            locked_at = period.locked_at.isoformat() if period.locked_at else "okänt"
            raise DraftError(
                "period_locked",
                f"Period {period_name(period)} is locked - cannot propose "
                "vouchers in it",
                details=(
                    f"locked_by={period.locked_by or 'okänd'}, locked_at={locked_at}"
                ),
            )
        return period

    @staticmethod
    def _check_decision(thread: Thread, decision_id: Optional[str]) -> None:
        if decision_id is None:
            return
        decision = DecisionRepository.get(decision_id)
        if decision is None:
            raise DraftError(
                "decision_not_found",
                f"No decision with id {decision_id}",
                details=f"decision_id={decision_id}",
            )
        if decision.thread_id != thread.id:
            raise DraftError(
                "decision_not_in_thread",
                "The decision belongs to another thread",
                details=f"decision_id={decision_id}",
            )
        if decision.status == "superseded":
            raise DraftError(
                "decision_superseded",
                "The decision is no longer current",
                details=f"decision_id={decision_id}",
            )
        if decision.status == "open":
            raise DraftError(
                "decision_still_open",
                "A proposal follows an answer, it does not replace one",
                details=f"decision_id={decision_id}",
            )

    @staticmethod
    def _check_replaceable(thread: Thread, replaces_draft_id: Optional[str]) -> None:
        if replaces_draft_id is None:
            return
        existing = ThreadDraftRepository.get(replaces_draft_id)
        if (
            existing is None
            or existing.thread_id != thread.id
            or existing.status != "pending"
        ):
            state = existing.status if existing is not None else "missing"
            raise DraftError(
                "draft_not_replaceable",
                "replaces_draft_id is not a pending draft in this thread",
                details=f"draft_id={replaces_draft_id}, status={state}",
            )

    @staticmethod
    def _check_traceability(request: Mapping[str, Any]) -> Dict[str, List[str]]:
        """The checks a direct posting runs on the same ids
        (`services/voucher_posting.post_agent_voucher`), so a proposal never
        carries ids its posting would refuse. They are run again at posting
        time: a source can be taken in between.

        One difference (migration 044): an underlag that already supports
        vouchers -- a loan agreement, an annual invoice -- may be proposed
        for one more, since a human presses the card. Returned as
        ``{source_id: [voucher_id, ...]}``, the vouchers it supports now;
        the card names them and the press links only past those."""
        from services.bank_inputs import BankInputService
        from services.intake import IntakeService
        from services.intake_link import IntakeLinkService

        intake = IntakeService()
        shared: Dict[str, List[str]] = {}
        fresh: List[str] = []
        for source_id in _unique(request["intake_source_ids"]):
            supported = intake.supported_vouchers(source_id)
            if (
                supported
                and intake.get_source(source_id).status != IntakeStatus.DELETED
            ):
                shared[source_id] = supported
                continue
            intake.ensure_source_ready_for_voucher_link(source_id)
            fresh.append(source_id)
        # The posting's stop, for the proposal
        # too. Not run again when the proposal is posted.
        IntakeLinkService.ensure_not_matching_posted(fresh)
        bank_inputs = BankInputService()
        bank_inputs.ensure_transactions_available(
            _unique(request["bank_input_ids"]),
            _unique(request["bank_transaction_ids"]),
        )
        bank_inputs.ensure_transactions_agree(
            list(request["rows"]), _unique(request["bank_transaction_ids"])
        )
        return shared


@dataclass
class _Correction:
    """A checked correction proposal: the original, the period and date
    §7.2 books it in, and the consequence's correction line."""

    original: Voucher
    period: Period
    date: DateType
    line: str


def _with_shared_note(
    footnote: Optional[str], shared: Mapping[str, Sequence[str]]
) -> Optional[str]:
    """The card's footnote, with the server's line for each underlag that
    already supports vouchers (migration 044): the human pressing the card
    must see that the underlag is booked already, and where."""
    if not shared:
        return footnote
    numbers = VoucherRepository.numbers_for([v for ids in shared.values() for v in ids])
    lines = []
    for source_id, voucher_ids in shared.items():
        source = IntakeRepository.get_source(source_id)
        name = source.original_filename if source is not None else source_id
        named = ", ".join(
            f"{numbers[v][0]}-{numbers[v][1]}" if v in numbers else v
            for v in voucher_ids
        )
        lines.append(f"Underlaget {name} styrker redan {named}.")
    note = " ".join(lines)
    return f"{footnote} {note}" if footnote else note


def _unique(values: Sequence[str]) -> List[str]:
    return list(dict.fromkeys(values))


def _already_booked(
    source_kind: str, source_id: str, voucher_id: Optional[str]
) -> SourceAlreadyBookedError:
    booked = VoucherRepository.get(voucher_id) if voucher_id else None
    return SourceAlreadyBookedError(
        source_kind=source_kind,
        source_id=source_id,
        voucher_id=voucher_id,
        voucher_number=(
            voucher_label(booked)
            if booked is not None and booked.number is not None
            else None
        ),
    )


def _not_linkable(source_kind: str, source_id: str, exc: Any) -> DraftError:
    return SourceNotLinkableError(source_kind=source_kind, source_id=source_id, exc=exc)


def _needs_error_post(draft: ThreadDraft, code: str) -> bool:
    """§9.1: pending, and no post yet for this code."""
    if draft.status != "pending":
        return False
    return not (draft.last_error_code == code and draft.last_error_post_id)


__all__ = [
    "DRAFT_LIST_STATUSES",
    "DraftError",
    "DraftListItem",
    "DraftService",
    "FORESLA_VERIFIKATION_ENDPOINT",
    "SourceAlreadyBookedError",
    "SourceNotLinkableError",
    "correction_line",
    "draft_body",
    "draft_consequence",
    "draft_meta",
    "period_name",
    "posting_error_body",
    "receipt_body",
    "receipt_traces",
    "voucher_label",
]

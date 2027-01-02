"""Domain models for the accounting system."""

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional

from domain.types import (
    AccountType,
    AuditAction,
    BankInputStatus,
    IntakeSourceType,
    IntakeStatus,
    VoucherSeries,
    VoucherStatus,
)


@dataclass
class FiscalYear:
    """Räkenskapsår (accounting year)."""

    id: str
    start_date: date
    end_date: date
    locked: bool = False
    locked_at: Optional[datetime] = None
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class Period:
    """Redovisningsperiod (accounting period - typically monthly)."""

    id: str
    fiscal_year_id: str
    year: int
    month: int
    start_date: date
    end_date: date
    locked: bool = False
    locked_at: Optional[datetime] = None
    locked_by: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class Account:
    """Konto (chart of accounts - BAS 2026)."""

    code: str  # e.g., "1510"
    name: str
    account_type: AccountType
    vat_code: Optional[str] = None  # e.g., "MP1" for 25% VAT
    sru_code: Optional[str] = None  # Skatteverkets rapporteringskoder
    active: bool = True
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class VoucherRow:
    """Konteringsrad (accounting row in a voucher)."""

    id: str
    voucher_id: str
    account_code: str
    debit: int = 0  # In öre (1 kr = 100)
    credit: int = 0  # In öre
    description: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)


@dataclass(frozen=True)
class VoucherRef:
    """Another voucher as the list names it: `B-7`. Derived by the repository, never stored."""

    id: str
    series: str
    number: Optional[int]


@dataclass(frozen=True)
class UnderlagWaiver:
    """A human's approval of a posted voucher without underlag (migration
    051). `reason` is `later` (the underlag arrives after the posting and is
    still matched then) or `none` (the voucher is its own document: an
    accrual, a depreciation). Current while `revoked_at` is None."""

    id: str
    voucher_id: str
    reason: str
    note: Optional[str]
    waived_by: str
    created_at: datetime
    revoked_at: Optional[datetime] = None
    revoked_by: Optional[str] = None

    @property
    def is_current(self) -> bool:
        return self.revoked_at is None


@dataclass(frozen=True)
class ReviewReport:
    """An uploaded granskningsrapport (migration 055, docs/granskning.md).
    `id` is the reviewing agent's own UUID; `uploaded_by` is the credential
    that uploaded it: `review_key`, `api_key` or a username."""

    id: str
    fiscal_year_id: str
    reviewer_agent: str
    reviewer_model: str
    instruction_sha256: str
    summary_markdown: str
    uploaded_by: str
    uploaded_at: datetime


@dataclass(frozen=True)
class ReviewFinding:
    """An anmärkning in a review report, at `position` in the report.
    `voucher_ids` are posted vouchers in the report's fiscal year."""

    id: str
    report_id: str
    position: int
    severity: str
    area: str
    title: str
    description: str
    rule: Optional[str] = None
    amount_ore: Optional[int] = None
    suggested_correction: Optional[str] = None
    voucher_ids: List[str] = field(default_factory=list)


@dataclass
class Voucher:
    """Verifikation (accounting voucher - BFL §5 kap 6)."""

    id: str
    series: VoucherSeries  # A or B (B for corrections)
    number: Optional[int]  # None until posted
    date: date
    period_id: str
    description: str
    status: VoucherStatus = VoucherStatus.DRAFT
    fiscal_year_id: Optional[str] = None
    rows: List[VoucherRow] = field(default_factory=list)
    correction_of: Optional[str] = (
        None  # Reference to original voucher if this is a correction
    )
    created_at: datetime = field(default_factory=datetime.now)
    created_by: str = "system"
    posted_at: Optional[datetime] = None
    # Free text beside `description` (migration 045): what the agent wants a
    # reader to know, e.g. the exchange rate a foreign amount was converted
    # at. Written at creation; a posted voucher's never changes.
    comment: Optional[str] = None
    # Derived by the repository, never stored. None on a
    # voucher that was built in memory rather than read back.
    missing_attachment: Optional[bool] = None
    age_days: Optional[int] = None
    # Derived (domain/statement_coverage.py): the statement accounts -- 1630,
    # 1900-1989 -- whose rows still lack a linked bank transaction, while the
    # voucher lacks underlag. Empty for a purchase: its underlag is a receipt.
    missing_statement_accounts: List[str] = field(default_factory=list)
    # Derived from vouchers.correction_of:
    # the posted correction of this voucher, and the voucher this one corrects.
    corrected_by: Optional[VoucherRef] = None
    corrects: Optional[VoucherRef] = None
    # Derived from voucher_source_references:
    # the posted voucher that has its underlag through this one's link --
    # A-121 on A-118.
    referenced_by: Optional[VoucherRef] = None
    # Derived: how many posted corrections point at this voucher.
    correction_count: int = 0
    # Derived from voucher_underlag_waivers (migration 051): the current
    # approval to stand without underlag, which takes the voucher out of
    # `missing_attachment`.
    underlag_waiver: Optional[UnderlagWaiver] = None

    def is_posted(self) -> bool:
        """Check if voucher is posted (varaktighet - immutable)."""
        return self.status == VoucherStatus.POSTED

    def is_draft(self) -> bool:
        """Check if voucher is still in draft status."""
        return self.status == VoucherStatus.DRAFT

    def is_balanced(self) -> bool:
        """Validate that debit = credit (BFL balansräkning requirement)."""
        total_debit = sum(row.debit for row in self.rows)
        total_credit = sum(row.credit for row in self.rows)
        return total_debit == total_credit

    def get_total_debit(self) -> int:
        """Get total debit amount in öre."""
        return sum(row.debit for row in self.rows)

    def get_total_credit(self) -> int:
        """Get total credit amount in öre."""
        return sum(row.credit for row in self.rows)


@dataclass
class AuditLogEntry:
    """Behandlingshistorik (audit log entry)."""

    id: str
    entity_type: str  # voucher, period, account, etc
    entity_id: str
    action: AuditAction
    actor: str  # User ID or "system"
    payload: Optional[dict] = None  # JSON with before/after values
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class IntakeSource:
    """Uploaded voucher source material before a voucher exists."""

    id: str
    source_type: Optional[IntakeSourceType]
    status: IntakeStatus
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    stored_path: str
    explanation: Optional[str] = None
    agent_guidance: Optional[str] = None
    uploaded_by: str = "system"
    uploaded_at: datetime = field(default_factory=datetime.now)
    deleted_at: Optional[datetime] = None
    deleted_by: Optional[str] = None


@dataclass
class IntakeProcessingAttempt:
    """Agent processing attempt for an intake source."""

    id: str
    intake_source_id: str
    status: IntakeStatus
    summary: str
    warnings: Optional[List[str]] = None
    error_detail: Optional[str] = None
    voucher_id: Optional[str] = None
    actor: str = "system"
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class VoucherIntakeSource:
    """Traceability link between a posted voucher and intake source material."""

    id: str
    voucher_id: str
    intake_source_id: str
    linked_by: str
    linked_at: datetime = field(default_factory=datetime.now)
    link_reason: Optional[str] = None
    # Set when the link has been undone (`voucher_intake_unlinks`, migration
    # 034); `None` for a current link.
    unlinked_at: Optional[datetime] = None
    unlinked_by: Optional[str] = None
    unlink_reason: Optional[str] = None

    @property
    def is_current(self) -> bool:
        return self.unlinked_at is None


@dataclass
class BankInput:
    """Uploaded bank CSV source material before agent voucher posting."""

    id: str
    bank_connection_id: str
    status: BankInputStatus
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    stored_path: str
    uploaded_by: str
    uploaded_at: datetime = field(default_factory=datetime.now)
    detected_format: Optional[str] = None
    imported_count: int = 0
    skipped_count: int = 0
    parse_error: Optional[str] = None
    processed_at: Optional[datetime] = None


@dataclass
class BankInputTransactionLink:
    """Traceability link between a bank input and imported bank transaction."""

    id: str
    bank_input_id: str
    bank_transaction_id: str
    linked_at: datetime = field(default_factory=datetime.now)


@dataclass
class VoucherBankInput:
    """Traceability link between a posted voucher and uploaded bank input."""

    id: str
    voucher_id: str
    bank_input_id: str
    linked_by: str
    linked_at: datetime = field(default_factory=datetime.now)


@dataclass
class VoucherBankTransaction:
    """Traceability link between a posted voucher and used bank transaction."""

    id: str
    voucher_id: str
    bank_transaction_id: str
    linked_by: str
    linked_at: datetime = field(default_factory=datetime.now)


@dataclass
class CorrectionHistory:
    """Historik över bokföringskorrigeringar."""

    id: str
    original_voucher_id: str
    corrected_voucher_id: Optional[str] = None
    original_data: Optional[dict] = None
    corrected_data: Optional[dict] = None
    change_type: Optional[str] = (
        None  # 'account', 'amount', 'description', 'vat_code', 'multiple'
    )
    was_successful: Optional[bool] = None
    corrected_by: Optional[str] = None
    correction_reason: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class CorrectionNote:
    """User correction note driving an agent-suggested B-series draft."""

    id: str
    voucher_id: str
    note_text: str
    status: str = "pending"  # pending, suggested, applied, dismissed, rejected
    suggested_voucher_id: Optional[str] = None
    rejection_reason: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    created_by: str = "system"
    updated_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None


@dataclass
class IdempotencyKey:
    """A client's claim on one irreversible write.

    Not accounting material: these rows protect vouchers, they are not vouchers.
    The audit trail is `audit_log`, never this table.
    """

    key: str
    endpoint: str
    request_fingerprint: str
    state: str  # in_flight, completed
    actor: str
    response_status: Optional[int] = None
    response_body: Optional[str] = None
    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    completed_at: Optional[datetime] = None


@dataclass
class AgentRun:
    """One pass of the agent runtime over the intake queue.

    Mirrors `agent_runs` (migration 024). `model` and `protocol` travel with
    the run rather than living in config, because model selection is per
    conversation.
    """

    id: str
    trigger: str  # 'schedule' | 'manual' | 'thread' | 'invoice_form'
    status: str  # 'running' | 'completed' | 'failed' | 'abandoned'
    started_at: datetime
    model: str
    protocol: str  # 'messages' | 'chat'
    finished_at: Optional[datetime] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_ore: int = 0
    items_seen: int = 0
    items_posted: int = 0
    items_abstained: int = 0
    last_error: Optional[str] = None


@dataclass
class AgentRunEvent:
    """One row of `agent_run_events` — not the audit trail.

    `audit_log` is the accounting audit trail and never changes; these rows
    exist so `GET /agent/status` can show current activity and so `tradar`
    can later render the same events as thread posts.
    """

    id: str
    run_id: str
    seq: int
    kind: str  # 'item_started'|'tool_call'|'tool_result'|'posted'|'abstained'|'error'|'text'
    payload_json: str
    created_at: datetime
    source_id: Optional[str] = None
    voucher_id: Optional[str] = None


@dataclass
class Thread:
    """One conversation, bound to a view and a fiscal year.

    `README.md`: "Chatten hör till vyn, inte till appen." `view_key` is the
    view and nothing else — no company prefix (decision §12.2, single-tenant).
    One thread per `(view_key, fiscal_year_id)` (decision §12.3), pinned by a
    unique constraint in migration 025 rather than by convention here.

    A thread has no model of its own: every turn runs on the one global
    choice (`services/llm_selection.py`), and `agent_runs.model` per run is
    what makes a change mid-thread visible afterwards (§12.4).
    """

    id: str
    view_key: str
    fiscal_year_id: str
    created_at: datetime = field(default_factory=datetime.now)
    #: The conversation's reset boundary (migration 034): the highest `seq`
    #: in the thread when the human last reset it. Only posts after it go
    #: into the thread window; the older ones stay in the thread, unchanged.
    #: 0 = never reset.
    context_from_seq: int = 0
    context_reset_at: Optional[datetime] = None


@dataclass
class ThreadPost:
    """One post in a thread — what the human saw, in the order she saw it.

    Not the audit trail: `audit_log` is. Nothing
    here is ever modified or deleted; a correction is a new post. A streaming
    `agent_text` is written once, when the turn is done — the deltas along the
    way only travel over SSE and are never stored per character (§4).

    `body` carries the type's payload (the shape per type is §6.2), `traces`
    the `SparChip` row, and `run_id` binds an agent post to the run that
    produced it.
    """

    id: str
    thread_id: str
    seq: int
    type: str  # one of THREAD_POST_TYPES
    actor: str  # 'agent' or the user's name
    body: dict
    created_at: datetime = field(default_factory=datetime.now)
    traces: Optional[List[dict]] = None
    run_id: Optional[str] = None


@dataclass
class DecisionOption:
    """One row an agent laid out under a decision.

    `decision_options` is its own table, not JSON packed onto `decisions`:
    the `option_id` an answer names must check against what was actually
    laid out, and `position` carries the order the options were shown in —
    part of the contract, since the last option is always a way out (§6.3).
    """

    id: str
    decision_id: str
    position: int
    title: str
    rationale: str
    account: Optional[str] = None
    amount_ore: Optional[int] = None
    recommended: bool = False
    is_exit: bool = False

    @property
    def changes_the_books(self) -> bool:
        """Whether choosing this option would write a ledger row.

        `account` set **and** `amount_ore` non-zero. This is derived from
        the option's own fields, not a second flag the agent has to
        remember to set — which is exactly what makes the escalation
        invariant testable in code instead of dependent on the prompt
        having been followed.
        """
        return (
            self.account is not None
            and self.amount_ore is not None
            and bool(self.amount_ore)
        )


@dataclass
class Decision:
    """A question the agent stopped to ask, tracked from open to closed.

    `thread_posts` are never modified, so "answered"
    cannot live as a column on the post that showed the question — that's
    the entire reason this table, and this class, exist. `options` is filled
    in by `DecisionRepository.get`/`.list_decisions`, sorted by `position`;
    nothing outside `repositories/decision_repo.py` writes SQL against
    `decision_options`.
    """

    id: str
    thread_id: str
    post_id: str
    view_key: str
    kind: str  # 'abstention' | 'approval'
    status: str  # 'open' | 'answered' | 'superseded'
    title: str
    reason: str
    consequence: str
    amount_ore: Optional[int] = None
    source_kind: Optional[str] = None
    source_id: Optional[str] = None
    source_date: Optional[date] = None
    created_at: datetime = field(default_factory=datetime.now)
    answered_at: Optional[datetime] = None
    answered_by: Optional[str] = None
    answer_option_id: Optional[str] = None
    answer_text: Optional[str] = None
    answer_post_id: Optional[str] = None
    reminded_at: Optional[datetime] = None
    options: list[DecisionOption] = field(default_factory=list)

    def age_days(self, today: Optional[date] = None) -> int:
        """Days since `created_at`, never negative.

        Counted in the domain, never in SQL — the same stance as
        `Invoice.counts_as_overdue` in `domain/invoice_models.py`, so the
        rule (and the reminder at seven days, §6.5) is testable without a
        database. `today` defaults to `date.today()`; a caller passes it
        explicitly to keep a test deterministic.
        """
        as_of = today if today is not None else date.today()
        return max((as_of - self.created_at.date()).days, 0)


@dataclass
class ThreadDraft:
    """A draft voucher proposed in a thread, tracked until it is posted or
    replaced.

    `voucher_id` is the draft's `vouchers.id`, but not a foreign key: a
    superseded or rejected draft is deleted while this row stays (§6.2).
    `status` moves only from `pending` to `posted`, `superseded` or
    `rejected` (migration 052), which
    `ThreadDraftRepository` enforces; nothing outside
    `repositories/thread_draft_repo.py` writes SQL against `thread_drafts`.
    """

    voucher_id: str
    thread_id: str
    post_id: str
    view_key: str
    status: str = "pending"  # 'pending' | 'posted' | 'superseded' | 'rejected'
    decision_id: Optional[str] = None
    correction_of: Optional[str] = None
    correction_note_id: Optional[str] = None
    replaced_by: Optional[str] = None
    rejected_at: Optional[datetime] = None
    rejected_by: Optional[str] = None
    posted_at: Optional[datetime] = None
    receipt_post_id: Optional[str] = None
    last_error_code: Optional[str] = None
    last_error_post_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)
    # Migration 029: what a posting of this draft must link (§5.2). Links
    # are only ever written against a posted voucher, so the ids wait here.
    intake_source_ids: List[str] = field(default_factory=list)
    bank_input_ids: List[str] = field(default_factory=list)
    bank_transaction_ids: List[str] = field(default_factory=list)
    # Migration 044: an underlag in `intake_source_ids` that already
    # supported vouchers when the card was proposed, and which. The card
    # says so, and the human's press is the basis for the further link; a
    # link made after the proposal is not covered by it.
    shared_intake_sources: Dict[str, List[str]] = field(default_factory=dict)


@dataclass
class InvoiceProposal:
    """An invoice draft proposed in a thread, tracked until it is issued,
    replaced or rejected.

    One row per `invoice_drafts.id`: a change is a new draft that replaces
    this one (`replaced_by`), never an edit in place. `status` moves only out
    of `pending`, which `InvoiceProposalRepository` enforces.
    """

    draft_id: str
    thread_id: str
    post_id: str
    view_key: str
    status: str = "pending"  # 'pending' | 'issued' | 'superseded' | 'rejected'
    decision_id: Optional[str] = None
    replaced_by: Optional[str] = None
    invoice_id: Optional[str] = None
    issued_at: Optional[datetime] = None
    receipt_post_id: Optional[str] = None
    last_error_code: Optional[str] = None
    last_error_post_id: Optional[str] = None
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class AbstentionCard:
    """An abstention in the intake pass laid out as a decision card with
    alternatives (`registrera_avstaende` with `options`, migration 060), and
    the underlag waiting on it. `guidance` maps each alternative's option id
    to what the pass is told when that alternative is pressed. `status` moves
    only out of `pending`: `answered` (an alternative or free text: the
    underlag are back in the queue), `declined` (the way out) or `superseded`
    (the card was dismissed)."""

    id: str
    decision_id: str
    exit_option_id: str
    thread_id: str
    status: str
    created_by: str
    created_at: datetime
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    guidance: Dict[str, str] = field(default_factory=dict)
    source_ids: List[str] = field(default_factory=list)


@dataclass
class FiscalYearProposal:
    """A new fiscal year proposed as a decision card in a thread
    (`foresla_rakenskapsar`, migration 041), and the underlag waiting on it.
    `status` moves only out of `pending`: to `created` when the human picks
    the card's create option, `declined` on any other option, `superseded`
    when a new card replaces one answered in free text."""

    id: str
    decision_id: str
    create_option_id: str
    thread_id: str
    start_date: date
    end_date: date
    document_date: date
    status: str
    created_by: str
    created_at: datetime
    fiscal_year_id: Optional[str] = None
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    source_ids: List[str] = field(default_factory=list)


@dataclass
class CompanyInfoProposal:
    """Company details proposed as a decision card in a thread
    (`foresla_bolagsinformation`, migration 042). `fill_values` go into fields
    still empty at the press; `overwrite_values` replace a stored value and are
    written only on the overwrite option. `status` moves only out of
    `pending`: `applied`, `declined` or `superseded` (a new proposal)."""

    id: str
    decision_id: str
    thread_id: str
    status: str
    created_by: str
    created_at: datetime
    fill_option_id: Optional[str] = None
    overwrite_option_id: Optional[str] = None
    fill_values: Dict[str, str] = field(default_factory=dict)
    overwrite_values: Dict[str, str] = field(default_factory=dict)
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None


@dataclass
class PayrollBookingProposal:
    """A payslip's or an AGI month's booking proposed as a decision card in a
    thread (`foresla_lonebokforing`, migration 043).
    A `payslip` proposal carries the payslip and the bank transaction that
    paid it; an `agi` one (no longer raised: the agent books an AGI from its
    kvittens with `bokfor_agi`) the month and the vouchers' date. `status` moves only out of `pending`: `booked` on the book option,
    `declined` on any other, `superseded` by a new card for the same thing,
    `failed` when the books changed under the card before the press."""

    id: str
    decision_id: str
    thread_id: str
    kind: str
    book_option_id: str
    status: str
    created_by: str
    created_at: datetime
    payslip_id: Optional[str] = None
    bank_transaction_id: Optional[str] = None
    agi_year: Optional[int] = None
    agi_month: Optional[int] = None
    voucher_date: Optional[date] = None
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None


@dataclass
class BokslutEntry:
    """A closing entry laid out as a card in the Bokslut thread
    (`foresla_bokslutsposter`, migration 058): a draft (`voucher_id`) or the
    periodiseringsfond choice (`decision_id`, its set-aside option and the
    amount the card showed). Append-only: whether it is still pending is
    read from the draft or the decision."""

    id: str
    fiscal_year_id: str
    kind: str
    created_by: str
    created_at: datetime
    voucher_id: Optional[str] = None
    decision_id: Optional[str] = None
    set_aside_option_id: Optional[str] = None
    amount_ore: Optional[int] = None

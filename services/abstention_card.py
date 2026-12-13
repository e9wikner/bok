"""An abstention in the intake pass laid out as a decision with alternatives.

When the pass cannot book an underlag on its own it abstains
(`registrera_avstaende`). With `options` -- 2-3 concrete ways to book it,
each with the guidance the pass is to follow -- the abstention is no longer
just a `failed` row a human has to answer in their own words: the server
raises a decision card in the current fiscal year's Verifikationer thread
with those alternatives and, last, a way out. The underlag waits on the card:
it stays `pending` but is out of the pass's queue until the card is answered
(`repositories/intake_repo.py`), the same as an underlag waiting on a
fiscal-year card (`services/fiscal_year_proposal.py`).

A similar abstention -- the same question about another underlag, say the
same sender and the same reason -- joins the pending card
(`join_decision_id`) instead of raising another, so one answer covers them
all. The pass sees the pending cards in its user turn (`pending_cards_text`).

The press (`on_decision_answered`, called by `POST /decisions/{id}/answer`
after the answer has committed):

- an alternative -> the waiting underlag are back in the queue, and the pass
  reads the alternative's guidance in its user turn (`status_line`) and books
  them, without the human writing anything;
- free text -> the same, with the human's own words as the guidance;
- the way out -> the waiting underlag are recorded as failed with the agent's
  own reason, as an abstention without alternatives is, so they stay in the
  decision queue with `Försök igen` and `Svara agenten`.

Nothing here books: the pass does, from the underlag, after the press. A
dismissed card (`Avfärda`) releases its underlag to `skipped`
(`services/decision_service.py::_release_waiting_card`).

Layering (AGENTS.md): no SQL here, no HTTP.
"""

import logging
from typing import Any, Dict, List, Mapping, Optional, Sequence

from config import settings
from db.database import db
from domain.models import AbstentionCard, Decision, IntakeSource, ThreadPost
from domain.types import IntakeStatus
from domain.validation import ValidationError
from repositories.abstention_card_repo import AbstentionCardRepository
from repositories.decision_repo import DecisionRepository
from repositories.intake_repo import IntakeRepository
from repositories.thread_repo import ThreadRepository

logger = logging.getLogger(__name__)

MIN_OPTIONS = 2
MAX_OPTIONS = 3

EXIT_OPTION_TITLE = "Inget av dem"
EXIT_OPTION_RATIONALE = (
    "Inget bokförs. Underlaget står kvar som avstående, och du kan svara "
    "agenten med egna ord."
)

_CONSEQUENCE = (
    "Inget är bokfört från underlaget ännu. Väljer du ett alternativ går "
    "underlaget tillbaka i kön med det som vägledning, och agenten bokför det."
)

#: How many pending cards the pass's user turn lists at most.
_PENDING_CARDS_IN_TURN = 10


class _DecisionClosed(Exception):
    """The card's decision was answered or dismissed before the underlag
    could wait on it."""


def _ensure_still_open(decision_id: str) -> None:
    decision = DecisionRepository.get(decision_id)
    if decision is None or decision.status != "open":
        raise _DecisionClosed(decision_id)


class AbstentionCardService:
    # -- the tool ----------------------------------------------------------

    def abstain(
        self,
        *,
        source_id: str,
        summary: str,
        error_detail: str,
        options: Sequence[Mapping[str, Any]] = (),
        join_decision_id: Optional[str] = None,
        warnings: Optional[List[str]] = None,
        actor: str,
    ) -> Dict[str, Any]:
        """Lay out the abstention on *source_id* as a card, or join the
        pending card *join_decision_id*. The underlag waits on the card."""
        from services.intake import IntakeService

        intake = IntakeService()
        if not summary or not summary.strip():
            raise ValidationError("missing_summary", "An abstention needs a summary")
        if not error_detail or not error_detail.strip():
            raise ValidationError(
                "missing_error_detail", "An abstention needs an error_detail"
            )
        source = intake.ensure_source_ready_for_voucher_link(source_id)
        if IntakeRepository.is_in_a_thread(source_id):
            raise ValidationError(
                "intake_in_thread",
                "The underlag belongs to a thread; ask there with be_om_beslut",
                f"source_id={source_id}",
            )
        if AbstentionCardRepository.pending_for_source(source_id) is not None:
            raise ValidationError(
                "abstention_card_pending",
                "The underlag already waits on an abstention card",
                f"source_id={source_id}",
            )

        if join_decision_id is not None:
            if options:
                raise ValidationError(
                    "invalid_tool_arguments",
                    "Give options or join_decision_id, not both",
                    f"join_decision_id={join_decision_id}",
                )
            return self._join(
                join_decision_id, source, summary, error_detail, warnings, actor
            )

        guidance = self._check_options(options)
        from services.fiscal_year_proposal import FiscalYearProposalService

        thread = FiscalYearProposalService._vouchers_thread()
        seq_before = ThreadRepository.last_seq(thread.id)
        decision = self._raise_card(
            thread, source, summary, error_detail, options, actor
        )
        try:
            with db.transaction():
                card_id = AbstentionCardRepository.create(
                    decision_id=decision.id,
                    exit_option_id=decision.options[-1].id,
                    thread_id=thread.id,
                    guidance={
                        option.id: text
                        for option, text in zip(decision.options, guidance)
                    },
                    created_by=actor,
                    _commit=False,
                )
                self._wait(card_id, source, summary, error_detail, warnings, actor)
                # The decision committed in its own transaction, so it could
                # have been answered or dismissed before the row above
                # existed, and that press found no card to act on. Read it
                # again inside this write transaction: SQLite has one writer,
                # so a press either shows here or comes after the commit and
                # finds the card.
                _ensure_still_open(decision.id)
        except _DecisionClosed:
            # Nothing of the card was written; the press already happened.
            # The abstention stands as one without alternatives, so the
            # underlag is not left waiting on a card nobody can answer.
            attempt = intake.record_failed(
                source_id,
                summary=summary,
                error_detail=error_detail,
                actor=actor,
                warnings=warnings,
            )
            return {
                "source_id": source_id,
                "status": attempt.status.value,
                "decision_id": decision.id,
                "summary": attempt.summary,
                "next": "Beslutet stängdes innan underlaget hann vänta på det. "
                "Avståendet är registrerat utan alternativ. Avsluta.",
            }
        except Exception:
            # The card and its row are two transactions (DecisionService owns
            # its own): a card without its row could be pressed to no effect.
            from services.decision_service import DecisionService

            DecisionService().supersede(decision.id)
            raise

        from services.thread_stream import publish_posts

        publish_posts(ThreadRepository.list_posts(thread.id, since=seq_before))
        card = AbstentionCardRepository.get(card_id)
        assert card is not None
        return self._result(card, source_id, joined=False)

    def _join(
        self,
        decision_id: str,
        source: IntakeSource,
        summary: str,
        error_detail: str,
        warnings: Optional[List[str]],
        actor: str,
    ) -> Dict[str, Any]:
        card = AbstentionCardRepository.get_by_decision(decision_id)
        decision = DecisionRepository.get(decision_id)
        if (
            card is None
            or card.status != "pending"
            or decision is None
            or decision.status != "open"
        ):
            raise ValidationError(
                "abstention_card_not_open",
                "join_decision_id must name a pending abstention card",
                f"join_decision_id={decision_id} -- lägg fram egna alternativ "
                "med options i stället.",
            )
        try:
            with db.transaction():
                self._wait(card.id, source, summary, error_detail, warnings, actor)
                # Same race as in `abstain`: answered since the check above.
                _ensure_still_open(decision.id)
                post = self._joined_post(card, decision, source, error_detail, actor)
        except _DecisionClosed:
            raise ValidationError(
                "abstention_card_not_open",
                "join_decision_id must name a pending abstention card",
                f"join_decision_id={decision_id} -- lägg fram egna alternativ "
                "med options i stället.",
            )
        from services.thread_stream import publish_posts

        publish_posts([post])
        stored = AbstentionCardRepository.get(card.id)
        assert stored is not None
        return self._result(stored, source.id, joined=True)

    @staticmethod
    def _joined_post(
        card: AbstentionCard,
        decision: Decision,
        source: IntakeSource,
        error_detail: str,
        actor: str,
    ) -> ThreadPost:
        return ThreadRepository.add_post(
            thread_id=card.thread_id,
            post_type="agent_text",
            actor=actor,
            body={
                "text": (
                    f"Samma fråga gäller också {source.original_filename}: "
                    f"{error_detail.strip()} Svaret på "
                    f'"{decision.title}" gäller båda.'
                ),
                "decision_id": decision.id,
            },
            _commit=False,
        )

    @staticmethod
    def _wait(
        card_id: str,
        source: IntakeSource,
        summary: str,
        error_detail: str,
        warnings: Optional[List[str]],
        actor: str,
    ) -> None:
        """The underlag waits on the card: the attempt is recorded as the
        abstention it is, and the source stays `pending`, out of the queue
        while the card is pending. Inside the caller's transaction."""
        AbstentionCardRepository.add_source(
            card_id,
            source.id,
            summary=summary.strip(),
            error_detail=error_detail.strip(),
            created_by=actor,
            _commit=False,
        )
        IntakeRepository.record_attempt(
            intake_source_id=source.id,
            status=IntakeStatus.FAILED.value,
            summary=summary.strip(),
            warnings=warnings,
            error_detail=error_detail.strip(),
            actor=actor,
            _commit=False,
        )
        if source.status != IntakeStatus.PENDING:
            IntakeRepository.update_status(
                source.id, IntakeStatus.PENDING.value, actor=actor, _commit=False
            )

    @staticmethod
    def _check_options(options: Sequence[Mapping[str, Any]]) -> List[str]:
        """2-3 alternatives, each with a title, a rationale and guidance; at
        most one recommended. Returns each alternative's guidance."""
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            raise ValidationError(
                "abstention_options_count",
                f"Give {MIN_OPTIONS}-{MAX_OPTIONS} alternatives, got {len(options)}",
                "Servern lägger själv till vägen ut sist; ta inte med den.",
            )
        guidance: List[str] = []
        for option in options:
            title = str(option.get("title") or "").strip()
            rationale = str(option.get("rationale") or "").strip()
            text = str(option.get("guidance") or "").strip()
            if not title or not rationale or not text:
                raise ValidationError(
                    "abstention_option_incomplete",
                    "Every alternative needs title, rationale and guidance",
                    f"title={title!r}",
                )
            if option.get("is_exit"):
                raise ValidationError(
                    "abstention_option_is_exit",
                    "The server adds the way out itself; leave it out",
                    f"title={title!r}",
                )
            guidance.append(text)
        if sum(1 for option in options if option.get("recommended")) > 1:
            raise ValidationError(
                "multiple_recommended_options",
                "At most one alternative may be recommended",
            )
        return guidance

    @staticmethod
    def _raise_card(
        thread: Any,
        source: IntakeSource,
        summary: str,
        error_detail: str,
        options: Sequence[Mapping[str, Any]],
        actor: str,
    ) -> Decision:
        from repositories.interpretation_repo import InterpretationRepository
        from services.decision_service import DecisionService

        interpretation = InterpretationRepository.latest_for_source(source.id)
        source_date = (
            interpretation.document_date if interpretation is not None else None
        )
        amount = interpretation.total_ore if interpretation is not None else None
        return DecisionService().create(
            thread,
            title=summary.strip(),
            reason=error_detail.strip(),
            consequence=_CONSEQUENCE,
            kind="abstention",
            amount_ore=amount or None,
            source={"kind": "intake_source", "id": source.id, "date": source_date},
            options=[
                {
                    "title": str(option["title"]).strip(),
                    "rationale": str(option["rationale"]).strip(),
                    "recommended": bool(option.get("recommended")),
                }
                for option in options
            ]
            + [
                {
                    "title": EXIT_OPTION_TITLE,
                    "rationale": EXIT_OPTION_RATIONALE,
                    "is_exit": True,
                }
            ],
            actor=actor,
        )

    # -- the press ---------------------------------------------------------

    def on_decision_answered(
        self, decision: Decision, *, actor: str
    ) -> Optional[ThreadPost]:
        """What the answer to an abstention card does; `None` for any other
        decision. Returns the post it wrote, already published."""
        card = AbstentionCardRepository.get_by_decision(decision.id)
        if card is None or card.status != "pending":
            return None
        if decision.answer_option_id == card.exit_option_id:
            self._decline(card, actor)
            return None
        waiting = [s for s in card.source_ids if self._still_waiting(s)]
        with db.transaction():
            AbstentionCardRepository.resolve(
                card.id, "answered", actor=actor, _commit=False
            )
            post = ThreadRepository.add_post(
                thread_id=card.thread_id,
                post_type="receipt",
                actor=actor,
                body=_receipt_body(decision, len(waiting)),
                _commit=False,
            )
        from services.thread_stream import publish_posts

        publish_posts([post])
        if waiting:
            self._wake_pass()
        return post

    def _decline(self, card: AbstentionCard, actor: str) -> None:
        from services.intake import IntakeService

        AbstentionCardRepository.resolve(card.id, "declined", actor=actor)
        intake = IntakeService()
        for source_id in card.source_ids:
            if not self._still_waiting(source_id):
                continue
            reason = AbstentionCardRepository.source_reason(card.id, source_id)
            assert reason is not None
            intake.record_failed(
                source_id,
                summary=reason["summary"],
                error_detail=reason["error_detail"],
                actor=actor,
            )

    @staticmethod
    def _still_waiting(source_id: str) -> bool:
        source = IntakeRepository.get_source(source_id)
        return (
            source is not None
            and source.status == IntakeStatus.PENDING
            and not IntakeRepository.is_in_a_thread(source_id)
            and not IntakeRepository.list_links_for_source(source_id)
        )

    @staticmethod
    def _wake_pass() -> None:
        if not settings.agent_runtime_enabled:
            return
        try:
            from services.agent_runtime import get_runner

            runner = get_runner()
            if runner.running:
                runner.trigger_pass_now()
        except Exception:
            logger.exception("Could not wake the intake pass")

    # -- reading -----------------------------------------------------------

    def status_line(self, source_id: str) -> Optional[str]:
        """What the human answered on the abstention card this underlag
        waited on, for the pass's user turn; `None` when nothing has been
        answered."""
        card = AbstentionCardRepository.latest_answered_for_source(source_id)
        if card is None:
            return None
        decision = DecisionRepository.get(card.decision_id)
        if decision is None:
            return None
        if decision.answer_option_id is not None:
            guidance = card.guidance.get(decision.answer_option_id)
            if guidance is None:
                return None
            chosen = next(
                (
                    o.title
                    for o in decision.options
                    if o.id == decision.answer_option_id
                ),
                "",
            )
            return (
                f'användaren valde "{chosen}" på avståendet "{decision.title}". '
                f"Bokför enligt det: {guidance}"
            )
        if decision.answer_text:
            return (
                f'användaren svarade på avståendet "{decision.title}": '
                f'"{decision.answer_text}". Bokför enligt svaret, eller avstå '
                "igen om svaret inte räcker."
            )
        return None

    def pending_cards_text(self) -> Optional[str]:
        """The pending abstention cards, for the pass's user turn: a similar
        abstention joins one of them (`join_decision_id`)."""
        cards = AbstentionCardRepository.list_pending()[:_PENDING_CARDS_IN_TURN]
        lines: List[str] = []
        for card in cards:
            decision = DecisionRepository.get(card.decision_id)
            if decision is None or decision.status != "open":
                continue
            names = []
            for source_id in card.source_ids:
                source = IntakeRepository.get_source(source_id)
                if source is not None:
                    names.append(source.original_filename)
            options = "; ".join(o.title for o in decision.options if not o.is_exit)
            lines.append(
                f'- {decision.id}: "{decision.title}" -- {decision.reason} '
                f"(underlag: {', '.join(names) or '-'}; alternativ: {options})"
            )
        return "\n".join(lines) if lines else None

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _result(card: AbstentionCard, source_id: str, *, joined: bool) -> dict:
        return {
            "source_id": source_id,
            "status": "waiting_on_decision",
            "decision_id": card.decision_id,
            "joined_existing_card": joined,
            "waiting_source_ids": card.source_ids,
            "summary": "Avstående lagt fram som beslut med alternativ",
            "next": (
                "Kortet väntar på användarens svar i Verifikationer. Underlaget "
                "är utanför kön tills dess och bokförs med svaret. Avsluta."
            ),
        }


def _receipt_body(decision: Decision, waiting: int) -> dict:
    if decision.answer_option_id is not None:
        chosen = next(
            (o.title for o in decision.options if o.id == decision.answer_option_id),
            "",
        )
        title = f"Svar: {chosen}"
    else:
        title = "Svar med egna ord"
    if waiting > 1:
        note = f"{waiting} underlag går tillbaka i kön och bokförs med svaret."
    elif waiting == 1:
        note = "Underlaget går tillbaka i kön och bokförs med svaret."
    else:
        note = "Inget underlag väntade längre på svaret."
    return {
        "title": title,
        "labels": ["avstående"],
        "rows": [],
        "voucher_id": None,
        "note": note,
    }

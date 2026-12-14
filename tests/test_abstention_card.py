"""Avstående i intagspasset som beslut med alternativ (#73, migration 060,
`services/abstention_card.py`).

The pass abstains with 2-3 alternatives; the server lays them out as a card in
Verifikationer with a way out, and the underlag waits. A press puts it back in
the queue with the alternative's guidance, and the pass books it. A similar
abstention joins the waiting card, so one answer covers both.
"""

import sqlite3
import uuid
from datetime import date
from pathlib import Path
from typing import Optional, cast

import pytest
from fastapi.testclient import TestClient

from config import settings
from db.database import db
from domain.types import IntakeStatus
from domain.validation import ValidationError
from repositories.abstention_card_repo import AbstentionCardRepository
from repositories.account_repo import AccountRepository
from repositories.decision_repo import DecisionRepository
from repositories.intake_repo import IntakeRepository
from repositories.period_repo import PeriodRepository
from repositories.thread_repo import ThreadRepository
from services.agent_session import build_user_turn
from services.agent_tools import execute_tool
from services.auth import AuthService
from services.decision_service import DecisionService
from services.fiscal_years import FiscalYearService
from services.intake import IntakeService
from services.llm import LLMCapabilities, LLMClient, LLMTurn, ToolCall, Usage

VOUCHERS_VIEW = "bocker.verifikationer"

_CAPABILITIES = LLMCapabilities(
    cache_breakpoint=True,
    pdf_document_blocks=True,
    refusal_stop_reason=True,
    streaming=False,
)

_OPTIONS = [
    {
        "title": "5410 Förbrukningsinventarier, 25 % moms",
        "rationale": "Kvittot ser ut att gälla en skrivbordslampa.",
        "guidance": "Debet 5410 100,00 kr och 2640 25,00 kr, kredit 1930 125,00 kr.",
        "recommended": True,
    },
    {
        "title": "Privat utlägg (2820)",
        "rationale": "Kortet på kvittot är inte företagets.",
        "guidance": "Debet 5410 100,00 kr och 2640 25,00 kr, kredit 2820 125,00 kr.",
    },
]


@pytest.fixture
def client(test_db):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def human_headers():
    return {"Authorization": f"Bearer {AuthService().create_jwt('stefan')}"}


@pytest.fixture
def books(test_db, tmp_path):
    original = settings.intake_dir
    settings.intake_dir = str(tmp_path / "intake")
    year = FiscalYearService().create(
        date(2026, 1, 1), date(2026, 12, 31), actor="test"
    )
    for code, name, kind in [
        ("5410", "Förbrukningsinventarier", "expense"),
        ("2640", "Ingående moms", "vat_in"),
        ("1930", "Företagskonto", "asset"),
        ("2820", "Kortfristiga skulder till anställda", "liability"),
    ]:
        if AccountRepository.get(code) is None:
            AccountRepository.create(code, name, kind)
    yield year
    settings.intake_dir = original


def _upload(name: str = "kvitto.png"):
    return IntakeService().create_source_from_upload_content(
        filename=name,
        content_type="image/png",
        content=uuid.uuid4().bytes,
        explanation=None,
        source_type="receipt",
        actor="dropzone",
    )


def _write_file(source_id: str) -> None:
    source = IntakeRepository.get_source(source_id)
    assert source is not None
    path = Path(source.stored_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(b"\x89PNG\r\n")


def _abstain(source_id: str, thread=None, **extra) -> dict:
    args = {
        "source_id": source_id,
        "summary": "Konto för kvittot från Clas Ohlson?",
        "error_detail": "Det framgår inte om lampan köptes privat eller till kontoret.",
        **extra,
    }
    return execute_tool(
        "registrera_avstaende",
        args,
        actor="agent",
        capabilities=_CAPABILITIES,
        tool_context={"thread": thread} if thread is not None else None,
    )


def _answer(
    client, headers, decision_id: str, *, option: Optional[int] = None, text=None
):
    if option is not None:
        decision = DecisionRepository.get(decision_id)
        assert decision is not None
        body = {"option_id": decision.options[option].id}
    else:
        body = {"free_text": text}
    return client.post(
        f"/api/v1/decisions/{decision_id}/answer", json=body, headers=headers
    )


def _queue_ids() -> set:
    return {s.id for s in IntakeService().get_pending_queue()["items"]}


def _turn_text(source_id: str) -> str:
    source = IntakeRepository.get_source(source_id)
    assert source is not None
    return build_user_turn(source, {"type": "text", "text": "x"}, date.today(), [])[0][
        "content"
    ][0]["text"]


# -- the card ------------------------------------------------------------------


def test_an_abstention_with_options_raises_a_card_in_verifikationer(books):
    source = _upload()

    result = _abstain(source.id, options=_OPTIONS)

    decision = DecisionRepository.get(result["decision_id"])
    assert decision is not None and decision.status == "open"
    assert decision.view_key == VOUCHERS_VIEW
    assert decision.title == "Konto för kvittot från Clas Ohlson?"
    assert [o.title for o in decision.options] == [
        "5410 Förbrukningsinventarier, 25 % moms",
        "Privat utlägg (2820)",
        "Inget av dem",
    ]
    assert decision.options[-1].is_exit
    assert decision.options[0].recommended
    thread = ThreadRepository.get(decision.thread_id)
    assert thread is not None and thread.view_key == VOUCHERS_VIEW


def test_the_underlag_waits_out_of_the_queue_and_not_as_a_failed_row(books):
    source = _upload()

    result = _abstain(source.id, options=_OPTIONS)

    stored = IntakeRepository.get_source(source.id)
    assert stored is not None and stored.status == IntakeStatus.PENDING
    assert source.id not in _queue_ids()
    # One card in the queue, not also an `intake:` row for the same underlag.
    views, _total = DecisionService().list_decisions(view_key=VOUCHERS_VIEW)
    assert [v.id for v in views] == [result["decision_id"]]
    assert DecisionService().count_open() == 1
    # The abstention is in the attempt history, in the agent's own words.
    attempts = IntakeService().list_attempts_for_source(source.id)
    assert attempts[-1].status == IntakeStatus.FAILED
    assert "privat eller till kontoret" in (attempts[-1].error_detail or "")


@pytest.mark.parametrize("count", [1, 4])
def test_two_or_three_alternatives(books, count):
    source = _upload()
    options = [
        {"title": f"Alternativ {n}", "rationale": "r", "guidance": "g"}
        for n in range(count)
    ]

    with pytest.raises(ValidationError) as excinfo:
        _abstain(source.id, options=options)

    assert excinfo.value.code == "abstention_options_count"
    assert IntakeRepository.get_source(source.id).status == IntakeStatus.PENDING
    assert source.id in _queue_ids()


def test_without_options_it_is_a_failed_abstention_as_before(books):
    source = _upload()

    _abstain(source.id)

    assert IntakeRepository.get_source(source.id).status == IntakeStatus.FAILED
    assert AbstentionCardRepository.pending_for_source(source.id) is None


def test_options_are_refused_in_a_thread_turn(books):
    source = _upload()
    thread = ThreadRepository.get_or_create(
        view_key=VOUCHERS_VIEW, fiscal_year_id=books.id, model="test-model"
    )

    with pytest.raises(ValidationError) as excinfo:
        _abstain(source.id, thread=thread, options=_OPTIONS)

    assert excinfo.value.code == "abstention_options_in_thread"


# -- the press -----------------------------------------------------------------


def test_a_press_puts_the_underlag_back_with_the_guidance(books, client, human_headers):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)

    response = _answer(client, human_headers, card["decision_id"], option=1)

    assert response.status_code == 202, response.text
    assert source.id in _queue_ids()
    stored = AbstentionCardRepository.get_by_decision(card["decision_id"])
    assert stored is not None and stored.status == "answered"
    text = _turn_text(source.id)
    assert "svar på avstående" in text
    assert "Privat utlägg (2820)" in text
    assert "kredit 2820 125,00 kr" in text


def test_the_api_key_may_press_it(books, client):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)

    response = _answer(
        client,
        {"Authorization": f"Bearer {settings.api_key}"},
        card["decision_id"],
        option=0,
    )

    assert response.status_code == 202, response.text
    assert source.id in _queue_ids()


def test_a_free_text_answer_is_the_guidance(books, client, human_headers):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)

    response = _answer(
        client, human_headers, card["decision_id"], text="Det är en julklapp, 7690."
    )

    assert response.status_code == 202, response.text
    assert source.id in _queue_ids()
    assert "Det är en julklapp, 7690." in _turn_text(source.id)


def test_the_way_out_is_an_abstention_as_before(books, client, human_headers):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)

    response = _answer(client, human_headers, card["decision_id"], option=2)

    assert response.status_code == 202, response.text
    stored = IntakeRepository.get_source(source.id)
    assert stored is not None and stored.status == IntakeStatus.FAILED
    assert source.id not in _queue_ids()
    ids = [v.id for v in DecisionService().list_decisions()[0]]
    assert f"intake:{source.id}" in ids
    view = DecisionService().get_decision(f"intake:{source.id}")
    assert view is not None and "privat eller till kontoret" in view.reason


def test_dismissing_the_card_skips_the_underlag(books, client, human_headers):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)

    response = client.post(
        f"/api/v1/decisions/{card['decision_id']}/dismiss", headers=human_headers
    )

    assert response.status_code in (200, 204)
    stored = AbstentionCardRepository.get_by_decision(card["decision_id"])
    assert stored is not None and stored.status == "superseded"
    assert IntakeRepository.get_source(source.id).status == IntakeStatus.SKIPPED


# -- grouping ------------------------------------------------------------------


def test_a_similar_abstention_joins_the_waiting_card(books, client, human_headers):
    first, second = _upload("kvitto-1.png"), _upload("kvitto-2.png")
    card = _abstain(first.id, options=_OPTIONS)

    turn = _turn_text(second.id)
    assert card["decision_id"] in turn and "Väntande avståenden" in turn

    joined = _abstain(second.id, join_decision_id=card["decision_id"])

    assert joined["decision_id"] == card["decision_id"]
    assert joined["joined_existing_card"] is True
    assert set(joined["waiting_source_ids"]) == {first.id, second.id}
    assert second.id not in _queue_ids()
    assert DecisionService().count_open() == 1

    _answer(client, human_headers, card["decision_id"], option=0)

    assert {first.id, second.id} <= _queue_ids()
    assert "kredit 1930 125,00 kr" in _turn_text(second.id)


def test_joining_an_answered_card_is_refused(books, client, human_headers):
    first, second = _upload("kvitto-1.png"), _upload("kvitto-2.png")
    card = _abstain(first.id, options=_OPTIONS)
    _answer(client, human_headers, card["decision_id"], option=0)

    with pytest.raises(ValidationError) as excinfo:
        _abstain(second.id, join_decision_id=card["decision_id"])

    assert excinfo.value.code == "abstention_card_not_open"
    assert second.id in _queue_ids()


# -- end to end: a press leads to a booking -----------------------------------


class _FakeClient:
    def __init__(self, turns: list):
        self._turns = list(turns)
        self.capabilities = _CAPABILITIES
        self.calls: list = []

    def run_turn(self, system, messages, tools, model, max_tokens, **_hooks):
        self.calls.append(messages)
        return self._turns.pop(0) if len(self._turns) > 1 else self._turns[0]


def _usage() -> Usage:
    return Usage(input_tokens=10, output_tokens=5, cache_read_input_tokens=0)


def _run_pass(turns: list):
    from services.agent_runtime import AgentWorker

    fake = _FakeClient(turns)
    run = AgentWorker().run_pass_once(
        client_factory=lambda model: cast(LLMClient, fake)
    )
    return run, fake


def test_a_press_leads_to_a_booking_without_the_human_writing(
    books, client, human_headers
):
    source = _upload()
    _write_file(source.id)
    abstaining = LLMTurn(
        text="",
        tool_calls=[
            ToolCall(
                id="call-1",
                name="registrera_avstaende",
                arguments={
                    "source_id": source.id,
                    "summary": "Konto för kvittot från Clas Ohlson?",
                    "error_detail": "Det framgår inte om lampan köptes privat.",
                    "options": _OPTIONS,
                },
            )
        ],
        stop="tool_calls",
        usage=_usage(),
    )
    run, _fake = _run_pass([abstaining])
    assert run is not None and run.status == "completed"
    [card] = AbstentionCardRepository.list_pending()
    assert card.source_ids == [source.id]

    _answer(client, human_headers, card.decision_id, option=0)

    day = "2026-03-14"
    period = PeriodRepository.get_period_by_date(books.id, date.fromisoformat(day))
    assert period is not None
    posting = LLMTurn(
        text="",
        tool_calls=[
            ToolCall(
                id="call-2",
                name="posta_verifikation",
                arguments={
                    "date": day,
                    "period_id": period.id,
                    "description": "Skrivbordslampa, Clas Ohlson",
                    "rows": [
                        {"account": "5410", "debit": 10000},
                        {"account": "2640", "debit": 2500},
                        {"account": "1930", "credit": 12500},
                    ],
                    "intake_source_ids": [source.id],
                },
            )
        ],
        stop="tool_calls",
        usage=_usage(),
    )
    run, fake = _run_pass([posting])

    assert run is not None and run.status == "completed"
    turn_text = fake.calls[0][-1]["content"][0]["text"]
    assert "5410 Förbrukningsinventarier, 25 % moms" in turn_text
    stored = IntakeRepository.get_source(source.id)
    assert stored is not None and stored.status == IntakeStatus.PROCESSED
    assert IntakeRepository.list_links_for_source(source.id)


# -- a press before the underlag waits ----------------------------------------


def test_a_card_answered_before_the_underlag_waits_leaves_no_parked_underlag(
    books, monkeypatch
):
    """The decision commits before the waiting row is written. A press in
    between finds no card; the underlag must not be parked behind it."""
    from services.abstention_card import AbstentionCardService

    raise_card = AbstentionCardService._raise_card

    def answered_at_once(*args, **kwargs):
        decision = raise_card(*args, **kwargs)
        DecisionService().answer(
            decision.id, option_id=decision.options[0].id, actor="stefan"
        )
        return decision

    monkeypatch.setattr(
        AbstentionCardService, "_raise_card", staticmethod(answered_at_once)
    )
    source = _upload()

    result = _abstain(source.id, options=_OPTIONS)

    assert result["status"] == "failed"
    assert AbstentionCardRepository.get_by_decision(result["decision_id"]) is None
    assert AbstentionCardRepository.pending_for_source(source.id) is None
    decision = DecisionRepository.get(result["decision_id"])
    assert decision is not None and decision.status == "answered"
    stored = IntakeRepository.get_source(source.id)
    assert stored is not None and stored.status == IntakeStatus.FAILED


def test_joining_a_card_answered_meanwhile_is_refused(books, monkeypatch):
    first, second = _upload("kvitto-1.png"), _upload("kvitto-2.png")
    card = _abstain(first.id, options=_OPTIONS)
    original_wait = AbstentionCardRepository.add_source

    def answered_meanwhile(*args, **kwargs):
        original_wait(*args, **kwargs)
        db.execute(
            "UPDATE decisions SET status = 'superseded' WHERE id = ?",
            (card["decision_id"],),
        )

    monkeypatch.setattr(
        AbstentionCardRepository, "add_source", staticmethod(answered_meanwhile)
    )

    with pytest.raises(ValidationError) as excinfo:
        _abstain(second.id, join_decision_id=card["decision_id"])

    assert excinfo.value.code == "abstention_card_not_open"
    monkeypatch.undo()
    assert AbstentionCardRepository.pending_for_source(second.id) is None
    assert second.id in _queue_ids()


# -- migration 060 -------------------------------------------------------------


def test_migration_060_is_append_only(books):
    source = _upload()
    card = _abstain(source.id, options=_OPTIONS)
    stored = AbstentionCardRepository.get_by_decision(card["decision_id"])
    assert stored is not None

    for statement in (
        "DELETE FROM abstention_card_sources WHERE card_id = ?",
        "DELETE FROM abstention_card_options WHERE card_id = ?",
        "UPDATE abstention_card_options SET guidance = 'x' WHERE card_id = ?",
        "DELETE FROM abstention_cards WHERE id = ?",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(statement, (stored.id,))

    AbstentionCardRepository.resolve(stored.id, "superseded", actor="test")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "UPDATE abstention_cards SET status = 'pending' WHERE id = ?", (stored.id,)
        )

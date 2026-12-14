"""`GET /api/v1/agent/stats`: the agent's cost and accuracy per month (#79).

The server counts every figure; the view only shows them. Runs and events
are written through `AgentRunRepository` and then dated back to the month
under test -- `agent_runs`/`agent_run_events` are runtime logs, not
räkenskapsinformation, and have no append-only trigger.
"""

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from config import settings
from db.database import db
from repositories.agent_run_repo import AgentRunRepository
from repositories.thread_repo import ThreadRepository
from services.agent_stats import monthly_stats
from services.decision_service import DecisionService

URL = "/api/v1/agent/stats"


@pytest.fixture
def client(test_db):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def headers():
    return {"Authorization": f"Bearer {settings.api_key}"}


def _run(month: str, *, trigger="manual", model="m-a", cost_ore=0):
    run = AgentRunRepository.create(trigger=trigger, model=model, protocol="messages")
    AgentRunRepository.add_usage(run.id, cost_ore=cost_ore, input_tokens=100)
    AgentRunRepository.update_status(run.id, "completed")
    db.execute(
        "UPDATE agent_runs SET started_at = ? WHERE id = ?",
        (f"{month}-10 12:00:00", run.id),
    )
    db.commit()
    return run.id


def _event(run_id, month, kind, *, source_id=None, voucher_id=None):
    event = AgentRunRepository.add_event(
        run_id, kind, "{}", source_id=source_id, voucher_id=voucher_id
    )
    db.execute(
        "UPDATE agent_run_events SET created_at = ? WHERE id = ?",
        (f"{month}-10 12:00:00", event.id),
    )
    db.commit()


def _card(fiscal_year_id: str, source_id: str):
    thread = ThreadRepository.get_or_create(
        view_key="bocker.verifikationer", fiscal_year_id=fiscal_year_id, model="t"
    )
    DecisionService().create(
        thread,
        title="Vilket konto?",
        reason="Agenten avstod.",
        consequence="Ingenting är bokfört.",
        source={"kind": "intake_source", "id": source_id, "date": None},
    )


def _voucher(ledger_service, period_id: str) -> str:
    voucher = ledger_service.create_voucher(
        series="A",
        date=date(2026, 3, 2),
        period_id=period_id,
        description="Agentens",
        rows_data=[
            {"account": "1510", "debit": 10000, "credit": 0},
            {"account": "3011", "debit": 0, "credit": 10000},
        ],
        created_by="agent",
    )
    ledger_service.post_voucher(voucher.id, actor="agent")
    return voucher.id


def test_no_runs_no_months(client, headers):
    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"months": []}


def test_needs_the_bearer(client):
    assert client.get(URL).status_code in (401, 403)


def test_a_month_counted_by_the_server(
    client, headers, ledger_service, fiscal_year, test_period
):
    march, april = "2026-03", "2026-04"
    s_posted, s_card, s_abst, s_err = (str(uuid.uuid4()) for _ in range(4))

    pass_run = _run(march, model="m-a", cost_ore=1000)
    second_pass = _run(march, model="m-b", cost_ore=201)
    thread_run = _run(march, trigger="thread", model="m-a", cost_ore=500)

    kept = _voucher(ledger_service, test_period.id)
    corrected = _voucher(ledger_service, test_period.id)

    # Posted without a human.
    _event(pass_run, march, "tool_call", source_id=s_posted)
    _event(pass_run, march, "posted", source_id=s_posted, voucher_id=kept)
    # Abstained with a card, then posted after the answer: a human pressed.
    _event(pass_run, march, "abstained", source_id=s_card)
    _event(second_pass, march, "posted", source_id=s_card, voucher_id=corrected)
    _card(fiscal_year.id, s_card)
    # Abstained without a card.
    _event(second_pass, march, "abstained", source_id=s_abst)
    # Failed.
    _event(second_pass, march, "error", source_id=s_err)
    # A thread turn has no source and stays out of the shares.
    _event(thread_run, march, "text")

    ledger_service.post_voucher(
        ledger_service.create_correction(
            original_voucher_id=corrected,
            correction_rows=[
                {"account": "1510", "debit": 0, "credit": 10000},
                {"account": "3011", "debit": 10000, "credit": 0},
            ],
            actor="test",
        ).id,
        actor="test",
    )

    # A later month with only a thread turn.
    _run(april, trigger="thread", cost_ore=70)

    response = client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    months = response.json()["months"]

    assert [m["month"] for m in months] == [april, march]
    m = months[1]
    assert m["cost_ore"] == 1701
    assert m["pass_cost_ore"] == 1201
    assert m["thread_cost_ore"] == 500
    assert (m["passes"], m["thread_turns"]) == (2, 1)
    assert m["sources"] == 4
    assert m["cost_per_source_ore"] == 300  # 1201 / 4, half up
    assert (m["posted_without_human"], m["card"], m["abstained"], m["other"]) == (
        1,
        1,
        1,
        1,
    )
    assert m["posted_without_human_share"] == 0.25
    assert m["card_share"] == 0.25
    assert m["abstained_share"] == 0.25
    assert (m["agent_vouchers"], m["corrected_vouchers"]) == (2, 1)
    assert {(x["kind"], x["model"], x["runs"]) for x in m["models"]} == {
        ("pass", "m-a", 1),
        ("pass", "m-b", 1),
        ("thread", "m-a", 1),
    }

    a = months[0]
    assert a["sources"] == 0
    assert a["cost_per_source_ore"] is None
    assert a["posted_without_human_share"] is None
    assert a["thread_cost_ore"] == 70


def test_a_voucher_counts_in_the_month_it_was_posted(
    test_db, ledger_service, test_period
):
    voucher = _voucher(ledger_service, test_period.id)
    run = _run("2026-03")
    _event(run, "2026-03", "posted", source_id="s", voucher_id=voucher)
    # A second posted event for the same voucher, a month later, is not a
    # second voucher.
    _event(run, "2026-04", "posted", voucher_id=voucher)

    by_month = {m["month"]: m for m in monthly_stats()}
    assert by_month["2026-03"]["agent_vouchers"] == 1
    assert "2026-04" not in by_month


def _session(run_id, month, kind, *, source_id=None, cost_ore=None):
    payload = "{}" if cost_ore is None else f'{{"cost_ore": {cost_ore}}}'
    event = AgentRunRepository.add_event(run_id, kind, payload, source_id=source_id)
    db.execute(
        "UPDATE agent_run_events SET created_at = ? WHERE id = ?",
        (f"{month}-10 12:00:00", event.id),
    )
    db.commit()


def test_statement_transactions_stay_out_of_the_cost_per_underlag(test_db):
    # Each session carries its cost: the split is exact.
    run = _run("2026-03", cost_ore=1000)
    _session(run, "2026-03", "posted", source_id="s1", cost_ore=300)
    _session(run, "2026-03", "abstained", source_id="s2", cost_ore=100)
    _session(run, "2026-03", "posted", cost_ore=500)
    _session(run, "2026-03", "abstained", cost_ore=100)
    # A failed tool call is not a session.
    AgentRunRepository.add_event(run, "error", '{"name": "las_kontoplan"}')

    m = monthly_stats()[0]
    assert (m["source_cost_ore"], m["statement_cost_ore"]) == (400, 600)
    assert m["statement_sessions"] == 2
    assert m["sources"] == 2
    assert m["cost_per_source_ore"] == 200
    assert m["cost_per_source_estimated"] is False


def test_an_older_mixed_run_is_split_by_sessions_and_marked(test_db):
    # Outcome rows without a cost: three underlag and one statement
    # transaction share the run's 1000 öre by count.
    run = _run("2026-03", cost_ore=1000)
    for s in ("s1", "s2", "s3"):
        _session(run, "2026-03", "posted", source_id=s)
    _session(run, "2026-03", "posted")
    # A run with only underlag needs no estimate.
    only = _run("2026-03", cost_ore=90)
    _session(only, "2026-03", "posted", source_id="s4")

    m = monthly_stats()[0]
    assert (m["source_cost_ore"], m["statement_cost_ore"]) == (750 + 90, 250)
    assert m["cost_per_source_ore"] == 210  # 840 / 4
    assert m["cost_per_source_estimated"] is True


def test_a_session_outcome_row_carries_its_own_cost(test_db):
    import json

    from services.agent_runtime import AgentWorker, compute_cost_ore
    from services.agent_session import SessionOutcome
    from services.llm import Usage

    model = "opencode/claude-opus-5"
    usage = Usage(input_tokens=200_000, output_tokens=10_000, cache_read_input_tokens=0)
    run = AgentRunRepository.create(trigger="manual", model=model, protocol="messages")

    AgentWorker()._record_outcome(
        run.id, model, None, SessionOutcome(kind="posted", usage=usage)
    )

    (event,) = AgentRunRepository.list_events(run.id)
    cost = json.loads(event.payload_json)["cost_ore"]
    assert cost == compute_cost_ore(model, usage) > 0
    assert AgentRunRepository.get(run.id).cost_ore == cost

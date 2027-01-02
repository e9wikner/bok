"""Fältet överst i Fakturor: en mening blir ett ifyllt formulär.

`POST /invoice-drafts/fill` (`services/invoice_fill.py`). Den riktiga LLM:en
används aldrig; `FakeLLMClient` svarar med verktygsanrop som är skrivna här.
"""

from datetime import date

import pytest

from config import settings
from db.database import db
from repositories.agent_run_repo import AgentRunRepository
from services import agent_runtime
from services.customer_article import ArticleService
from services.invoice_fill import TOOL_NAME, FillError, InvoiceFillService, numbers_in
from services.llm import LLMConnectionError, LLMTurn, ToolCall, Usage
from services.llm_selection import current_model
from tests import test_fakturering_f1 as f1
from tests.test_tradar import FakeLLMClient

books = f1.books
client = f1.client
human = f1.human

TODAY = date(2026, 8, 3)


def _turn(args=None, *, text="", stop="tool_use") -> LLMTurn:
    calls = [ToolCall(id="t1", name=TOOL_NAME, arguments=args)] if args else []
    return LLMTurn(
        text=text,
        tool_calls=calls,
        stop=stop,
        usage=Usage(input_tokens=1000, output_tokens=100, cache_read_input_tokens=0),
    )


def _fill(text, *turns, today=TODAY):
    llm = FakeLLMClient(list(turns))
    return (
        InvoiceFillService().fill(text, today=today, client_factory=lambda _m: llm),
        llm,
    )


@pytest.fixture
def article(books):
    return ArticleService().create_article(
        article_number="K1",
        name="Konsulttimme",
        unit="h",
        unit_price=95000,
        vat_code="MP1",
        revenue_account="3011",
    )


def _row(**over):
    return {"article_number": "K1", "quantity": "42", **over}


def _args(books, *rows, **over):
    return {"customer_id": books.customer.id, "rows": list(rows) or [_row()], **over}


def _count(table):
    return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_a_sentence_becomes_a_filled_in_form(books, article):
    form, llm = _fill(
        "QRTECH, 42 timmar i juli",
        _turn(_args(books, _row(delivery_month="2026-07"))),
    )
    assert form["customer_id"] == books.customer.id
    assert form["invoice_date"] == TODAY
    assert form["due_date"] == date(2026, 9, 2)
    assert form["invoice_number"] == "1"
    row = form["rows"][0]
    assert row["article_id"] == article.id
    assert (row["quantity_centi"], row["unit"], row["unit_price"]) == (4200, "h", 95000)
    assert (row["vat_code"], row["revenue_account"]) == ("MP1", "3011")
    assert row["delivery_month"] == "2026-07"
    assert form["notes"] == []
    # Modellen får registren, men inte kundens adress, e-post eller orgnr.
    prompt = llm.calls[0]["messages"][0]["content"][0]["text"]
    assert "QRTECH" in prompt and "K1: Konsulttimme, 950 kr/h" in prompt
    assert "faktura@qrtech.example" not in prompt
    assert "556000-0001" not in prompt and "Box 100" not in prompt


def test_nothing_is_saved_but_the_run(books, article):
    before = _count("invoice_drafts"), _count("invoices"), _count("thread_posts")
    _fill("QRTECH, 42 timmar", _turn(_args(books)))
    assert before == (
        _count("invoice_drafts"),
        _count("invoices"),
        _count("thread_posts"),
    )
    run = AgentRunRepository.get_last_completed_or_failed()
    assert (run.trigger, run.status) == ("invoice_form", "completed")
    assert run.input_tokens == 1000
    # Kostnaden räknas som en tur i en tråd, inte som ett underlagspass.
    months = AgentRunRepository.monthly_cost_by_model()
    assert [m["kind"] for m in months] == ["thread"]
    assert AgentRunRepository.pass_sessions() == []


def test_missing_quantity_and_customer_are_left_empty(books, article):
    form, _ = _fill(
        "timmar i juli",
        _turn({"rows": [{"article_number": "K1"}], "notes": ["Ingen kund nämns."]}),
    )
    assert form["customer_id"] is None
    assert form["rows"][0]["quantity_centi"] is None
    assert form["notes"] == [
        "Kunden är inte vald. Välj den, eller lägg till den som ny.",
        "Antalet saknas.",
        "Ingen kund nämns.",
    ]


def test_figures_not_in_the_sentence_are_flagged(books, article):
    form, _ = _fill(
        "QRTECH två dagar, och en resa",
        _turn(
            _args(
                books,
                _row(quantity="16", unit_price_kr="900"),
                {"description": "Resa", "quantity": "1", "unit_price_kr": "500"},
            )
        ),
    )
    notes = "\n".join(form["notes"])
    assert "Rad 1: Antalet 16 står inte i din text" in notes
    assert "Rad 1: Priset är 900 kr, artikeln har 950 kr." in notes
    assert "Rad 2: Priset 500 kr står inte i din text" in notes


def test_earlier_invoice_is_read_and_a_duplicate_is_flagged(books, client, human):
    draft = books.propose()
    assert f1._issue(client, human, draft["draft_id"]).status_code == 201
    args = _args(
        books,
        {
            "description": "Konsulttjänster",
            "quantity": "28",
            "delivery_month": "2026-07",
        },
    )
    form, llm = _fill("Samma som förra till QRTECH", _turn(args))
    prompt = llm.calls[0]["messages"][0]["content"][0]["text"]
    assert "faktura 2026-1, 2026-07-31" in prompt
    assert "28 h à 800 kr" in prompt
    row = form["rows"][0]
    # Det modellen inte sa kommer från kundens förra faktura.
    assert (row["unit_price"], row["unit"]) == (80000, "h")
    assert form["invoice_number"] == "2026-2"
    assert len(form["notes"]) == 1
    assert "Kan redan vara fakturerat" in form["notes"][0]
    assert "2026-1" in form["notes"][0]


def test_a_figure_on_another_row_of_the_earlier_invoice_does_not_vouch(
    books, client, human
):
    draft = books.propose()
    assert f1._issue(client, human, draft["draft_id"]).status_code == 201
    # 28 och 800 står på förra fakturan, men för konsulttjänsterna.
    form, _ = _fill(
        "QRTECH, en resa",
        _turn(
            _args(
                books,
                {"description": "Resa", "quantity": "28", "unit_price_kr": "800"},
            )
        ),
    )
    notes = "\n".join(form["notes"])
    assert "Antalet 28 står inte i din text" in notes
    assert "Priset 800 kr står inte i din text" in notes


def test_a_draft_waiting_to_be_issued_is_flagged(books):
    books.propose()
    args = _args(
        books,
        {
            "description": "Konsulttjänster",
            "quantity": "28",
            "unit_price_kr": "800",
            "delivery_month": "2026-07",
        },
    )
    form, _ = _fill("QRTECH 28 h à 800 i juli", _turn(args))
    assert len(form["notes"]) == 1
    assert "Kan redan vänta under Att utfärda" in form["notes"][0]
    assert "2026-1" in form["notes"][0]


def test_an_invented_customer_gets_a_second_try(books, article):
    form, llm = _fill(
        "QRTECH 42 h",
        _turn({**_args(books), "customer_id": "nope"}),
        _turn(_args(books)),
    )
    assert form["customer_id"] == books.customer.id
    answer = llm.calls[1]["messages"][-1]["content"][0]
    assert answer["type"] == "tool_result" and answer["is_error"]


@pytest.mark.parametrize("text", ["", "Vilken kund?"])
def test_an_answer_without_the_tool_gives_up_after_two(books, text):
    with pytest.raises(FillError) as exc:
        _fill("hej", _turn(text=text, stop="end_turn"))
    assert exc.value.code == "not_understood"
    assert AgentRunRepository.get_last_completed_or_failed().status == "failed"


def test_numbers_in():
    assert {4200, 120000, 750} <= numbers_in("42 h à 1 200 kr, 7,5")


# --- routen -------------------------------------------------------------------


def _post(client, headers, text="QRTECH 42 h"):
    return client.post(
        "/api/v1/invoice-drafts/fill", json={"text": text}, headers=headers
    )


def test_route_is_human_only(books, client, auth_headers):
    res = _post(client, auth_headers)
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "human_only"


def test_route_fills_in(books, article, client, human, monkeypatch):
    monkeypatch.setattr(settings, "agent_runtime_enabled", True)
    llm = FakeLLMClient([_turn(_args(books))])
    monkeypatch.setattr(agent_runtime, "build_llm_client", lambda _m: llm)
    res = _post(client, human)
    assert res.status_code == 200, res.text
    assert res.json()["rows"][0]["quantity_centi"] == 4200
    assert llm.calls[0]["model"] == current_model()


def test_route_says_why_the_agent_did_not_answer(books, client, human, monkeypatch):
    monkeypatch.setattr(settings, "agent_runtime_enabled", False)
    assert _post(client, human).json()["detail"]["code"] == "agent_disabled"

    monkeypatch.setattr(settings, "agent_runtime_enabled", True)

    def _down(_model):
        raise LLMConnectionError("nere")

    monkeypatch.setattr(agent_runtime, "build_llm_client", _down)
    res = _post(client, human)
    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "agent_unavailable"

    monkeypatch.setattr(settings, "agent_daily_budget_ore", 0)
    res = _post(client, human)
    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "budget_exhausted"

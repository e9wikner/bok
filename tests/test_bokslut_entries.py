"""Bokslutsposterna som förslag (issue #72, `services/bokslut_entries.py`).

`foresla_bokslutsposter` lays out one closing entry at a time in the Bokslut
thread, with the check's own amounts; a logged-in human posts it, the press
records the waiver `none`, and the next card follows. And the agent's read
tools for the reports, the balances and the bokslut package.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from config import settings
from db.database import db
from domain.validation import ValidationError
from repositories.bokslut_entry_repo import BokslutEntryRepository
from repositories.decision_repo import DecisionRepository
from repositories.thread_repo import ThreadRepository
from repositories.underlag_waiver_repo import UnderlagWaiverRepository
from repositories.voucher_repo import VoucherRepository
from services.agent_tools import execute_tool
from services.auth import AuthService
from services.llm import LLMCapabilities

_CAPABILITIES = LLMCapabilities(
    cache_breakpoint=False, pdf_document_blocks=False, refusal_stop_reason=False
)

#: An ended year: sales with VAT, a purchase with VAT, no closing entries.
#: Profit 92 000 kr, VAT to pay 23 000 kr.
SIE = """#FLAGGA 0
#FORMAT PC8
#SIETYP 4
#FNAMN "Testbolaget AB"
#ORGNR 556677-8899
#RAR 0 20250101 20251231
#KONTO 1930 Företagskonto
#KONTO 2081 Aktiekapital
#KONTO 2099 "Årets resultat"
#KONTO 2610 "Utgående moms, 25 %"
#KONTO 2640 "Ingående moms"
#KONTO 3010 Försäljning
#KONTO 5400 Förbrukningsinventarier
#IB 0 1930 50000
#IB 0 2081 -50000
#VER A 1 20250131 Faktura
{
#TRANS 3010 {} -100000.00
#TRANS 2610 {} -25000.00
#TRANS 1930 {} 125000.00
}
#VER A 2 20250301 Inventarier
{
#TRANS 5400 {} 8000.00
#TRANS 2640 {} 2000.00
#TRANS 1930 {} -10000.00
}
"""

#: The same year with its result already booked to 2099 and nothing else
#: left: 100 000 kr profit for the next year's stämma to dispose of.
SIE_CLOSED = """#FLAGGA 0
#FORMAT PC8
#SIETYP 4
#FNAMN "Testbolaget AB"
#ORGNR 556677-8899
#RAR 0 20250101 20251231
#KONTO 1930 Företagskonto
#KONTO 2081 Aktiekapital
#KONTO 2099 "Årets resultat"
#KONTO 3100 "Momsfri försäljning"
#KONTO 8999 "Årets resultat"
#IB 0 1930 50000
#IB 0 2081 -50000
#VER A 1 20250131 Intakt
{
#TRANS 3100 {} -100000.00
#TRANS 1930 {} 100000.00
}
#VER A 2 20251231 Arets resultat
{
#TRANS 8999 {} 100000.00
#TRANS 2099 {} -100000.00
}
"""


def _import(sie: str) -> str:
    from services.sie4_import import SIE4Importer

    importer = SIE4Importer("", "")
    assert importer.import_content(sie), importer.errors
    resolution = importer.fiscal_year_resolution
    assert resolution is not None
    return resolution["id"]


@pytest.fixture
def year(test_db):
    return _import(SIE)


@pytest.fixture
def thread(year):
    return ThreadRepository.get_or_create(
        view_key="bokslut.rapporter", fiscal_year_id=year, model="test-model"
    )


@pytest.fixture
def client(test_db):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def human():
    return {"Authorization": f"Bearer {AuthService().create_jwt('stefan')}"}


@pytest.fixture
def agent():
    return {"Authorization": f"Bearer {settings.api_key}"}


def _tool(name: str, thread, **arguments):
    return execute_tool(
        name,
        arguments,
        actor="agent",
        capabilities=_CAPABILITIES,
        tool_context={"thread": thread} if thread is not None else None,
    )


def _rows(voucher_id: str) -> dict:
    voucher = VoucherRepository.get(voucher_id)
    assert voucher is not None
    return {r.account_code: r.debit - r.credit for r in voucher.rows}


def _latest(year: str):
    return BokslutEntryRepository.list_for_year(year)[-1]


def _check(year: str, id_: str) -> dict:
    from services.bokslut import BokslutService

    return next(
        k for k in BokslutService().overview(year)["kontroller"] if k["id"] == id_
    )


def _post(client, headers, voucher_id: str):
    return client.post(f"/api/v1/vouchers/{voucher_id}/post", headers=headers)


def _answer(client, headers, decision_id: str, option_index: int):
    decision = DecisionRepository.get(decision_id)
    assert decision is not None
    return client.post(
        f"/api/v1/decisions/{decision_id}/answer",
        json={"option_id": decision.options[option_index].id},
        headers=headers,
    )


def test_the_whole_year_end_one_card_at_a_time(client, human, year, thread):
    from services.bokslut import BokslutService

    # 1. Momsavräkningen, with the check's balances.
    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert result["status"] == "pending"
    assert result["kind"] == "moms"
    assert result["remaining"] == ["moms", "periodiseringsfond", "skatt", "resultat"]
    moms_id = result["draft_id"]
    assert _rows(moms_id) == {"2610": 2500000, "2640": -200000, "2650": -2300000}
    assert _check(year, "momsavstamning")["niva"] != "ok"

    assert _post(client, human, moms_id).status_code == 200
    assert _check(year, "momsavstamning")["niva"] == "ok"
    waiver = UnderlagWaiverRepository.current_for(moms_id)
    assert waiver is not None and waiver.reason == "none"
    assert waiver.waived_by == "stefan"
    # Out of "saknar underlag": the only posted voucher not imported.
    assert VoucherRepository.count_missing_attachments() == 0

    # 2. The periodiseringsfond choice, laid out by the posting.
    choice = _latest(year)
    assert choice.kind == "periodiseringsfond_val"
    assert choice.amount_ore == 2300000  # 25 % of 92 000 kr
    assert _answer(client, human, choice.decision_id, 0).status_code == 202

    fund = _latest(year)
    assert fund.kind == "periodiseringsfond"
    assert _rows(fund.voucher_id) == {"8811": 2300000, "2125": -2300000}
    assert _post(client, human, fund.voucher_id).status_code == 200

    # 3. The tax, on the överskott after the set-aside: 20,6 % of 69 000 kr.
    tax = _latest(year)
    assert tax.kind == "skatt"
    assert BokslutService().skatt_figures(year)["beraknad_skatt"] == 14214
    assert _rows(tax.voucher_id) == {"8910": 1421400, "2512": -1421400}
    assert _post(client, human, tax.voucher_id).status_code == 200
    assert _check(year, "skatt")["niva"] == "ok"

    # 4. The result, last: 92 000 - 23 000 - 14 214 kr.
    result_entry = _latest(year)
    assert result_entry.kind == "resultat"
    assert _rows(result_entry.voucher_id) == {"8999": 5478600, "2099": -5478600}
    assert _post(client, human, result_entry.voucher_id).status_code == 200
    assert _check(year, "resultat")["niva"] == "ok"

    done = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert done["status"] == "nothing_remaining"
    assert len(BokslutEntryRepository.list_for_year(year)) == 5


def test_no_set_aside_goes_straight_to_the_tax(client, human, year, thread):
    moms = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    _post(client, human, moms["draft_id"])
    choice = _latest(year)
    assert _answer(client, human, choice.decision_id, 1).status_code == 202

    tax = _latest(year)
    assert tax.kind == "skatt"
    # 20,6 % of the whole 92 000 kr.
    assert _rows(tax.voucher_id) == {"8910": 1895200, "2512": -1895200}
    remaining = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert remaining["status"] == "already_pending"
    assert "periodiseringsfond" not in remaining["remaining"]


def test_a_second_call_returns_the_pending_card(year, thread):
    first = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    second = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert second["status"] == "already_pending"
    assert second["draft_id"] == first["draft_id"]
    assert len(BokslutEntryRepository.list_for_year(year)) == 1


def test_the_api_key_cannot_post_a_closing_entry(client, agent, year, thread):
    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    response = _post(client, agent, result["draft_id"])
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "human_only"
    voucher = VoucherRepository.get(result["draft_id"])
    assert voucher is not None and voucher.status.value == "draft"


def test_the_api_key_cannot_make_the_fund_choice(client, human, agent, year, thread):
    moms = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    _post(client, human, moms["draft_id"])
    response = _answer(client, agent, _latest(year).decision_id, 0)
    assert response.status_code == 403


def test_the_service_refuses_a_non_human_posting(year, thread):
    from services import posting_flow

    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    with pytest.raises(ValidationError) as exc:
        posting_flow.post(result["draft_id"], actor="api", record=lambda v: None)
    assert exc.value.code == "human_only"


def test_it_needs_a_thread(year):
    with pytest.raises(ValidationError) as exc:
        _tool("foresla_bokslutsposter", None, fiscal_year_id=year)
    assert exc.value.code == "bokslut_requires_thread"


def test_a_running_year_is_refused(test_db):
    from services.fiscal_years import FiscalYearService

    today = date.today()
    fy = FiscalYearService().create(
        date(today.year, 1, 1), date(today.year, 12, 31), actor="t"
    )
    thread = ThreadRepository.get_or_create(
        view_key="bokslut.rapporter", fiscal_year_id=fy.id, model="test-model"
    )
    with pytest.raises(ValidationError) as exc:
        _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy.id)
    assert exc.value.code == "bokslut_year_running"


def test_the_disposition_waits_for_the_stamma_then_follows_it(client, human, test_db):
    from services.bokslut_inputs import BokslutInputsService
    from services.fiscal_years import FiscalYearService

    prev = _import(SIE_CLOSED)
    fy = FiscalYearService().create(date(2026, 1, 1), date(2026, 12, 31), actor="t")
    db.commit()
    thread = ThreadRepository.get_or_create(
        view_key="bokslut.rapporter", fiscal_year_id=fy.id, model="test-model"
    )

    waiting = _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy.id)
    assert waiting["status"] == "nothing_remaining"
    assert waiting["waiting"] == ["disposition_needs_decision"]

    BokslutInputsService().set_values(
        prev, {"ar.stamma_datum": "2026-05-15", "ar.utdelning": 10000}, actor="stefan"
    )
    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy.id)
    assert result["kind"] == "disposition"
    voucher = VoucherRepository.get(result["draft_id"])
    assert voucher is not None and voucher.date == date(2026, 5, 15)
    assert _rows(result["draft_id"]) == {
        "2099": 10000000,
        "2898": -1000000,
        "2091": -9000000,
    }
    assert _post(client, human, result["draft_id"]).status_code == 200
    assert _check(fy.id, "disposition")["niva"] == "ok"


def test_entries_are_append_only(year, thread):
    _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    with pytest.raises(Exception):
        db.execute("UPDATE bokslut_entries SET kind = 'skatt'")
    db.rollback()
    with pytest.raises(Exception):
        db.execute("DELETE FROM bokslut_entries")
    db.rollback()


#: A year closed by hand without a fund: the tax and the result booked.
SIE_BOOKED = """#FLAGGA 0
#FORMAT PC8
#SIETYP 4
#FNAMN "Testbolaget AB"
#ORGNR 556677-8899
#RAR 0 20250101 20251231
#KONTO 1930 Företagskonto
#KONTO 2081 Aktiekapital
#KONTO 2099 "Årets resultat"
#KONTO 2512 "Beräknad inkomstskatt"
#KONTO 3100 "Momsfri försäljning"
#KONTO 8910 "Skatt som belastar årets resultat"
#KONTO 8999 "Årets resultat"
#IB 0 1930 50000
#IB 0 2081 -50000
#VER A 1 20250131 Intakt
{
#TRANS 3100 {} -100000.00
#TRANS 1930 {} 100000.00
}
#VER A 2 20251231 Skatt
{
#TRANS 8910 {} 20600.00
#TRANS 2512 {} -20600.00
}
#VER A 3 20251231 Arets resultat
{
#TRANS 8999 {} 79400.00
#TRANS 2099 {} -79400.00
}
"""


@pytest.mark.parametrize("sie", [SIE_CLOSED, SIE_BOOKED])
def test_a_year_with_its_result_booked_gets_no_fund_or_tax(test_db, sie):
    from services.bokslut_entries import BokslutEntryService

    fy = _import(sie)
    thread = ThreadRepository.get_or_create(
        view_key="bokslut.rapporter", fiscal_year_id=fy, model="test-model"
    )
    assert BokslutEntryService().remaining(fy) == ([], [])
    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy)
    assert result["status"] == "nothing_remaining"
    assert BokslutEntryRepository.list_for_year(fy) == []


def test_the_fund_is_not_offered_once_the_tax_is_booked(year, thread):
    from repositories.period_repo import PeriodRepository
    from services.bokslut_entries import BokslutEntryService
    from services.ledger import LedgerService

    for code in ("8910", "2512"):
        BokslutEntryService._ensure_account(code, "test")
    ledger = LedgerService()
    period = PeriodRepository.get_period_by_date(year, date(2025, 12, 31))
    assert period is not None
    tax = ledger.create_voucher(
        series="A",
        date=date(2025, 12, 31),
        period_id=period.id,
        description="Skatt",
        rows_data=[
            {"account": "8910", "debit": 1895200, "credit": 0},
            {"account": "2512", "debit": 0, "credit": 1895200},
        ],
        created_by="test",
    )
    ledger.post_voucher(tax.id, actor="test")
    assert BokslutEntryService().remaining(year)[0] == ["moms", "resultat"]


def test_a_locked_year_gets_no_card(year, thread):
    from services.ledger import LedgerService

    LedgerService().lock_fiscal_year(year, actor="test")
    with pytest.raises(ValidationError) as exc:
        _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert exc.value.code == "fiscal_year_locked"
    assert BokslutEntryRepository.list_for_year(year) == []


def test_a_locked_period_gets_no_fund_card(client, human, year, thread):
    from repositories.period_repo import PeriodRepository
    from services.ledger import LedgerService

    moms = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert _post(client, human, moms["draft_id"]).status_code == 200
    # The fund card laid out by the posting; withdraw it by locking.
    choice = _latest(year)
    assert choice.kind == "periodiseringsfond_val"
    from services.decision_service import DecisionService

    DecisionService().supersede(choice.decision_id)
    period = PeriodRepository.get_period_by_date(year, date(2025, 12, 31))
    assert period is not None
    LedgerService().lock_period(period.id, actor="test")
    with pytest.raises(ValidationError) as exc:
        _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert exc.value.code == "period_locked"


def _post_sale(year: str, kr: int) -> None:
    from repositories.period_repo import PeriodRepository
    from services.ledger import LedgerService

    ledger = LedgerService()
    period = PeriodRepository.get_period_by_date(year, date(2025, 12, 30))
    assert period is not None
    sale = ledger.create_voucher(
        series="A",
        date=date(2025, 12, 30),
        period_id=period.id,
        description="Sen försäljning",
        rows_data=[
            {"account": "1930", "debit": kr * 100, "credit": 0},
            {"account": "3010", "debit": 0, "credit": kr * 100},
        ],
        created_by="test",
    )
    ledger.post_voucher(sale.id, actor="test")


def test_a_stale_closing_draft_is_refused_and_replaced(client, human, year, thread):
    moms = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    _post(client, human, moms["draft_id"])
    _answer(client, human, _latest(year).decision_id, 1)  # no set-aside
    tax = _latest(year)
    assert tax.kind == "skatt"

    # A sale posted after the tax was laid out: the tax is now too low.
    _post_sale(year, 10000)
    response = _post(client, human, tax.voucher_id)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "bokslut_entry_stale"
    voucher = VoucherRepository.get(tax.voucher_id)
    assert voucher is not None and voucher.status.value == "draft"

    # Asking again rejects the stale draft and lays out the current tax.
    again = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert again["status"] == "pending"
    assert again["draft_id"] != tax.voucher_id
    # 20,6 % of 102 000 kr.
    assert _rows(again["draft_id"]) == {"8910": 2101200, "2512": -2101200}
    assert _post(client, human, again["draft_id"]).status_code == 200


def test_a_stale_fund_card_is_replaced(client, human, year, thread):
    moms = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    _post(client, human, moms["draft_id"])
    old = _latest(year)
    assert old.amount_ore == 2300000

    _post_sale(year, 10000)
    again = _tool("foresla_bokslutsposter", thread, fiscal_year_id=year)
    assert again["status"] == "pending"
    assert again["decision_id"] != old.decision_id
    assert _latest(year).amount_ore == 2550000  # 25 % of 102 000 kr
    old_decision = DecisionRepository.get(old.decision_id)
    assert old_decision is not None and old_decision.status != "open"


def test_the_disposition_waits_for_the_dividend_too(test_db):
    from services.bokslut_inputs import BokslutInputsService
    from services.fiscal_years import FiscalYearService

    prev = _import(SIE_CLOSED)
    fy = FiscalYearService().create(date(2026, 1, 1), date(2026, 12, 31), actor="t")
    db.commit()
    thread = ThreadRepository.get_or_create(
        view_key="bokslut.rapporter", fiscal_year_id=fy.id, model="test-model"
    )
    BokslutInputsService().set_values(
        prev, {"ar.stamma_datum": "2026-05-15"}, actor="stefan"
    )
    waiting = _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy.id)
    assert waiting["status"] == "nothing_remaining"
    assert waiting["waiting"] == ["disposition_needs_decision"]

    # A dividend of 0 is a decision too.
    BokslutInputsService().set_values(prev, {"ar.utdelning": 0}, actor="stefan")
    result = _tool("foresla_bokslutsposter", thread, fiscal_year_id=fy.id)
    assert result["kind"] == "disposition"
    assert _rows(result["draft_id"]) == {"2099": 10000000, "2091": -10000000}


# -- read tools ---------------------------------------------------------------


def test_the_read_tools_give_the_routes_figures(client, agent, year):
    income = _tool("las_resultatrakning", None, fiscal_year_id=year)
    route = client.get(
        "/api/v1/reports/income-statement",
        params={"fiscal_year_id": year},
        headers=agent,
    ).json()
    assert income == route
    assert income["profit"] == 9200000

    balance = _tool("las_balansrakning", None, fiscal_year_id=year)
    assert (
        balance
        == client.get(
            "/api/v1/reports/balance-sheet",
            params={"fiscal_year_id": year},
            headers=agent,
        ).json()
    )

    saldon = _tool("las_saldon", None, fiscal_year_id=year, konton=["1930", "26"])
    by_code = {i["account"]: i for i in saldon["items"]}
    assert set(by_code) == {"1930", "2610", "2640"}
    assert by_code["1930"]["opening_balance"] == 5000000
    assert by_code["1930"]["change"] == 11500000
    assert by_code["1930"]["closing_balance"] == 16500000

    bokslut = _tool("las_bokslut", None, fiscal_year_id=year)
    assert {k["id"] for k in bokslut["kontroller"]} >= {"momsavstamning", "skatt"}
    assert bokslut["skatt"]["overskott"] == 92000
    assert bokslut["bokslutsposter"]["aterstar"][0] == "moms"


def test_the_read_tools_are_not_offered_to_the_document_pass():
    from services.agent_tools import DOCUMENT_TOOL_DEFINITIONS

    names = {t["name"] for t in DOCUMENT_TOOL_DEFINITIONS}
    for tool in (
        "las_resultatrakning",
        "las_balansrakning",
        "las_saldon",
        "las_bokslut",
    ):
        assert tool not in names

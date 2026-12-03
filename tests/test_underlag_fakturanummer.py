"""An invoice is not matched to another invoice's voucher.

A subscription bills the same amount every month. When last month's
invoice is paid a few days before the next one is dated, the new invoice
fell within the exact window of the payment voucher, and the stop in the
posting (`source_matches_posted_voucher`) then refused to book it. Two
guards:

- a voucher that only settles a receivable or payable (bank against
  151x/244x) is no candidate (`SETTLEMENT_SQL`);
- a voucher whose text names another invoice number than the one the model
  read (`invoice_number`) is no candidate either.
"""

import uuid
from datetime import date

import pytest

from db.database import db
from repositories.account_repo import AccountRepository
from repositories.period_repo import PeriodRepository
from services.ledger import LedgerService


@pytest.fixture
def period_id(test_db):
    for code, name, acc_type in [
        ("6200", "Telefon och post", "expense"),
        ("2640", "Ingående moms", "vat_in"),
        ("2440", "Leverantörsskulder", "liability"),
        ("1930", "Företagskonto", "asset"),
    ]:
        if not AccountRepository.exists(code):
            AccountRepository.create(code, name, acc_type)
    fy = PeriodRepository.create_fiscal_year(
        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )
    return PeriodRepository.create_period(
        fiscal_year_id=fy.id,
        year=2026,
        month=3,
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 31),
    ).id


def _post(period_id: str, day: int, description: str, rows) -> str:
    ledger = LedgerService()
    draft = ledger.create_voucher(
        series="A",
        date=date(2026, 3, day),
        period_id=period_id,
        description=description,
        rows_data=[
            {"account": account, "debit": debit, "credit": credit}
            for account, debit, credit in rows
        ],
        created_by="agent",
    )
    return ledger.post_voucher(draft.id, actor="agent").id


def _payment(period_id: str, day: int = 30, number: str = "14586131") -> str:
    """The payment of last month's invoice: 2440 against the bank."""
    return _post(
        period_id,
        day,
        f"Betalning Fello faktura {number}, se kontoutdrag 1920",
        [("2440", 29000, 0), ("1930", 0, 29000)],
    )


def _bank_paid_invoice(period_id: str, day: int, number: str) -> str:
    """An invoice booked at payment: cost and VAT against the bank."""
    return _post(
        period_id,
        day,
        f"Mobilabonnemang Fello, faktura {number}",
        [("6200", 23200, 0), ("2640", 5800, 0), ("1930", 0, 29000)],
    )


def _source() -> str:
    from repositories.intake_repo import IntakeRepository

    source_id = str(uuid.uuid4())
    IntakeRepository.create_source(
        source_id=source_id,
        original_filename="faktura.jpg",
        mime_type="image/jpeg",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        stored_path=f"/tmp/{source_id}.jpg",
        uploaded_by="stefan",
        status="pending",
    )
    return source_id


def _interpret(source_id: str, day: int, **extra):
    from services.agent_tools import TolkaUnderlagArgs
    from services.interpretation_service import InterpretationService

    return InterpretationService().interpret(
        TolkaUnderlagArgs.model_validate(
            {
                "source_id": source_id,
                "vendor": "Telia Sverige AB",
                "document_date": f"2026-03-{day:02d}",
                "total_ore": 29000,
                "vat_ore": 5800,
                "lines": [
                    {"text": "Mobilabonnemang", "amount_ore": 29000, "vat_rate": 25}
                ],
                **extra,
            }
        ),
        actor="agent",
        thread_id=None,
        agent_run_id=None,
    )


# -- the settlement voucher ------------------------------------------------


def test_payment_of_last_invoice_is_no_candidate(period_id):
    """The Fello case: the payment on the 28th, the next invoice dated the
    30th, the same 290 kr. Neither a match nor a candidate, and the posting
    is not stopped."""
    from services.intake_link import IntakeLinkService

    payment = _payment(period_id, day=28)
    source_id = _source()

    answer = _interpret(source_id, day=30)

    assert answer["match"] is None
    assert payment not in {c["voucher_id"] for c in answer["candidates"]}
    IntakeLinkService.ensure_not_matching_posted([source_id])


def test_voucher_with_a_cost_row_is_still_a_candidate(period_id):
    """Only a pure settlement is left out: a purchase paid from the bank
    still matches its receipt exactly."""
    purchase = _post(
        period_id,
        28,
        "Mobilabonnemang",
        [("6200", 23200, 0), ("2640", 5800, 0), ("1930", 0, 29000)],
    )

    answer = _interpret(_source(), day=28)

    assert answer["match"]["voucher_id"] == purchase
    assert answer["match"]["kind"] == "exact"


def test_payment_still_matches_a_document_without_vat(period_id):
    """A payment advice has no VAT: the payment is still its voucher."""
    payment = _payment(period_id, day=28)

    answer = _interpret(_source(), day=28, vat_ore=0, lines=[])

    assert answer["match"]["voucher_id"] == payment


def test_settlement_sql_shape(period_id):
    from repositories.voucher_repo import SETTLEMENT_SQL

    payment = _payment(period_id)
    purchase = _bank_paid_invoice(period_id, 30, "1")
    settled = {
        row["id"]
        for row in db.execute(f"SELECT id FROM vouchers WHERE {SETTLEMENT_SQL}")
    }
    assert payment in settled
    assert purchase not in settled


# -- the invoice number ----------------------------------------------------


def test_other_invoice_number_is_no_match(period_id):
    """A voucher whose text names another invoice is left out, and the
    posting is not stopped."""
    from services.intake_link import IntakeLinkService

    other = _bank_paid_invoice(period_id, 28, "14586131")
    source_id = _source()

    answer = _interpret(source_id, day=30, invoice_number="14878162")

    assert answer["match"] is None
    assert other not in {c["voucher_id"] for c in answer["candidates"]}
    assert answer["read"]["invoice_number"] == "14878162"
    IntakeLinkService.ensure_not_matching_posted([source_id])


def test_same_invoice_number_still_matches(period_id):
    same = _bank_paid_invoice(period_id, 28, "14586131")

    answer = _interpret(_source(), day=30, invoice_number="14586131")

    assert answer["match"]["voucher_id"] == same
    assert answer["match"]["kind"] == "exact"


def test_without_invoice_number_matching_is_as_before(period_id):
    voucher = _bank_paid_invoice(period_id, 28, "14586131")

    answer = _interpret(_source(), day=30)

    assert answer["match"]["voucher_id"] == voucher
    assert "invoice_number" not in answer["read"]


def test_invoice_number_is_stored_and_read_back(period_id):
    from services.interpretation_service import InterpretationService

    source_id = _source()
    _interpret(source_id, day=30, invoice_number="14878162")

    latest = InterpretationService().latest(source_id)

    assert latest["read"]["invoice_number"] == "14878162"


def test_migration_057_is_applied(test_db):
    conn = test_db.connect()
    assert conn.execute("SELECT 1 FROM schema_version WHERE version = 57").fetchone()
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(intake_interpretations)")
    }
    assert "invoice_number" in columns


@pytest.mark.parametrize(
    "description, bank_description, conflicts",
    [
        ("Mobilabonnemang Fello, faktura 14586131 (november 2026)", None, True),
        ("Betalning Fello faktura 14878162", None, False),
        ("Fakturanr: 14-878-162", None, False),
        ("Telefonutgift till Fello", None, False),
        ("Faktura avseende hyra", None, False),
        ("Telefonutgift", "Invoice #99887766", True),
        ("Inköp, kvitto 4711", "OCR 14586131", False),
    ],
)
def test_invoice_number_conflicts(description, bank_description, conflicts):
    from repositories.voucher_repo import CandidateBankTransaction, MatchCandidateRow
    from services.interpretation import invoice_number_conflicts

    bank = (
        CandidateBankTransaction(
            id="bt",
            date=date(2026, 3, 1),
            amount_ore=-29000,
            counterpart_name="FELLO",
            description=bank_description,
        )
        if bank_description is not None
        else None
    )
    row = MatchCandidateRow(
        voucher_id="v",
        voucher_number="A-1",
        voucher_date=date(2026, 3, 1),
        voucher_description=description,
        voucher_ore=29000,
        vat_ore=5800,
        bank_transaction=bank,
    )
    assert invoice_number_conflicts("14878162", row) is conflicts

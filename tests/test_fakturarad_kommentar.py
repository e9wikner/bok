"""Radens kommentar på fakturan (migration 065): fri text i KOMMENTAR, efter
radens leverans, från utkastet till den utfärdade fakturan och dess PDF."""

import sqlite3
from datetime import date

import pytest

from db.database import db
from repositories.invoice_proposal_repo import InvoiceProposalRepository
from services.pdf_export import PDFExportService, comment_text, format_comment
from tests import test_fakturering_f1 as f1

books = f1.books
client = f1.client
human = f1.human

ISSUED = date(2026, 7, 31)
PERIOD = (date(2026, 6, 29), date(2026, 7, 2), None)


@pytest.mark.parametrize(
    "delivery, comment, expected",
    [
        (PERIOD, None, "2026-06-29 --> 2026-07-02"),
        (PERIOD, "Projekt X", "2026-06-29 --> 2026-07-02 · Projekt X"),
        ((None, None, "2026-07"), "A\nB", "juli 2026 · A · B"),
        # Fakturadatumet som leverans säger inget bredvid en egen text.
        ((ISSUED, ISSUED, None), "Vecka 27", "Vecka 27"),
        ((ISSUED, ISSUED, None), None, "2026-07-31"),
        ((None, None, None), None, ""),
        ((None, None, None), "A & B", "A & B"),
    ],
)
def test_comment_cell(delivery, comment, expected):
    assert comment_text(*delivery, comment, ISSUED) == expected


def test_comment_is_escaped_in_the_pdf():
    cell = format_comment(None, None, None, "<b>x</b>", ISSUED)
    assert str(cell) == "&lt;b&gt;x&lt;/b&gt;"


def _body(books, **row) -> dict:
    return {
        "customer_id": books.customer.id,
        "invoice_date": "2026-07-31",
        "invoice_number": "2026-1",
        "reference": "Anna Andersson",
        "delivery_from": "2026-07-31",
        "delivery_to": "2026-07-31",
        "status": "draft",
        "rows": [
            {
                "description": "Konsulttjänster",
                "quantity": "30",
                "unit": "h",
                "unit_price": 80000,
                "vat_code": "MP1",
                "revenue_account": "3011",
                **row,
            }
        ],
    }


def test_comment_follows_the_row_to_the_issued_invoice(books, client, human):
    created = client.post(
        "/api/v1/invoice-drafts",
        json=_body(books, comment=" Vecka 27 och 28 "),
        headers=human,
    )
    assert created.status_code == 201, created.text
    draft_id = created.json()["id"]
    draft = client.get(f"/api/v1/invoice-drafts/{draft_id}", headers=human).json()
    assert draft["rows"][0]["comment"] == "Vecka 27 och 28"

    issued = client.post(f"/api/v1/invoice-drafts/{draft_id}/issue", headers=human)
    assert issued.status_code == 201, issued.text
    invoice_id = issued.json()["invoice_id"]
    invoice = client.get(f"/api/v1/invoices/{invoice_id}", headers=human).json()
    assert invoice["rows"][0]["comment"] == "Vecka 27 och 28"
    assert invoice["rows"][0]["delivery_from"] == "2026-07-31"
    row = PDFExportService()._invoice_context(invoice_id)["rows"][0]
    assert str(row["comment"]) == "Vecka 27 och 28"

    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute("UPDATE invoice_rows SET comment = 'annat'")
    db.rollback()


def test_too_long_comment_is_refused(books, client, human):
    res = client.post(
        "/api/v1/invoice-drafts", json=_body(books, comment="x" * 201), headers=human
    )
    assert res.status_code == 422


def test_comment_survives_the_form_and_the_agents_change(books, client, human):
    old = books.propose()["draft_id"]
    new = client.post(
        f"/api/v1/invoice-drafts/{old}/replace",
        json=_body(books, comment="Projekt X"),
        headers=human,
    ).json()["id"]
    assert InvoiceProposalRepository.get(new).status == "pending"

    from repositories.invoice_draft_repo import InvoiceDraftRepository
    from services.invoice_proposal import _fields_from_draft

    fields = _fields_from_draft(InvoiceDraftRepository.get(new))
    assert fields["rows_data"][0]["comment"] == "Projekt X"

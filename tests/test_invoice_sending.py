"""Fakturor: skapa, ändra, utfärda och markera skickad i vyn (fakturering F2).

- Skickat-markeringen (migration 064): append-only, en gällande per faktura,
  bara för en inloggad människa.
- `GET /invoices` bär `sent_on` och e-postmeddelandet.
- Nästa fakturanummer för formuläret.
- Formuläret sparat över ett väntande förslag ersätter det i tråden.
"""

import sqlite3
from datetime import date

import pytest

from db.database import db
from repositories.invoice_draft_repo import InvoiceDraftRepository
from repositories.invoice_proposal_repo import InvoiceProposalRepository
from services.invoice_draft import next_invoice_number
from tests import test_fakturering_f1 as f1

# The F1 fixtures: the year 2026, Fakturering's thread and a customer.
books = f1.books
client = f1.client
human = f1.human

TODAY = date.today().isoformat()


def _issued_invoice(books, client, human) -> str:
    draft = books.propose()
    res = client.post(
        f"/api/v1/invoice-drafts/{draft['draft_id']}/issue", headers=human
    )
    assert res.status_code == 201, res.text
    return res.json()["invoice_id"]


def _invoice_in_list(client, human, invoice_id: str) -> dict:
    res = client.get("/api/v1/invoices", headers=human)
    assert res.status_code == 200
    return next(i for i in res.json()["invoices"] if i["id"] == invoice_id)


# --- skickat ------------------------------------------------------------------


def test_issued_invoice_is_not_sent_until_marked(books, client, human):
    invoice_id = _issued_invoice(books, client, human)
    item = _invoice_in_list(client, human, invoice_id)
    assert item["sent_on"] is None
    assert item["pdf_url"] == f"/api/v1/invoices/{invoice_id}/pdf"
    email = item["email"]
    assert email["to"] == "faktura@qrtech.example"
    assert email["subject"] == "Faktura 2026-1 från Wikner Konsult AB"
    assert "bankgiro 123-4567" in email["body"]
    assert "28 000 kr" in email["body"]


def test_mark_sent_and_undo(books, client, human):
    invoice_id = _issued_invoice(books, client, human)
    res = client.post(
        f"/api/v1/invoices/{invoice_id}/sent", json={"sent_on": TODAY}, headers=human
    )
    assert res.status_code == 200, res.text
    assert _invoice_in_list(client, human, invoice_id)["sent_on"] == TODAY

    # Samma dag igen är en upprepning, inte ett fel.
    again = client.post(
        f"/api/v1/invoices/{invoice_id}/sent", json={"sent_on": TODAY}, headers=human
    )
    assert again.status_code == 200
    assert db.execute("SELECT COUNT(*) FROM invoice_sendings").fetchone()[0] == 1

    undo = client.post(f"/api/v1/invoices/{invoice_id}/sent/undo", headers=human)
    assert undo.status_code == 200
    assert _invoice_in_list(client, human, invoice_id)["sent_on"] is None
    # Raden står kvar, med en återkallelse.
    assert db.execute("SELECT COUNT(*) FROM invoice_sendings").fetchone()[0] == 1
    assert (
        db.execute("SELECT COUNT(*) FROM invoice_sending_revocations").fetchone()[0]
        == 1
    )
    actions = [
        r["action"]
        for r in db.execute(
            "SELECT action FROM audit_log WHERE entity_id = ? ORDER BY timestamp",
            (invoice_id,),
        ).fetchall()
    ]
    assert "invoice_marked_sent" in actions and "invoice_sent_undone" in actions


def test_another_day_needs_undo_first(books, client, human):
    invoice_id = _issued_invoice(books, client, human)
    client.post(
        f"/api/v1/invoices/{invoice_id}/sent", json={"sent_on": TODAY}, headers=human
    )
    res = client.post(
        f"/api/v1/invoices/{invoice_id}/sent",
        json={"sent_on": "2026-07-31"},
        headers=human,
    )
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "already_marked_sent"


def test_sent_dates_are_checked(books, client, human):
    invoice_id = _issued_invoice(books, client, human)
    before = client.post(
        f"/api/v1/invoices/{invoice_id}/sent",
        json={"sent_on": "2026-07-30"},
        headers=human,
    )
    assert before.status_code == 422
    assert before.json()["detail"]["code"] == "sent_before_invoice_date"
    future = client.post(
        f"/api/v1/invoices/{invoice_id}/sent",
        json={"sent_on": "2999-01-01"},
        headers=human,
    )
    assert future.status_code == 422
    assert future.json()["detail"]["code"] == "sent_in_future"


def test_api_key_may_not_mark_sent(books, client, human, auth_headers):
    invoice_id = _issued_invoice(books, client, human)
    for path in ("sent", "sent/undo"):
        res = client.post(
            f"/api/v1/invoices/{invoice_id}/{path}",
            json={"sent_on": TODAY},
            headers=auth_headers,
        )
        assert res.status_code == 403
        assert res.json()["detail"]["code"] == "human_only"


def test_unknown_invoice_is_404(books, client, human):
    res = client.post(
        "/api/v1/invoices/nope/sent", json={"sent_on": TODAY}, headers=human
    )
    assert res.status_code == 404


def test_sendings_are_append_only(books, client, human):
    invoice_id = _issued_invoice(books, client, human)
    client.post(
        f"/api/v1/invoices/{invoice_id}/sent", json={"sent_on": TODAY}, headers=human
    )
    client.post(f"/api/v1/invoices/{invoice_id}/sent/undo", headers=human)
    for sql in (
        "UPDATE invoice_sendings SET sent_on = '2026-08-01'",
        "DELETE FROM invoice_sendings",
        "UPDATE invoice_sending_revocations SET revoked_by = 'x'",
        "DELETE FROM invoice_sending_revocations",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    db.rollback()


def test_unissued_invoice_cannot_be_marked_in_the_database(books):
    db.execute("""
        INSERT INTO invoices (id, invoice_number, customer_name, invoice_date,
            due_date, status, amount_ex_vat, vat_amount, amount_inc_vat,
            paid_amount, created_by, created_at)
        VALUES ('old', 'X1', 'Kund', '2026-07-01', '2026-07-31', 'sent',
            100, 25, 125, 0, 'test', '2026-07-01')
        """)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO invoice_sendings (id, invoice_id, sent_on, marked_by)"
            " VALUES ('s', 'old', '2026-07-02', 'stefan')"
        )
    db.rollback()


# --- nästa nummer -------------------------------------------------------------


@pytest.mark.parametrize(
    "latest, taken, expected",
    [
        ([], [], "1"),
        (["101282"], ["101282"], "101283"),
        (["2026-13"], ["2026-13"], "2026-14"),
        (["2026-009"], ["2026-009", "2026-010"], "2026-011"),
        (["A7"], ["A7", "A8"], "A9"),
    ],
)
def test_next_invoice_number(latest, taken, expected):
    assert next_invoice_number(latest, taken) == expected


def test_next_number_route_skips_open_drafts(books, client, human):
    _issued_invoice(books, client, human)  # 2026-1
    books.propose(
        context=books.context(trigger=books.say("En till i augusti")),
        invoice_number="2026-2",
        invoice_date="2026-08-01",
    )
    res = client.get("/api/v1/invoice-drafts/next-number", headers=human)
    assert res.status_code == 200
    assert res.json() == {"invoice_number": "2026-3"}


# --- formuläret över ett förslag ----------------------------------------------


def _form(books, **overrides) -> dict:
    body = {
        "customer_id": books.customer.id,
        "invoice_date": "2026-07-31",
        "invoice_number": "2026-1",
        "reference": "Anna Andersson",
        "status": "draft",
        "rows": [
            {
                "description": "Konsulttjänster",
                "quantity": "30",
                "unit": "h",
                "unit_price": 80000,
                "vat_code": "MP1",
                "revenue_account": "3011",
                "delivery_from": "2026-06-29",
                "delivery_to": "2026-07-02",
            }
        ],
    }
    body.update(overrides)
    return body


def test_form_replaces_a_pending_proposal(books, client, human):
    old = books.propose()["draft_id"]
    res = client.post(
        f"/api/v1/invoice-drafts/{old}/replace", json=_form(books), headers=human
    )
    assert res.status_code == 200, res.text
    new = res.json()["id"]
    assert new != old
    assert InvoiceDraftRepository.get(old).status == "rejected"
    assert InvoiceProposalRepository.get(old).status == "superseded"
    assert InvoiceProposalRepository.get(new).status == "pending"
    assert res.json()["amount_ex_vat"] == 30 * 80000


def test_form_updates_an_own_draft_in_place(books, client, human):
    created = client.post(
        "/api/v1/invoice-drafts", json=_form(books), headers=human
    ).json()
    res = client.post(
        f"/api/v1/invoice-drafts/{created['id']}/replace",
        json=_form(books, rows=[{**_form(books)["rows"][0], "quantity": "2"}]),
        headers=human,
    )
    assert res.status_code == 200, res.text
    assert res.json()["id"] == created["id"]
    assert res.json()["amount_ex_vat"] == 2 * 80000


def test_discard_rejects_a_pending_proposal(books, client, human):
    old = books.propose()["draft_id"]
    res = client.post(f"/api/v1/invoice-drafts/{old}/discard", headers=human)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "rejected"
    assert InvoiceProposalRepository.get(old).status == "rejected"


def test_api_key_may_not_replace_or_discard(books, client, auth_headers):
    old = books.propose()["draft_id"]
    for path, body in (("replace", _form(books)), ("discard", None)):
        res = client.post(
            f"/api/v1/invoice-drafts/{old}/{path}", json=body, headers=auth_headers
        )
        assert res.status_code == 403


def test_customer_and_article_can_be_changed(books, client, human):
    res = client.put(
        f"/api/v1/customers/{books.customer.id}",
        json={
            "name": "QRTECH AB",
            "org_number": "556000-0001",
            "email": "ny@qrtech.example",
            "address": "Box 1",
            "payment_terms_days": 20,
        },
        headers=human,
    )
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "ny@qrtech.example"
    article = client.post(
        "/api/v1/articles",
        json={
            "article_number": "K1",
            "name": "Konsult",
            "unit_price": 100000,
            "revenue_account": "3011",
        },
        headers=human,
    ).json()
    res = client.put(
        f"/api/v1/articles/{article['id']}",
        json={
            "article_number": "K1",
            "name": "Konsulttimme",
            "unit": "h",
            "unit_price": 120000,
            "vat_code": "MP1",
            "revenue_account": "3011",
        },
        headers=human,
    )
    assert res.status_code == 200, res.text
    assert res.json()["unit_price"] == 120000


def test_form_draft_with_own_terms_and_invoice_date_as_delivery_issues(
    books, client, human
):
    body = _form(
        books,
        due_date="2026-08-10",
        delivery_from="2026-07-31",
        delivery_to="2026-07-31",
        rows=[
            {
                k: v
                for k, v in _form(books)["rows"][0].items()
                if not k.startswith("delivery")
            }
        ],
    )
    created = client.post("/api/v1/invoice-drafts", json=body, headers=human)
    assert created.status_code == 201, created.text
    assert created.json()["due_date"] == "2026-08-10"
    issued = client.post(
        f"/api/v1/invoice-drafts/{created.json()['id']}/issue", headers=human
    )
    assert issued.status_code == 201, issued.text
    invoice = client.get(
        f"/api/v1/invoices/{issued.json()['invoice_id']}", headers=human
    ).json()
    assert invoice["due_date"] == "2026-08-10"
    assert invoice["payment_terms_days"] == 10

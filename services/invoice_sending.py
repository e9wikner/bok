"""A human marks an issued invoice as sent (fakturering F2, migration 064).

Bok does not e-mail invoices. The human sends the stored PDF and marks the
invoice as sent here, with the day it went out; the view Fakturor then
moves it from "Att skicka" to the unpaid ones. A wrong marking is undone by
a revocation row; the marking row stays. Both are audit-logged.

`email_for` composes the e-mail the human sends -- recipient, subject and
text -- so that the frontend only opens the mail client with it.
"""

from dataclasses import dataclass
from datetime import date
from typing import Optional

from db.database import db
from domain.invoice_models import Invoice, InvoiceSending, InvoiceStatus
from domain.types import AuditAction
from repositories.audit_repo import AuditRepository
from repositories.invoice_repo import InvoiceRepository
from repositories.invoice_sending_repo import InvoiceSendingRepository


@dataclass
class InvoiceSendingError(Exception):
    """`code` is the API's error code; `status` the HTTP status it maps to."""

    code: str
    message: str
    status: int = 409

    def __str__(self) -> str:
        return self.message


class InvoiceSendingService:
    def mark_sent(
        self,
        invoice_id: str,
        *,
        sent_on: date,
        actor: str,
        today: Optional[date] = None,
    ) -> InvoiceSending:
        """Mark *invoice_id* as sent on *sent_on*. A second press with the
        same day is a replay and returns the current marking; another day is a
        conflict -- undo first."""
        invoice = InvoiceRepository.get(invoice_id)
        if invoice is None:
            raise InvoiceSendingError("invoice_not_found", "No such invoice", 404)
        if invoice.issued_at is None:
            raise InvoiceSendingError(
                "invoice_not_issued", "Only an issued invoice can be marked as sent"
            )
        if invoice.status == InvoiceStatus.CANCELLED:
            raise InvoiceSendingError(
                "invoice_cancelled", "A cancelled invoice cannot be sent"
            )
        today = today or date.today()
        if sent_on < invoice.invoice_date:
            raise InvoiceSendingError(
                "sent_before_invoice_date",
                "The invoice cannot be sent before its invoice date",
                422,
            )
        if sent_on > today:
            raise InvoiceSendingError(
                "sent_in_future", "The sending day cannot be in the future", 422
            )
        current = InvoiceSendingRepository.current_for(invoice_id)
        if current is not None:
            if current.sent_on == sent_on:
                return current
            raise InvoiceSendingError(
                "already_marked_sent",
                "The invoice is already marked as sent on another day; undo that first",
            )
        try:
            sending = InvoiceSendingRepository.create(
                invoice_id=invoice_id, sent_on=sent_on, marked_by=actor, _commit=False
            )
            AuditRepository.log(
                "invoice",
                invoice_id,
                AuditAction.INVOICE_MARKED_SENT.value,
                actor=actor,
                payload={"sending_id": sending.id, "sent_on": sent_on.isoformat()},
                _commit=False,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return sending

    def undo(self, invoice_id: str, *, actor: str) -> Optional[InvoiceSending]:
        """End the invoice's current marking. `None` when there is none -- a
        replay of an undo is not an error."""
        current = InvoiceSendingRepository.current_for(invoice_id)
        if current is None:
            if InvoiceRepository.get(invoice_id) is None:
                raise InvoiceSendingError("invoice_not_found", "No such invoice", 404)
            return None
        try:
            InvoiceSendingRepository.revoke(current.id, revoked_by=actor, _commit=False)
            AuditRepository.log(
                "invoice",
                invoice_id,
                AuditAction.INVOICE_SENT_UNDONE.value,
                actor=actor,
                payload={
                    "sending_id": current.id,
                    "sent_on": current.sent_on.isoformat(),
                },
                _commit=False,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return InvoiceSendingRepository.get(current.id)


def email_for(invoice: Invoice, company: Optional[dict]) -> dict:
    """The e-mail the human sends with the PDF: `to` (the customer's address,
    or `None`), `subject` and `body`. Plain text, Swedish, like the PDF."""
    company = company or {}
    name = (company.get("name") or "").strip()
    number = invoice.invoice_number
    subject = f"Faktura {number}" + (f" från {name}" if name else "")
    amount = _kronor(invoice.amount_inc_vat)
    lines = [
        "Hej,",
        "",
        f"Här kommer faktura {number} på {amount} kr, "
        f"att betala senast {invoice.due_date.isoformat()}.",
    ]
    pay = []
    if company.get("bankgiro"):
        pay.append(f"bankgiro {company['bankgiro']}")
    if company.get("plusgiro"):
        pay.append(f"plusgiro {company['plusgiro']}")
    if pay:
        lines.append(
            f"Betala till {' eller '.join(pay)} och ange fakturanummer {number}."
        )
    lines += ["", "Fakturan finns som PDF i bilagan.", "", "Vänliga hälsningar"]
    if name:
        lines.append(name)
    return {
        "to": (invoice.customer_email or "").strip() or None,
        "subject": subject,
        "body": "\n".join(lines),
    }


def _kronor(ore: int) -> str:
    kronor, rest = divmod(abs(ore), 100)
    text = f"{kronor:,}".replace(",", " ")
    if rest:
        text += f",{rest:02d}"
    return ("-" if ore < 0 else "") + text

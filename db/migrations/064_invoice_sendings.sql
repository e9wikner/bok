-- Migration 064: a human marks an issued invoice as sent (fakturering F2)
--
-- Bok does not e-mail invoices: the human downloads the stored PDF and sends
-- it. The view Fakturor then asks whether it has been sent, so that an
-- invoice that was issued but never sent does not sit among the unpaid ones
-- as if the customer had it.
--
-- `invoices.sent_at` cannot carry this: migration 038 locks every column of
-- an issued invoice but `status` and `paid_amount`, and `status = 'sent'` is
-- set at issuing whether anything was sent or not. The marking lives here
-- instead, append-only like the intake links (035): a wrong marking is undone
-- by a row in `invoice_sending_revocations`, and the marking row stays. The
-- *current* marking of an invoice is the newest one without a revocation;
-- `current_invoice_sendings` is that set.
--
-- Service: services/invoice_sending.py. Only a logged-in human marks or
-- undoes (`POST /api/v1/invoices/{id}/sent`, `/sent/undo`); the API key gets
-- `403 human_only`. Test: tests/test_invoice_sending.py.

BEGIN;

CREATE TABLE IF NOT EXISTS invoice_sendings (
    id          TEXT PRIMARY KEY,
    invoice_id  TEXT NOT NULL REFERENCES invoices(id),
    sent_on     DATE NOT NULL,
    marked_by   TEXT NOT NULL,
    marked_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_invoice_sendings_invoice
    ON invoice_sendings(invoice_id, marked_at);

CREATE TABLE IF NOT EXISTS invoice_sending_revocations (
    sending_id  TEXT PRIMARY KEY NOT NULL REFERENCES invoice_sendings(id),
    revoked_by  TEXT NOT NULL,
    revoked_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Only an issued invoice can be sent.
CREATE TRIGGER IF NOT EXISTS invoice_sending_needs_issued_invoice
BEFORE INSERT ON invoice_sendings
WHEN NOT EXISTS (
    SELECT 1 FROM invoices i WHERE i.id = NEW.invoice_id AND i.issued_at IS NOT NULL
)
BEGIN
    SELECT RAISE(ABORT, 'only an issued invoice can be marked as sent');
END;

CREATE VIEW IF NOT EXISTS current_invoice_sendings AS
SELECT s.*
FROM invoice_sendings s
WHERE NOT EXISTS (
    SELECT 1 FROM invoice_sending_revocations r WHERE r.sending_id = s.id
);

-- At most one current marking per invoice: another date means undoing first.
CREATE TRIGGER IF NOT EXISTS one_current_sending_per_invoice
BEFORE INSERT ON invoice_sendings
WHEN EXISTS (
    SELECT 1 FROM current_invoice_sendings c WHERE c.invoice_id = NEW.invoice_id
)
BEGIN
    SELECT RAISE(ABORT, 'invoice is already marked as sent');
END;

CREATE TRIGGER IF NOT EXISTS prevent_update_invoice_sendings
BEFORE UPDATE ON invoice_sendings
BEGIN SELECT RAISE(ABORT, 'invoice sendings are append-only'); END;

CREATE TRIGGER IF NOT EXISTS prevent_delete_invoice_sendings
BEFORE DELETE ON invoice_sendings
BEGIN SELECT RAISE(ABORT, 'invoice sendings are append-only'); END;

CREATE TRIGGER IF NOT EXISTS prevent_update_invoice_sending_revocations
BEFORE UPDATE ON invoice_sending_revocations
BEGIN SELECT RAISE(ABORT, 'invoice sending revocations are append-only'); END;

CREATE TRIGGER IF NOT EXISTS prevent_delete_invoice_sending_revocations
BEFORE DELETE ON invoice_sending_revocations
BEGIN SELECT RAISE(ABORT, 'invoice sending revocations are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (64);

COMMIT;

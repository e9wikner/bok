-- Migration 065: en egen kommentar per fakturarad.
--
-- The row's free text in the KOMMENTAR column of the invoice, next to its
-- delivery. Test: tests/test_fakturarad_kommentar.py.
--
-- Nullable, so rows from before stay as they are. The triggers from 038 guard
-- whole rows of issued invoices and cover the new column too.

BEGIN;

ALTER TABLE invoice_draft_rows ADD COLUMN comment TEXT;
ALTER TABLE invoice_rows ADD COLUMN comment TEXT;

INSERT OR IGNORE INTO schema_version (version) VALUES (65);

COMMIT;

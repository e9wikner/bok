-- Migration 057: underlagstolkning -- the invoice number the model read
--
-- `tolka_underlag` takes the document's invoice number. The matching leaves
-- out a voucher whose text names another invoice number (a subscription's
-- next invoice has the same amount as the last, and its date can fall days
-- after the payment of the last). The number is stored with the
-- interpretation so the read path shows what the match was made on. NULL
-- for older rows and when the model gave none.
--
-- 030's two triggers cover the column unchanged: they fire on any UPDATE or
-- DELETE of the table, whatever the column.

ALTER TABLE intake_interpretations ADD COLUMN invoice_number TEXT;

INSERT OR IGNORE INTO schema_version (version) VALUES (57);

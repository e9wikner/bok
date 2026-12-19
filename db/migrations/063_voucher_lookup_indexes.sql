-- Indexes for the derived voucher fields (repositories/voucher_repo.py).
--
-- A voucher's "family" is the voucher and the posted corrections that point
-- at it (`_FAMILY_SQL`: `correction_of = vouchers.id`). Every listed voucher
-- reads it several times -- makulerad, statement coverage, the uncovered
-- statement accounts -- and without an index on `correction_of` each read
-- scanned the whole table, so a list grew with the square of the ledger.
--
-- `fiscal_year_id` is what the views and the reports filter on.
--
-- Partial, because nearly every `correction_of` is NULL: SQLite then rates
-- the index as small and uses it with or without ANALYZE statistics, where
-- a full index lost to `idx_vouchers_status` (two values, `status = 'posted'`).
--
-- Only indexes: no row of a posted voucher is touched (migration 014).
CREATE INDEX IF NOT EXISTS idx_vouchers_correction_of ON vouchers(correction_of)
    WHERE correction_of IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_vouchers_fiscal_year ON vouchers(fiscal_year_id, status);


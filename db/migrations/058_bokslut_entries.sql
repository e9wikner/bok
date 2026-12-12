-- Migration 058: bokslutsposterna som förslag (issue #72)
--
-- `foresla_bokslutsposter` lays out the year's closing entries one at a
-- time in the Bokslut thread (`services/bokslut_entries.py`): the VAT
-- settlement, the choice of periodiseringsfond, the set-aside, the tax, the
-- year's result and, after the årsstämma, the disposition of last year's
-- result. Each card is a row here: a draft (`voucher_id`) or the choice
-- card (`decision_id`, with the option that sets aside `amount_ore`, the
-- amount the human saw).
--
-- A row says which drafts are closing entries: only a logged-in human may
-- post one, the press records the underlag waiver `none`, and the posting
-- lays out the next card. Append-only: whether a card is still pending is
-- read from the draft or the decision, never written back here.

BEGIN;

CREATE TABLE IF NOT EXISTS bokslut_entries (
    id                   TEXT PRIMARY KEY,
    fiscal_year_id       TEXT NOT NULL REFERENCES fiscal_years(id),
    kind                 TEXT NOT NULL CHECK (kind IN (
                             'moms', 'periodiseringsfond_val', 'periodiseringsfond',
                             'skatt', 'resultat', 'disposition')),
    voucher_id           TEXT,
    decision_id          TEXT REFERENCES decisions(id),
    set_aside_option_id  TEXT,
    amount_ore           INTEGER,
    created_by           TEXT NOT NULL,
    created_at           TIMESTAMP NOT NULL,
    CHECK ((voucher_id IS NULL) != (decision_id IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_bokslut_entries_year
    ON bokslut_entries(fiscal_year_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_bokslut_entries_voucher
    ON bokslut_entries(voucher_id) WHERE voucher_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_bokslut_entries_decision
    ON bokslut_entries(decision_id) WHERE decision_id IS NOT NULL;

CREATE TRIGGER prevent_update_bokslut_entries
BEFORE UPDATE ON bokslut_entries
BEGIN SELECT RAISE(ABORT, 'bokslut entries are append-only'); END;

CREATE TRIGGER prevent_delete_bokslut_entries
BEFORE DELETE ON bokslut_entries
BEGIN SELECT RAISE(ABORT, 'bokslut entries are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (58);

COMMIT;

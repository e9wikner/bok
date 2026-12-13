-- Migration 060: ett avstående i intagspasset som ett beslut med alternativ.
-- Service: services/abstention_card.py. Test: tests/test_abstention_card.py.
--
-- When the intake pass abstains from an underlag it lays out 2-3 concrete
-- alternatives (`registrera_avstaende` with `options`). The server raises a
-- decision card in Verifikationer's thread with those alternatives and a way
-- out, and the underlag waits on it: it stays `pending`, but is out of the
-- pass's queue while the card is pending (`repositories/intake_repo.py`), the
-- same as an underlag waiting on a fiscal-year card (041).
--
-- `abstention_card_options` holds what each alternative tells the pass. A
-- press on one puts the waiting underlag back in the queue with that text as
-- its guidance, and the pass books it; a free-text answer does the same with
-- the human's own words. The way out records the underlag as failed.
--
-- `abstention_card_sources` are the underlag waiting on the card. A similar
-- abstention (the same question about another underlag) joins the pending
-- card instead of raising a second one, so one answer covers them all.
--
-- A card moves only out of `pending`; options and sources are append-only.

CREATE TABLE IF NOT EXISTS abstention_cards (
    id              TEXT PRIMARY KEY,
    decision_id     TEXT NOT NULL UNIQUE,
    exit_option_id  TEXT NOT NULL,
    thread_id       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at     TIMESTAMP,
    resolved_by     TEXT,
    FOREIGN KEY (decision_id) REFERENCES decisions(id),
    FOREIGN KEY (exit_option_id) REFERENCES decision_options(id),
    FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE,
    CHECK (status IN ('pending', 'answered', 'declined', 'superseded'))
);

CREATE INDEX IF NOT EXISTS idx_abstention_cards_status
    ON abstention_cards(status);

CREATE TRIGGER IF NOT EXISTS abstention_cards_only_from_pending
BEFORE UPDATE ON abstention_cards
WHEN OLD.status != 'pending'
    OR NEW.id != OLD.id
    OR NEW.decision_id != OLD.decision_id
    OR NEW.exit_option_id != OLD.exit_option_id
    OR NEW.thread_id != OLD.thread_id
    OR NEW.created_by != OLD.created_by
    OR NEW.created_at != OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'an abstention card moves only out of pending');
END;

CREATE TRIGGER IF NOT EXISTS prevent_delete_abstention_cards
BEFORE DELETE ON abstention_cards
BEGIN SELECT RAISE(ABORT, 'abstention cards are append-only'); END;

CREATE TABLE IF NOT EXISTS abstention_card_options (
    card_id     TEXT NOT NULL,
    option_id   TEXT NOT NULL,
    guidance    TEXT NOT NULL,
    PRIMARY KEY (card_id, option_id),
    FOREIGN KEY (card_id) REFERENCES abstention_cards(id),
    FOREIGN KEY (option_id) REFERENCES decision_options(id),
    CHECK (length(trim(guidance)) > 0)
);

CREATE TRIGGER IF NOT EXISTS prevent_update_abstention_card_options
BEFORE UPDATE ON abstention_card_options
BEGIN SELECT RAISE(ABORT, 'abstention card options are append-only'); END;

CREATE TRIGGER IF NOT EXISTS prevent_delete_abstention_card_options
BEFORE DELETE ON abstention_card_options
BEGIN SELECT RAISE(ABORT, 'abstention card options are append-only'); END;

CREATE TABLE IF NOT EXISTS abstention_card_sources (
    card_id           TEXT NOT NULL,
    intake_source_id  TEXT NOT NULL,
    summary           TEXT NOT NULL,
    error_detail      TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (card_id, intake_source_id),
    FOREIGN KEY (card_id) REFERENCES abstention_cards(id),
    FOREIGN KEY (intake_source_id) REFERENCES intake_sources(id)
);

CREATE INDEX IF NOT EXISTS idx_abstention_card_sources_source
    ON abstention_card_sources(intake_source_id);

CREATE TRIGGER IF NOT EXISTS prevent_update_abstention_card_sources
BEFORE UPDATE ON abstention_card_sources
BEGIN SELECT RAISE(ABORT, 'abstention card sources are append-only'); END;

CREATE TRIGGER IF NOT EXISTS prevent_delete_abstention_card_sources
BEFORE DELETE ON abstention_card_sources
BEGIN SELECT RAISE(ABORT, 'abstention card sources are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (60);

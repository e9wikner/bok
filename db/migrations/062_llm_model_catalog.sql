-- The models a human may choose from, refreshed from the gateways' published
-- catalogue instead of only a table in the code.
--
-- Service: services/llm_catalog.py. Test: tests/test_llm_catalog.py.
--
-- Append-only, like the model choice (migration 061): a refresh is one row
-- in `llm_catalog_refreshes` and one row per model in `llm_catalog_models`,
-- and the catalogue in force is the newest refresh's models. With no refresh
-- the built-in table in `services/llm/__init__.py` applies. A model the
-- provider has retired is simply absent from the next refresh; the rows of
-- earlier refreshes stay as the record of what was offered, and at which
-- price. Only a logged-in human may refresh
-- (`POST /api/v1/agent/models/refresh`); the API key gets `403 human_only`.
-- Prices are integer öre per million tokens, as in `services.llm.ModelPrice`.

BEGIN;

CREATE TABLE IF NOT EXISTS llm_catalog_refreshes (
    id           TEXT PRIMARY KEY,
    source       TEXT NOT NULL,
    refreshed_by TEXT NOT NULL,
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS llm_catalog_models (
    refresh_id                        TEXT NOT NULL
                                      REFERENCES llm_catalog_refreshes(id),
    model                             TEXT NOT NULL,
    protocol                          TEXT NOT NULL
                                      CHECK (protocol IN ('messages', 'chat')),
    input_ore_per_million_tokens      INTEGER NOT NULL,
    output_ore_per_million_tokens     INTEGER NOT NULL,
    cache_read_ore_per_million_tokens INTEGER NOT NULL,
    position                          INTEGER NOT NULL,
    PRIMARY KEY (refresh_id, model)
);

CREATE TRIGGER prevent_update_llm_catalog_refreshes
BEFORE UPDATE ON llm_catalog_refreshes
BEGIN SELECT RAISE(ABORT, 'llm catalog refreshes are append-only'); END;

CREATE TRIGGER prevent_delete_llm_catalog_refreshes
BEFORE DELETE ON llm_catalog_refreshes
BEGIN SELECT RAISE(ABORT, 'llm catalog refreshes are append-only'); END;

CREATE TRIGGER prevent_update_llm_catalog_models
BEFORE UPDATE ON llm_catalog_models
BEGIN SELECT RAISE(ABORT, 'llm catalog models are append-only'); END;

CREATE TRIGGER prevent_delete_llm_catalog_models
BEFORE DELETE ON llm_catalog_models
BEGIN SELECT RAISE(ABORT, 'llm catalog models are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (62);

COMMIT;

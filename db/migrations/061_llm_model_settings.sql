-- The model the agent runs on, chosen in the frontend instead of an
-- environment variable (`LLM_DEFAULT_MODEL`).
--
-- Service: services/llm_selection.py. Test: tests/test_llm_selection.py.
--
-- Append-only, like a payroll auto-booking choice (migration 054): each
-- change is a new row, the current choice is the newest row, and no row
-- means the built-in fallback (`config.LLM_FALLBACK_MODEL`). The gateway
-- (provider) is the model id's prefix, so one column holds both. Only a
-- logged-in human may write it (`PUT /api/v1/agent/model`); the API key gets
-- `403 human_only`. The one other row is the first start's carry-over of a
-- priced `LLM_DEFAULT_MODEL`, made only while the table is empty
-- (`services/llm_selection.py::adopt_legacy_model`). API keys stay in the
-- environment: a secret is not a setting.

BEGIN;

CREATE TABLE IF NOT EXISTS llm_model_settings (
    id          TEXT PRIMARY KEY,
    model       TEXT NOT NULL,
    set_by      TEXT NOT NULL,
    created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TRIGGER prevent_update_llm_model_settings
BEFORE UPDATE ON llm_model_settings
BEGIN SELECT RAISE(ABORT, 'llm model settings are append-only'); END;

CREATE TRIGGER prevent_delete_llm_model_settings
BEFORE DELETE ON llm_model_settings
BEGIN SELECT RAISE(ABORT, 'llm model settings are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (61);

COMMIT;

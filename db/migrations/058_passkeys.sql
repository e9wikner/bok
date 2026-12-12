-- Migration 058: passkeys (WebAuthn), issue #86
--
-- A logged-in human registers a passkey (Face ID, Touch ID) under
-- Inställningar; logging in with it gives the same JWT as the password
-- (`services/passkey.py`). Only the passkey's public key is stored.
--
-- All three tables are append-only. A passkey ends when a row in
-- `passkey_revocations` names it. Every login with it is a row in
-- `passkey_uses`, which also carries the authenticator's signature counter:
-- the current counter is the highest one used, so nothing is ever updated.

BEGIN;

CREATE TABLE IF NOT EXISTS passkeys (
    id              TEXT PRIMARY KEY,
    -- The authenticator's credential id, base64url without padding.
    credential_id   TEXT NOT NULL UNIQUE,
    -- The COSE public key, as the authenticator gave it.
    public_key      BLOB NOT NULL,
    -- The account the passkey logs in as (`AUTH_USERNAME` when registered).
    username        TEXT NOT NULL,
    name            TEXT NOT NULL,
    sign_count      INTEGER NOT NULL DEFAULT 0,
    -- JSON list of transports ("internal", "hybrid", ...), may be empty.
    transports      TEXT NOT NULL DEFAULT '[]',
    created_by      TEXT NOT NULL,
    created_at      TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS passkey_revocations (
    passkey_id  TEXT PRIMARY KEY NOT NULL REFERENCES passkeys(id),
    revoked_by  TEXT NOT NULL,
    created_at  TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS passkey_uses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    passkey_id  TEXT NOT NULL REFERENCES passkeys(id),
    sign_count  INTEGER NOT NULL,
    used_at     TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_passkey_uses_passkey ON passkey_uses(passkey_id);

CREATE TRIGGER prevent_update_passkeys
BEFORE UPDATE ON passkeys
BEGIN SELECT RAISE(ABORT, 'passkeys are append-only'); END;

CREATE TRIGGER prevent_delete_passkeys
BEFORE DELETE ON passkeys
BEGIN SELECT RAISE(ABORT, 'passkeys are append-only'); END;

CREATE TRIGGER prevent_update_passkey_revocations
BEFORE UPDATE ON passkey_revocations
BEGIN SELECT RAISE(ABORT, 'passkey revocations are append-only'); END;

CREATE TRIGGER prevent_delete_passkey_revocations
BEFORE DELETE ON passkey_revocations
BEGIN SELECT RAISE(ABORT, 'passkey revocations are append-only'); END;

CREATE TRIGGER prevent_update_passkey_uses
BEFORE UPDATE ON passkey_uses
BEGIN SELECT RAISE(ABORT, 'passkey uses are append-only'); END;

CREATE TRIGGER prevent_delete_passkey_uses
BEFORE DELETE ON passkey_uses
BEGIN SELECT RAISE(ABORT, 'passkey uses are append-only'); END;

INSERT OR IGNORE INTO schema_version (version) VALUES (58);

COMMIT;

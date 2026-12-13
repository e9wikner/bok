"""Passkeys (issue #86, migration 059, services/passkey.py): a logged-in human
registers one, and logging in with it gives the same JWT as the password.

The authenticator is a software one: a P-256 key that signs what a browser's
platform authenticator would, with attestation `none`.
"""

import hashlib
import json
import os
import sqlite3
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from api.main import app
from config import settings
from db.database import db
from services import passkey as passkey_module
from services.auth import AuthService, reset_login_throttle

RP_ID = "bok.example"
ORIGIN = "https://bok.example"


@pytest.fixture(autouse=True)
def passkeys_on(monkeypatch):
    monkeypatch.setattr(settings, "webauthn_rp_id", RP_ID)
    monkeypatch.setattr(settings, "webauthn_origins", ORIGIN)
    passkey_module.reset_challenges()
    reset_login_throttle()
    yield
    passkey_module.reset_challenges()
    reset_login_throttle()


@pytest.fixture
def client(test_db):
    return TestClient(app)


@pytest.fixture
def human_headers():
    token = AuthService().create_jwt(settings.auth_username)
    return {"Authorization": f"Bearer {token}"}


class Authenticator:
    """A platform authenticator in software."""

    def __init__(self, rp_id: str = RP_ID, origin: str = ORIGIN):
        self.rp_id = rp_id
        self.origin = origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.sign_count = 0
        self.user_handle = b""

    def _cose_key(self) -> bytes:
        numbers = self.key.public_key().public_numbers()
        return cbor2.dumps(
            {
                1: 2,
                3: -7,
                -1: 1,
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )

    def _client_data(self, kind: str, challenge: str) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": challenge,
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode()

    def create(self, options: dict) -> dict:
        self.user_handle = base64url_to_bytes(options["user"]["id"])
        client_data = self._client_data("webauthn.create", options["challenge"])
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([0x45])  # UP | UV | AT
            + struct.pack(">I", self.sign_count)
            + bytes(16)
            + struct.pack(">H", len(self.credential_id))
            + self.credential_id
            + self._cose_key()
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        cid = bytes_to_base64url(self.credential_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "attestationObject": bytes_to_base64url(attestation),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def get(self, options: dict, *, bump: bool = True) -> dict:
        if bump:
            self.sign_count += 1
        client_data = self._client_data("webauthn.get", options["challenge"])
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([0x05])  # UP | UV
            + struct.pack(">I", self.sign_count)
        )
        signature = self.key.sign(
            auth_data + hashlib.sha256(client_data).digest(), ec.ECDSA(hashes.SHA256())
        )
        cid = bytes_to_base64url(self.credential_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(signature),
                "userHandle": bytes_to_base64url(self.user_handle),
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }


def register(client, headers, authenticator, name="iPhone"):
    start = client.post("/api/v1/auth/passkey/register/options", headers=headers)
    assert start.status_code == 200, start.text
    body = start.json()
    return client.post(
        "/api/v1/auth/passkey/register/verify",
        headers=headers,
        json={
            "challenge_id": body["challenge_id"],
            "credential": authenticator.create(body["options"]),
            "name": name,
        },
    )


def login(client, authenticator, **kwargs):
    start = client.post("/api/v1/auth/passkey/login/options")
    assert start.status_code == 200, start.text
    body = start.json()
    return client.post(
        "/api/v1/auth/passkey/login/verify",
        json={
            "challenge_id": body["challenge_id"],
            "credential": authenticator.get(body["options"], **kwargs),
        },
    )


@pytest.fixture
def registered(client, human_headers):
    authenticator = Authenticator()
    response = register(client, human_headers, authenticator)
    assert response.status_code == 201, response.text
    return authenticator, response.json()


def test_config_says_whether_passkeys_are_on(client, monkeypatch):
    assert client.get("/api/v1/auth/passkey/config").json() == {"enabled": True}
    monkeypatch.setattr(settings, "webauthn_rp_id", "")
    assert client.get("/api/v1/auth/passkey/config").json() == {"enabled": False}
    response = client.post("/api/v1/auth/passkey/login/options")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "passkeys_disabled"


def test_a_human_registers_a_passkey(client, human_headers, registered):
    _, passkey = registered
    assert passkey["name"] == "iPhone"
    assert passkey["created_by"] == settings.auth_username
    assert "public_key" not in passkey

    listed = client.get("/api/v1/auth/passkeys", headers=human_headers).json()
    assert [p["id"] for p in listed["passkeys"]] == [passkey["id"]]

    audit = db.execute(
        "SELECT action, actor FROM audit_log WHERE entity_type = 'passkey'"
        " AND entity_id = ?",
        (passkey["id"],),
    ).fetchall()
    assert [(r["action"], r["actor"]) for r in audit] == [
        ("passkey_registered", settings.auth_username)
    ]


def test_registration_options_exclude_the_registered_passkeys(
    client, human_headers, registered
):
    authenticator, _ = registered
    options = client.post(
        "/api/v1/auth/passkey/register/options", headers=human_headers
    ).json()["options"]
    assert [c["id"] for c in options["excludeCredentials"]] == [
        bytes_to_base64url(authenticator.credential_id)
    ]
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"


@pytest.mark.parametrize(
    "path",
    [
        ("post", "/api/v1/auth/passkey/register/options"),
        ("post", "/api/v1/auth/passkey/register/verify"),
        ("get", "/api/v1/auth/passkeys"),
        ("post", "/api/v1/auth/passkeys/x/revoke"),
    ],
)
def test_the_api_key_cannot_manage_passkeys(client, auth_headers, path):
    method, url = path
    response = client.request(
        method.upper(),
        url,
        headers=auth_headers,
        json={"challenge_id": "x", "credential": {}},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "human_only"


def test_login_with_a_passkey_gives_the_password_logins_jwt(
    client, registered, auth_headers
):
    authenticator, passkey = registered
    response = login(client, authenticator)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"] == {"username": settings.auth_username}
    assert body["token_type"] == "bearer"
    claims = AuthService().verify_jwt(body["access_token"])
    assert claims["sub"] == settings.auth_username

    # It works where only a human may go.
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/api/v1/auth/passkeys", headers=headers).status_code == 200
    assert client.get("/api/v1/auth/me", headers=headers).json() == {
        "username": settings.auth_username
    }

    listed = client.get("/api/v1/auth/passkeys", headers=headers).json()
    assert listed["passkeys"][0]["last_used_at"] is not None


def test_a_challenge_is_answered_once(client, registered):
    authenticator, _ = registered
    start = client.post("/api/v1/auth/passkey/login/options").json()
    credential = authenticator.get(start["options"])
    payload = {"challenge_id": start["challenge_id"], "credential": credential}
    assert (
        client.post("/api/v1/auth/passkey/login/verify", json=payload).status_code
        == 200
    )
    again = client.post("/api/v1/auth/passkey/login/verify", json=payload)
    assert again.status_code == 400
    assert again.json()["detail"]["code"] == "passkey_challenge_invalid"


def test_a_registration_challenge_does_not_log_in(client, human_headers, registered):
    authenticator, _ = registered
    start = client.post(
        "/api/v1/auth/passkey/register/options", headers=human_headers
    ).json()
    response = client.post(
        "/api/v1/auth/passkey/login/verify",
        json={
            "challenge_id": start["challenge_id"],
            "credential": authenticator.get(start["options"]),
        },
    )
    assert response.status_code == 400


def test_an_unknown_passkey_is_refused(client, registered):
    response = login(client, Authenticator())
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "passkey_refused"


def test_a_passkey_for_another_site_is_refused(client, human_headers):
    # Registered for this site, then used from another origin.
    authenticator = Authenticator()
    assert register(client, human_headers, authenticator).status_code == 201
    authenticator.origin = "https://evil.example"
    assert login(client, authenticator).status_code == 401


def test_a_replayed_signature_counter_is_refused(client, registered):
    authenticator, _ = registered
    assert login(client, authenticator).status_code == 200
    # A clone would answer with the same counter.
    assert login(client, authenticator, bump=False).status_code == 401
    assert login(client, authenticator).status_code == 200


def test_a_revoked_passkey_no_longer_logs_in(client, human_headers, registered):
    authenticator, passkey = registered
    response = client.post(
        f"/api/v1/auth/passkeys/{passkey['id']}/revoke", headers=human_headers
    )
    assert response.status_code == 200
    assert response.json()["revoked_at"] is not None
    assert login(client, authenticator).status_code == 401
    listed = client.get("/api/v1/auth/passkeys", headers=human_headers).json()
    assert listed["passkeys"] == []
    # The row stays.
    assert (
        db.execute(
            "SELECT COUNT(*) FROM passkeys WHERE id = ?", (passkey["id"],)
        ).fetchone()[0]
        == 1
    )


def test_a_passkey_logs_in_only_as_the_configured_user(client, registered, monkeypatch):
    authenticator, _ = registered
    monkeypatch.setattr(settings, "auth_username", "someone-else")
    assert login(client, authenticator).status_code == 401


def test_failed_passkey_logins_count_against_the_throttle(client, registered):
    authenticator, _ = registered
    stranger = Authenticator()
    for _ in range(5):
        assert login(client, stranger).status_code == 401
    response = login(client, authenticator)
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_the_same_passkey_cannot_be_registered_twice(client, human_headers, registered):
    authenticator, _ = registered
    response = register(client, human_headers, authenticator)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "passkey_exists"


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE passkeys SET name = 'x'",
        "DELETE FROM passkeys",
        "UPDATE passkey_uses SET sign_count = 0",
        "DELETE FROM passkey_uses",
    ],
)
def test_passkey_rows_are_append_only(client, registered, sql):
    authenticator, _ = registered
    assert login(client, authenticator).status_code == 200
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(sql)


def test_revocations_are_append_only(client, human_headers, registered):
    _, passkey = registered
    client.post(f"/api/v1/auth/passkeys/{passkey['id']}/revoke", headers=human_headers)
    for sql in (
        "UPDATE passkey_revocations SET revoked_by = 'x'",
        "DELETE FROM passkey_revocations",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(sql)

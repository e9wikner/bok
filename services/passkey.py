"""Passkeys (WebAuthn), issue #86, migration 059.

A logged-in human registers a passkey under Inställningar; logging in with
it gives the same JWT as the password (`AuthService.create_jwt`). The
password stays as the fallback.

Passkeys are off until `WEBAUTHN_RP_ID` and `WEBAUTHN_ORIGIN` are set: a
browser offers one only over HTTPS, for a real host name
(`deploy/hubbabubba/README.md`).

The passkeys are discoverable, so the login needs no username: the browser
lets the human pick one and says which by its credential id. A passkey logs
in as the account that registered it, and only while that is still
`AUTH_USERNAME`.

Challenges live in memory, as the failed-login throttle does: one API
process, one user. Each is single-use and lives `CHALLENGE_TTL_SECONDS`. A
failed passkey login counts against the same throttle as a wrong password.
"""

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from config import settings
from db.database import db
from domain.types import AuditAction
from repositories.audit_repo import AuditRepository
from repositories.passkey_repository import Passkey, PasskeyRepository

CHALLENGE_TTL_SECONDS = 300
#: Login options are public, so the pending challenges are capped; the
#: oldest goes first.
MAX_PENDING_CHALLENGES = 64
MAX_NAME_LENGTH = 80


class PasskeyError(Exception):
    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class _Pending:
    challenge: bytes
    purpose: str  # "register" | "login"
    username: Optional[str]
    expires: float


_lock = threading.Lock()
_pending: Dict[str, _Pending] = {}


def reset_challenges() -> None:
    """Forget every pending challenge (used by tests)."""
    with _lock:
        _pending.clear()


def _store(challenge: bytes, purpose: str, username: Optional[str]) -> str:
    challenge_id = secrets.token_urlsafe(16)
    now = time.monotonic()
    with _lock:
        for key in [k for k, p in _pending.items() if p.expires <= now]:
            del _pending[key]
        while len(_pending) >= MAX_PENDING_CHALLENGES:
            del _pending[next(iter(_pending))]
        _pending[challenge_id] = _Pending(
            challenge, purpose, username, now + CHALLENGE_TTL_SECONDS
        )
    return challenge_id


def _take(challenge_id: str, purpose: str) -> _Pending:
    """The pending challenge, removed: a challenge is answered once."""
    with _lock:
        pending = _pending.pop(challenge_id, None)
    if (
        pending is None
        or pending.purpose != purpose
        or pending.expires <= time.monotonic()
    ):
        raise PasskeyError(
            "passkey_challenge_invalid",
            "The passkey challenge is unknown, used or expired; start again",
            400,
        )
    return pending


def enabled() -> bool:
    return bool(settings.webauthn_rp_id and settings.webauthn_origins_list)


def _require_enabled() -> None:
    if not enabled():
        raise PasskeyError(
            "passkeys_disabled",
            "Passkeys are off: set WEBAUTHN_RP_ID and WEBAUTHN_ORIGIN",
            404,
        )


def _user_handle(username: str) -> bytes:
    """A stable WebAuthn user handle that is not the username itself."""
    return hashlib.sha256(f"bok-user:{username}".encode("utf-8")).digest()[:32]


def _transports(values: List[str]) -> List[AuthenticatorTransport]:
    known = {t.value: t for t in AuthenticatorTransport}
    return [known[v] for v in values if v in known]


def _options_json(options: Any) -> dict:
    return json.loads(options_to_json(options))


def _credential_id(credential: dict) -> str:
    raw = credential.get("rawId") or credential.get("id")
    if not isinstance(raw, str) or not raw:
        raise PasskeyError("passkey_invalid", "The credential has no id", 400)
    try:
        return bytes_to_base64url(base64url_to_bytes(raw))
    except Exception as exc:
        raise PasskeyError(
            "passkey_invalid", "The credential id is malformed", 400
        ) from exc


class PasskeyService:
    # -- registration (a logged-in human) ----------------------------------

    def registration_options(self, *, username: str) -> dict:
        _require_enabled()
        existing = [
            PublicKeyCredentialDescriptor(
                id=base64url_to_bytes(p.credential_id),
                transports=_transports(p.transports) or None,
            )
            for p in PasskeyRepository.list_active()
        ]
        options = generate_registration_options(
            rp_id=settings.webauthn_rp_id,
            rp_name=settings.webauthn_rp_name,
            user_name=username,
            user_id=_user_handle(username),
            user_display_name=username,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=existing,
        )
        challenge_id = _store(options.challenge, "register", username)
        return {"challenge_id": challenge_id, "options": _options_json(options)}

    def register(
        self, *, challenge_id: str, credential: dict, name: str, username: str
    ) -> Passkey:
        _require_enabled()
        pending = _take(challenge_id, "register")
        if pending.username != username:
            raise PasskeyError(
                "passkey_challenge_invalid",
                "The challenge was issued to another user",
                400,
            )
        name = (name or "").strip()[:MAX_NAME_LENGTH] or "Passkey"
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=pending.challenge,
                expected_rp_id=settings.webauthn_rp_id,
                expected_origin=settings.webauthn_origins_list,
                require_user_verification=True,
            )
        except WebAuthnException as exc:
            raise PasskeyError(
                "passkey_invalid", f"The passkey was not accepted: {exc}", 400
            ) from exc

        credential_id = bytes_to_base64url(verified.credential_id)
        if PasskeyRepository.find_by_credential_id(credential_id) is not None:
            raise PasskeyError(
                "passkey_exists", "This passkey is already registered", 409
            )
        response = credential.get("response") or {}
        transports = [
            t for t in (response.get("transports") or []) if isinstance(t, str)
        ]
        try:
            passkey = PasskeyRepository.create(
                credential_id=credential_id,
                public_key=verified.credential_public_key,
                username=username,
                name=name,
                sign_count=verified.sign_count,
                transports=transports,
                created_by=username,
                _commit=False,
            )
            AuditRepository.log(
                "passkey",
                passkey.id,
                AuditAction.PASSKEY_REGISTERED.value,
                actor=username,
                payload={"name": name},
                _commit=False,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return passkey

    # -- login (public) ----------------------------------------------------

    def login_options(self) -> dict:
        _require_enabled()
        options = generate_authentication_options(
            rp_id=settings.webauthn_rp_id,
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        challenge_id = _store(options.challenge, "login", None)
        return {"challenge_id": challenge_id, "options": _options_json(options)}

    def login(self, *, challenge_id: str, credential: dict) -> str:
        """Verify the passkey and return the JWT the password would give.

        Raises `PasskeyError` (401 on a refused passkey) after counting the
        failure against the login throttle; the route maps the throttle's
        own 429."""
        from services.auth import (
            AuthService,
            check_login_throttle,
            record_failed_login,
            reset_login_throttle,
        )

        _require_enabled()
        check_login_throttle()
        try:
            pending = _take(challenge_id, "login")
            passkey = PasskeyRepository.find_by_credential_id(
                _credential_id(credential)
            )
            if (
                passkey is None
                or passkey.revoked_at is not None
                or passkey.username != settings.auth_username
            ):
                raise PasskeyError("passkey_refused", "Unknown passkey", 401)
            try:
                verified = verify_authentication_response(
                    credential=credential,
                    expected_challenge=pending.challenge,
                    expected_rp_id=settings.webauthn_rp_id,
                    expected_origin=settings.webauthn_origins_list,
                    credential_public_key=passkey.public_key,
                    credential_current_sign_count=passkey.sign_count,
                    require_user_verification=True,
                )
            except WebAuthnException as exc:
                raise PasskeyError(
                    "passkey_refused", "The passkey was not accepted", 401
                ) from exc
        except PasskeyError:
            record_failed_login()
            raise

        PasskeyRepository.record_use(passkey.id, verified.new_sign_count)
        reset_login_throttle()
        return AuthService().create_jwt(passkey.username)

    # -- management (a logged-in human) ------------------------------------

    @staticmethod
    def list_active() -> List[dict]:
        return [passkey_json(p) for p in PasskeyRepository.list_active()]

    def revoke(self, passkey_id: str, *, revoked_by: str) -> Passkey:
        passkey = PasskeyRepository.get(passkey_id)
        if passkey is None:
            raise PasskeyError("passkey_not_found", "No such passkey", 404)
        if passkey.revoked_at is not None:
            return passkey
        try:
            PasskeyRepository.revoke(passkey_id, revoked_by=revoked_by, _commit=False)
            AuditRepository.log(
                "passkey",
                passkey_id,
                AuditAction.PASSKEY_REVOKED.value,
                actor=revoked_by,
                payload={"name": passkey.name},
                _commit=False,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        revoked = PasskeyRepository.get(passkey_id)
        assert revoked is not None
        return revoked


def passkey_json(p: Passkey) -> dict:
    """A passkey's record. Never its key material."""
    return {
        "id": p.id,
        "name": p.name,
        "created_by": p.created_by,
        "created_at": p.created_at,
        "last_used_at": p.last_used_at,
        "revoked_at": p.revoked_at,
    }

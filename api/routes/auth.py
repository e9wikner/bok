"""Auth routes — login (password or passkey), /me and passkey management.

`router` is public (`api/main.py`): login, password or passkey, needs no
bearer. `passkey_router` holds the passkey management, is included behind
the bearer and takes `get_human_actor`: only a logged-in human registers or
removes a passkey.
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from api.deps import get_human_actor
from services.auth import AuthService
from services.passkey import PasskeyError, PasskeyService, enabled, passkey_json

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
passkey_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


# ------------------------------------------------------------------
# Request / Response schemas
# ------------------------------------------------------------------


class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    username: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class MeResponse(BaseModel):
    username: str


class PasskeyLoginVerify(BaseModel):
    challenge_id: str
    #: The `PublicKeyCredential` as JSON (`@simplewebauthn/browser`).
    credential: Dict[str, Any]


class PasskeyRegisterVerify(BaseModel):
    challenge_id: str
    credential: Dict[str, Any]
    name: str = Field("", max_length=200)


def _passkey_http(exc: PasskeyError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return HTTPException(
        status_code=exc.status,
        detail={"error": exc.message, "code": exc.code},
        headers=headers,
    )


# ------------------------------------------------------------------
# Dependency: extract JWT from Authorization header
# ------------------------------------------------------------------


def get_bearer_token(authorization: Optional[str] = Header(None)) -> str:
    """Extract token from 'Authorization: Bearer <token>' header."""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Expected: Bearer <token>",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1]


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest):
    """Authenticate and receive a JWT access token."""
    svc = AuthService()
    token = svc.login(body.username, body.password)
    me = svc.get_me(token)
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        user=UserOut(username=me["username"]),
    )


@router.post("/logout")
async def logout():
    """Logout endpoint. JWT is stateless so just return 200 OK."""
    return {"message": "Logged out successfully"}


@router.get("/me", response_model=MeResponse)
async def get_me(token: str = Depends(get_bearer_token)):
    """Return the currently authenticated user's profile."""
    svc = AuthService()
    return svc.get_me(token)


# ------------------------------------------------------------------
# Passkeys (services/passkey.py, issue #86)
# ------------------------------------------------------------------


@router.get("/passkey/config")
async def passkey_config():
    """Whether the server takes passkeys, so the login page knows whether to
    offer one."""
    return {"enabled": enabled()}


@router.post("/passkey/login/options")
async def passkey_login_options():
    """Start a passkey login: a challenge for `navigator.credentials.get`."""
    try:
        return PasskeyService().login_options()
    except PasskeyError as exc:
        raise _passkey_http(exc)


@router.post("/passkey/login/verify", response_model=LoginResponse)
async def passkey_login_verify(body: PasskeyLoginVerify):
    """Finish a passkey login. Gives the same JWT as the password login."""
    try:
        token = PasskeyService().login(
            challenge_id=body.challenge_id, credential=body.credential
        )
    except PasskeyError as exc:
        raise _passkey_http(exc)
    me = AuthService().get_me(token)
    return LoginResponse(
        access_token=token, token_type="bearer", user=UserOut(username=me["username"])
    )


@passkey_router.post("/passkey/register/options")
async def passkey_register_options(actor: str = Depends(get_human_actor)):
    """Start registering a passkey for the logged-in human."""
    try:
        return PasskeyService().registration_options(username=actor)
    except PasskeyError as exc:
        raise _passkey_http(exc)


@passkey_router.post("/passkey/register/verify", status_code=status.HTTP_201_CREATED)
async def passkey_register_verify(
    body: PasskeyRegisterVerify, actor: str = Depends(get_human_actor)
):
    """Finish registering: stores the passkey's public key."""
    try:
        passkey = PasskeyService().register(
            challenge_id=body.challenge_id,
            credential=body.credential,
            name=body.name,
            username=actor,
        )
    except PasskeyError as exc:
        raise _passkey_http(exc)
    return passkey_json(passkey)


@passkey_router.get("/passkeys")
async def list_passkeys(actor: str = Depends(get_human_actor)):
    """The passkeys that can log in (not the revoked ones)."""
    return {"enabled": enabled(), "passkeys": PasskeyService.list_active()}


@passkey_router.post("/passkeys/{passkey_id}/revoke")
async def revoke_passkey(passkey_id: str, actor: str = Depends(get_human_actor)):
    """Remove a passkey. The row stays; a revocation row ends it."""
    try:
        passkey = PasskeyService().revoke(passkey_id, revoked_by=actor)
    except PasskeyError as exc:
        raise _passkey_http(exc)
    return passkey_json(passkey)

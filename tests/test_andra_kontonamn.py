"""`andra_kontonamn`: the agent corrects an account's name, and only the name."""

import json

import pytest
from fastapi.testclient import TestClient

from db.database import db
from domain.validation import ValidationError
from repositories.account_repo import AccountRepository
from services.agent_tools import execute_tool
from services.llm import LLMCapabilities


def _execute(arguments: dict, thread=object()):
    return execute_tool(
        "andra_kontonamn",
        arguments,
        actor="agent",
        capabilities=LLMCapabilities(
            cache_breakpoint=True,
            pdf_document_blocks=True,
            refusal_stop_reason=True,
            streaming=True,
        ),
        tool_context={"thread": thread} if thread else {},
    )


def _audit_rows(code: str):
    return db.execute(
        "SELECT action, actor, payload FROM audit_log "
        "WHERE entity_type = 'account' AND entity_id = ?",
        (code,),
    ).fetchall()


@pytest.fixture
def account(test_db):
    return AccountRepository.create(
        "6982", "Fel namn", "expense", vat_code="MP1", sru_code="7513"
    )


def test_changes_only_the_name_and_logs_both_names(account):
    result = _execute({"code": "6982", "name": " Föreningsavgifter "})

    assert result["name"] == "Föreningsavgifter"
    after = AccountRepository.get("6982")
    assert after.name == "Föreningsavgifter"
    assert (after.account_type, after.vat_code, after.sru_code, after.active) == (
        account.account_type,
        "MP1",
        "7513",
        True,
    )
    [row] = _audit_rows("6982")
    assert (row["action"], row["actor"]) == ("updated", "agent")
    assert json.loads(row["payload"]) == {
        "old_name": "Fel namn",
        "name": "Föreningsavgifter",
    }


def test_the_same_name_is_not_logged(account):
    _execute({"code": "6982", "name": "Fel namn"})
    assert _audit_rows("6982") == []


@pytest.mark.parametrize(
    "arguments, code",
    [
        ({"code": "6989", "name": "X"}, "account_not_found"),
        ({"code": "6982", "name": "  "}, "invalid_account_name"),
    ],
)
def test_refusals(account, arguments, code):
    with pytest.raises(ValidationError) as exc:
        _execute(arguments)
    assert exc.value.code == code
    assert AccountRepository.get("6982").name == "Fel namn"


def test_the_intake_pass_cannot_rename(account):
    with pytest.raises(ValidationError) as exc:
        _execute({"code": "6982", "name": "Nytt"}, thread=None)
    assert exc.value.code == "rename_requires_thread"
    assert AccountRepository.get("6982").name == "Fel namn"


def test_route_renames_and_refuses_other_fields(account, auth_headers):
    from api.main import app

    client = TestClient(app)
    url = "/api/v1/accounts/6982"

    renamed = client.patch(url, json={"name": "Nytt"}, headers=auth_headers)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Nytt"
    other = client.patch(
        url, json={"name": "Nytt", "account_type": "revenue"}, headers=auth_headers
    )
    assert other.status_code == 422
    missing = client.patch(
        "/api/v1/accounts/6989", json={"name": "X"}, headers=auth_headers
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "account_not_found"
    assert client.patch(url, json={"name": "X"}).status_code == 401

"""The model is chosen by a human in the frontend, not by an environment
variable (migration 061, `services/llm_selection.py`)."""

import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient

from config import LLM_FALLBACK_MODEL, settings
from db.database import db
from repositories.llm_selection_repo import LlmModelSettingsRepository
from services.auth import AuthService
from services.llm_selection import adopt_legacy_model, current_model


@pytest.fixture
def client(test_db):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def human_headers():
    return {"Authorization": f"Bearer {AuthService().create_jwt('stefan')}"}


@pytest.fixture
def key_headers():
    return {"Authorization": f"Bearer {settings.api_key}"}


def test_without_a_choice_the_fallback_applies(client, key_headers):
    body = client.get("/api/v1/agent/model", headers=key_headers).json()
    assert body["source"] == "default"
    assert body["model"] == LLM_FALLBACK_MODEL == current_model()
    row = next(o for o in body["options"] if o["model"] == body["model"])
    assert row["provider"] == "opencode-go"


def test_the_options_carry_provider_price_and_never_a_key(
    client, key_headers, monkeypatch
):
    monkeypatch.setattr(settings, "llm_api_key", "sekret-nyckel")
    monkeypatch.setattr(settings, "llm_go_api_key", "")
    response = client.get("/api/v1/agent/model", headers=key_headers)
    assert "sekret-nyckel" not in response.text
    options = {o["model"]: o for o in response.json()["options"]}
    sonnet = options["opencode/claude-sonnet-5"]
    assert sonnet["protocol"] == "messages"
    assert sonnet["input_ore_per_million_tokens"] > 0
    # Go falls back to the Zen key, so both gateways report a key here.
    assert sonnet["key_configured"] is True
    assert options["opencode-go/glm-5.3"]["key_configured"] is True


def test_a_human_chooses_and_the_choice_is_used(client, human_headers):
    response = client.put(
        "/api/v1/agent/model",
        json={"model": "opencode/claude-sonnet-5"},
        headers=human_headers,
    )
    assert response.status_code == 200
    assert response.json()["source"] == "chosen"
    assert response.json()["set_by"] == "stefan"
    assert current_model() == "opencode/claude-sonnet-5"


def test_the_api_key_cannot_choose(client, key_headers):
    response = client.put(
        "/api/v1/agent/model",
        json={"model": "opencode/claude-sonnet-5"},
        headers=key_headers,
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "human_only"
    assert current_model() == LLM_FALLBACK_MODEL


def test_a_model_without_a_price_row_is_refused(client, human_headers):
    response = client.put(
        "/api/v1/agent/model",
        json={"model": "opencode/ingen-prisrad"},
        headers=human_headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "unknown_model"
    assert current_model() == LLM_FALLBACK_MODEL


def test_the_newest_choice_wins_and_history_stays(client, human_headers):
    for model in ("opencode/gpt-5.5", "opencode-go/glm-5.3"):
        client.put("/api/v1/agent/model", json={"model": model}, headers=human_headers)
    assert current_model() == "opencode-go/glm-5.3"
    assert db.execute("SELECT COUNT(*) FROM llm_model_settings").fetchone()[0] == 2


def test_the_same_choice_is_not_written_twice(client, human_headers):
    for _ in range(2):
        client.put(
            "/api/v1/agent/model",
            json={"model": "opencode/gpt-5.5"},
            headers=human_headers,
        )
    assert db.execute("SELECT COUNT(*) FROM llm_model_settings").fetchone()[0] == 1


def test_a_choice_is_audit_logged(client, human_headers):
    client.put(
        "/api/v1/agent/model",
        json={"model": "opencode/gpt-5.5"},
        headers=human_headers,
    )
    row = db.execute(
        "SELECT actor FROM audit_log WHERE entity_type = 'llm_model'"
    ).fetchone()
    assert row["actor"] == "stefan"


def test_the_table_is_append_only(client, human_headers):
    client.put(
        "/api/v1/agent/model",
        json={"model": "opencode/gpt-5.5"},
        headers=human_headers,
    )
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE llm_model_settings SET model = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM llm_model_settings")


def test_the_environment_does_not_choose_the_model(client, monkeypatch):
    """`LLM_DEFAULT_MODEL` was removed: pydantic-settings fills any field
    from the environment, so the fallback is not a `Settings` field. Only the
    one carry-over at startup reads the variable (`adopt_legacy_model`)."""
    from config import Settings

    monkeypatch.setenv("LLM_DEFAULT_MODEL", "opencode/claude-opus-5")
    assert "llm_default_model" not in Settings.model_fields
    assert current_model() == LLM_FALLBACK_MODEL


def test_the_old_variable_is_carried_over_once(client, monkeypatch, caplog):
    """An upgrade keeps the model `LLM_DEFAULT_MODEL` chose: with no choice
    stored it becomes the choice, audit-logged, and is not read again."""
    monkeypatch.setenv("LLM_DEFAULT_MODEL", "opencode/claude-sonnet-5")

    with caplog.at_level(logging.WARNING, logger="services.llm_selection"):
        assert adopt_legacy_model() == "opencode/claude-sonnet-5"
    assert "carried over" in caplog.text
    assert current_model() == "opencode/claude-sonnet-5"
    assert LlmModelSettingsRepository.current()["set_by"] == "LLM_DEFAULT_MODEL"
    actors = [
        row["actor"]
        for row in db.execute(
            "SELECT actor FROM audit_log WHERE entity_type = 'llm_model'"
        )
    ]
    assert actors == ["system"]

    assert adopt_legacy_model() is None
    assert db.execute("SELECT COUNT(*) FROM llm_model_settings").fetchone()[0] == 1


def test_a_human_choice_is_not_replaced_by_the_old_variable(
    client, human_headers, monkeypatch, caplog
):
    client.put(
        "/api/v1/agent/model",
        json={"model": "opencode-go/glm-5.3"},
        headers=human_headers,
    )
    monkeypatch.setenv("LLM_DEFAULT_MODEL", "opencode/claude-sonnet-5")

    with caplog.at_level(logging.WARNING, logger="services.llm_selection"):
        assert adopt_legacy_model() is None
    assert "no longer read" in caplog.text
    assert current_model() == "opencode-go/glm-5.3"


def test_an_old_variable_without_a_price_row_is_not_carried_over(
    client, monkeypatch, caplog
):
    monkeypatch.setenv("LLM_DEFAULT_MODEL", "opencode/ingen-prisrad")

    with caplog.at_level(logging.WARNING, logger="services.llm_selection"):
        assert adopt_legacy_model() is None
    assert "opencode/ingen-prisrad" in caplog.text
    assert LlmModelSettingsRepository.current() is None
    assert current_model() == LLM_FALLBACK_MODEL


def test_without_the_old_variable_nothing_is_written(client, monkeypatch):
    monkeypatch.delenv("LLM_DEFAULT_MODEL", raising=False)

    assert adopt_legacy_model() is None
    assert LlmModelSettingsRepository.current() is None


def test_the_server_carries_it_over_at_startup(test_db, monkeypatch):
    """The carry-over runs in the app's lifespan, before the agent runtime
    starts, so the first pass after an upgrade runs on the old model."""
    from api.main import app
    from services import agent_runtime, dropzone, payroll_auto

    for module, name in (
        (dropzone, "start_background_scanner"),
        (dropzone, "stop_background_scanner"),
        (agent_runtime, "start_agent_runtime"),
        (agent_runtime, "stop_agent_runtime"),
        (payroll_auto, "start_payroll_scheduler"),
        (payroll_auto, "stop_payroll_scheduler"),
    ):
        monkeypatch.setattr(module, name, lambda: None)
    monkeypatch.setenv("LLM_DEFAULT_MODEL", "opencode/claude-sonnet-5")

    with TestClient(app):
        assert current_model() == "opencode/claude-sonnet-5"


def test_threads_keep_the_model_column_for_a_rollback(client, fiscal_year):
    """The previous release inserts and reads `threads.model`, and a code
    rollback runs it on this schema (deploy/hubbabubba/README.md). The column
    stays, and a thread made now carries a model that release can price.
    The release that drops the column drops this test with it."""
    from repositories.thread_repo import ThreadRepository

    thread = ThreadRepository.get_or_create("verifikationer", fiscal_year.id)

    columns = {row["name"] for row in db.execute("PRAGMA table_info(threads)")}
    assert "model" in columns
    row = db.execute("SELECT model FROM threads WHERE id = ?", (thread.id,)).fetchone()
    assert row["model"] == LLM_FALLBACK_MODEL


def test_the_newest_row_wins_even_with_an_earlier_timestamp(client):
    """After the clocks go back a later save carries an earlier time."""
    from datetime import datetime

    from db.database import db

    LlmModelSettingsRepository.record("opencode/claude-sonnet-5", "t")
    db.execute(
        "INSERT INTO llm_model_settings (id, model, set_by, created_at) "
        "VALUES ('later', 'opencode/grok-4', 't', ?)",
        (datetime(2000, 1, 1),),
    )
    db.commit()
    assert current_model() == "opencode/grok-4"


def test_a_retired_model_falls_back_and_says_so(client, human_headers):
    """A stored model with no price row any more is not run: the fallback
    is, and the status names the retired one so a human can choose again."""
    LlmModelSettingsRepository.record("opencode/pensionerad", "stefan")

    assert current_model() == LLM_FALLBACK_MODEL
    body = client.get("/api/v1/agent/model", headers=human_headers).json()
    assert body["model"] == LLM_FALLBACK_MODEL
    assert body["source"] == "retired"
    assert body["retired_model"] == "opencode/pensionerad"

    # Choosing the fallback itself is a real choice and is written.
    body = client.put(
        "/api/v1/agent/model",
        json={"model": LLM_FALLBACK_MODEL},
        headers=human_headers,
    ).json()
    assert body["source"] == "chosen"
    assert body["retired_model"] is None

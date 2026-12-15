"""The model list is refreshed from the gateways' catalogue by a human
(migration 062, `services/llm_catalog.py`)."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from config import LLM_FALLBACK_MODEL, settings
from db.database import db
from services import llm_catalog
from services.llm import (
    UnknownModelError,
    current_catalog,
    get_model_info,
    list_models,
    set_catalog,
)
from services.llm_selection import current_model


def _catalog(**extra_go):
    """A small models.dev `api.json`."""
    go_models = {
        "deepseek-v4.1-flash": {
            "tool_call": True,
            "cost": {"input": 0.15, "output": 0.6, "cache_read": 0.003},
        },
        "qwen9-flash": {
            "tool_call": True,
            "cost": {"input": 0.2, "output": 0.8, "cache_read": 0.02},
            "provider": {"npm": "@ai-sdk/anthropic"},
        },
        **extra_go,
    }
    return {
        "anthropic": {"models": {"claude-x": {"tool_call": True}}},
        "opencode": {
            "npm": "@ai-sdk/openai-compatible",
            "models": {
                "claude-sonnet-5": {
                    "tool_call": True,
                    "cost": {"input": 2, "output": 10, "cache_read": 0.2},
                    "provider": {"npm": "@ai-sdk/anthropic"},
                },
                # /responses only: no adapter in Bok.
                "gpt-6-luna": {
                    "tool_call": True,
                    "cost": {"input": 0.1, "output": 0.5},
                    "provider": {"npm": "@ai-sdk/openai"},
                },
                "glm-old": {
                    "tool_call": True,
                    "status": "deprecated",
                    "cost": {"input": 1, "output": 3},
                },
                "free-model-free": {
                    "tool_call": True,
                    "cost": {"input": 0, "output": 0},
                },
                "no-tools": {"tool_call": False, "cost": {"input": 1, "output": 1}},
                "no-cache-price": {
                    "tool_call": True,
                    "cost": {"input": 1, "output": 4},
                },
            },
        },
        "opencode-go": {
            "npm": "@ai-sdk/openai-compatible",
            "models": go_models,
        },
    }


@pytest.fixture
def client(test_db):
    from api.main import app

    return TestClient(app)


@pytest.fixture
def human_headers():
    from services.auth import AuthService

    return {"Authorization": f"Bearer {AuthService().create_jwt('stefan')}"}


@pytest.fixture
def key_headers():
    return {"Authorization": f"Bearer {settings.api_key}"}


def test_the_parser_keeps_only_what_bok_can_run_and_budget():
    rows = {r["model"]: r for r in llm_catalog.parse_catalog(_catalog())}
    assert list(rows) == [
        "opencode/claude-sonnet-5",
        "opencode/no-cache-price",
        "opencode-go/deepseek-v4.1-flash",
        "opencode-go/qwen9-flash",
    ]
    sonnet = rows["opencode/claude-sonnet-5"]
    assert sonnet["protocol"] == "messages"
    # USD per million at ~10 SEK/USD, in öre, as the built-in table.
    assert sonnet["input_ore_per_million_tokens"] == 2_000
    assert sonnet["output_ore_per_million_tokens"] == 10_000
    assert sonnet["cache_read_ore_per_million_tokens"] == 200
    assert rows["opencode-go/deepseek-v4.1-flash"]["protocol"] == "chat"
    assert (
        rows["opencode-go/deepseek-v4.1-flash"]["cache_read_ore_per_million_tokens"]
        == 3
    )
    assert rows["opencode-go/qwen9-flash"]["protocol"] == "messages"
    # No cache price published: a cached token costs what any input does.
    assert rows["opencode/no-cache-price"]["cache_read_ore_per_million_tokens"] == (
        1_000
    )


def test_a_refresh_replaces_the_list_and_says_what_changed(test_db):
    assert "opencode-go/glm-5.3" in current_catalog()
    changes = llm_catalog.refresh("stefan", data=_catalog())
    assert changes["models"] == 4
    assert "opencode-go/qwen9-flash" in changes["added"]
    assert "opencode-go/glm-5.3" in changes["removed"]
    assert "opencode/claude-sonnet-5" not in changes["added"]
    assert changes["fallback_missing"] is False

    assert get_model_info("opencode-go/qwen9-flash").protocol == "messages"
    with pytest.raises(UnknownModelError):
        get_model_info("opencode-go/glm-5.3")
    assert [m.model for m in list_models()][0] == "opencode/claude-sonnet-5"
    assert llm_catalog.status()["refreshed_by"] == "stefan"


def test_the_stored_list_is_put_in_force_at_startup(test_db):
    llm_catalog.refresh("stefan", data=_catalog())
    set_catalog(None)  # as after a restart
    assert "opencode-go/qwen9-flash" not in current_catalog()
    refresh = llm_catalog.load_stored_catalog()
    assert refresh is not None
    assert "opencode-go/qwen9-flash" in current_catalog()


def test_without_a_refresh_the_built_in_table_applies(test_db):
    assert llm_catalog.load_stored_catalog() is None
    assert llm_catalog.status()["source"] == "builtin"
    assert "opencode-go/glm-5.3" in current_catalog()


def test_an_empty_catalogue_is_refused_and_stores_nothing(test_db):
    with pytest.raises(llm_catalog.CatalogUnavailableError):
        llm_catalog.refresh("stefan", data={"opencode": {"models": {}}})
    assert llm_catalog.status()["source"] == "builtin"
    assert "opencode-go/glm-5.3" in current_catalog()


def test_a_chosen_model_the_provider_retired_shows_as_retired(client, human_headers):
    client.put(
        "/api/v1/agent/model",
        json={"model": "opencode-go/glm-5.3"},
        headers=human_headers,
    )
    llm_catalog.refresh("stefan", data=_catalog())
    body = client.get("/api/v1/agent/model", headers=human_headers).json()
    assert body["source"] == "retired"
    assert body["retired_model"] == "opencode-go/glm-5.3"
    assert body["model"] == LLM_FALLBACK_MODEL == current_model()
    assert body["catalog"]["refreshed_by"] == "stefan"


def test_a_human_refreshes_through_the_api(client, human_headers, monkeypatch):
    monkeypatch.setattr(llm_catalog, "fetch_catalog", lambda: _catalog())
    response = client.post("/api/v1/agent/models/refresh", headers=human_headers)
    assert response.status_code == 200
    body = response.json()
    assert "opencode-go/qwen9-flash" in body["changes"]["added"]
    assert any(o["model"] == "opencode-go/qwen9-flash" for o in body["options"])
    assert body["catalog"]["source"] == settings.llm_catalog_url


def test_the_api_key_cannot_refresh(client, key_headers, monkeypatch):
    monkeypatch.setattr(llm_catalog, "fetch_catalog", lambda: _catalog())
    response = client.post("/api/v1/agent/models/refresh", headers=key_headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "human_only"
    assert llm_catalog.status()["source"] == "builtin"


def test_an_unreachable_catalogue_is_a_502(client, human_headers, monkeypatch):
    def fail():
        raise llm_catalog.CatalogUnavailableError("nere")

    monkeypatch.setattr(llm_catalog, "fetch_catalog", fail)
    response = client.post("/api/v1/agent/models/refresh", headers=human_headers)
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "catalog_unavailable"


def test_a_refresh_is_audit_logged(test_db):
    llm_catalog.refresh("stefan", data=_catalog())
    row = db.execute(
        "SELECT actor FROM audit_log WHERE entity_type = 'llm_catalog'"
    ).fetchone()
    assert row["actor"] == "stefan"


@pytest.mark.parametrize("table", ["llm_catalog_refreshes", "llm_catalog_models"])
def test_the_catalogue_is_append_only(test_db, table):
    llm_catalog.refresh("stefan", data=_catalog())
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"DELETE FROM {table}")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {table} SET rowid = rowid")


def test_the_catalogue_survives_the_trip_to_the_eval_workers():
    catalog = llm_catalog.catalog_from_json(llm_catalog.parse_catalog(_catalog()))
    assert (
        llm_catalog.catalog_from_json(llm_catalog.catalog_to_json(catalog)) == catalog
    )

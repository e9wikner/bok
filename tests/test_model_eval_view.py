"""The model evaluation is shown and started from Inställningar -> Modell
(`services/model_eval.py`, `GET/POST /api/v1/agent/model-eval`)."""

import argparse
import json
import subprocess

import pytest
from fastapi.testclient import TestClient

from config import settings
from db.database import db
from services import model_eval

EXPECTED = {
    "date": "2026-09-01",
    "rows": [
        {"account": "6500", "debit": 10000, "credit": 0},
        {"account": "2640", "debit": 2500, "credit": 0},
        {"account": "1930", "debit": 0, "credit": 12500},
    ],
}


def _booked(date="2026-09-01", account="6500"):
    rows = [dict(r) for r in EXPECTED["rows"]]
    rows[0]["account"] = account
    return {"status": "posted", "date": date, "rows": rows}


def _result(snap, model, case, verdict="correct", booked=None, **extra):
    path = model_eval.result_path(snap, model, case)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "model": model,
        "case": case,
        "verdict": verdict,
        "booked": booked,
        "seconds": 10,
        "input_tokens": 20_000,
        "output_tokens": 1_000,
        "reasoning_tokens": 0,
        "cost_ore_bok": 4,
        "cost_ore_gateway_estimate": 3,
        **extra,
    }
    path.write_text(json.dumps(body))


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "model_eval_dir", str(tmp_path))
    monkeypatch.setattr(model_eval, "_run", None)
    snap = tmp_path / "2026-10-06"
    snap.mkdir()
    (snap / "meta.json").write_text(
        json.dumps(
            {
                "name": "2026-10-06",
                "frozen_at": "2026-10-06T10:00:00",
                "repo_commit": "abc123",
                "instructions_version": 5,
            }
        )
    )
    (snap / "cases.json").write_text(
        json.dumps(
            [
                {
                    "id": "A-1",
                    "filename": "Telia.pdf",
                    "expected": EXPECTED,
                    "verified": True,
                },
                {"id": "A-2", "filename": "Lysa.pdf", "expected": EXPECTED},
            ]
        )
    )
    a, b = "opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.3"
    _result(snap, a, "A-1", booked=_booked())
    _result(snap, a, "A-2", booked=_booked(date="2026-09-02"))
    _result(snap, b, "A-1", booked=_booked(account="6900"))
    _result(snap, b, "A-2", verdict="error", error="429")
    # An older snapshot, listed after the newest.
    old = tmp_path / "2026-10-01"
    old.mkdir()
    (old / "meta.json").write_text(json.dumps({"name": "2026-10-01"}))
    (old / "cases.json").write_text("[]")
    # A folder that is not a snapshot.
    (tmp_path / "scratch").mkdir()
    return tmp_path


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


class FakePopen:
    started: list = []

    def __init__(self, cmd, **kwargs):
        FakePopen.started.append(cmd)
        self.returncode = None

    def poll(self):
        return self.returncode


@pytest.fixture
def fake_popen(monkeypatch):
    FakePopen.started = []
    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(settings, "llm_api_key", "nyckel")
    return FakePopen


def test_scoring_counts_net_amount_per_account_and_the_date():
    assert model_eval.score(EXPECTED, _booked()) == "correct"
    assert model_eval.score(EXPECTED, _booked(date="2026-09-02")) == (
        "right_rows_wrong_date"
    )
    assert model_eval.score(EXPECTED, _booked(account="6900")) == "wrong"
    assert model_eval.score(EXPECTED, None) == "no_booking"


def test_the_summary_ranks_the_models_and_rescores_against_the_answer_key(root):
    summary = model_eval.summarize(root / "2026-10-06")
    best, worst = summary["models"]
    assert best["model"] == "opencode-go/deepseek-v4.1-flash"
    assert best["counts"]["correct"] == 1
    assert best["counts"]["right_rows_wrong_date"] == 1
    assert worst["counts"] == {
        "correct": 0,
        "right_rows_wrong_date": 0,
        "right_accounts_wrong_amounts": 0,
        "wrong": 1,
        "no_booking": 0,
        "error": 1,
    }
    assert worst["verdicts"] == {"A-1": "wrong", "A-2": "error"}
    assert summary["cases"][1] == {
        "id": "A-2",
        "filename": "Lysa.pdf",
        "verified": False,
    }
    assert summary["input_tokens_per_case"] == 20_000


def test_the_view_reads_the_newest_snapshot(client, key_headers, root):
    body = client.get("/api/v1/agent/model-eval", headers=key_headers).json()
    assert body["snapshots"] == ["2026-10-06", "2026-10-01"]
    assert body["snapshot"]["name"] == "2026-10-06"
    assert body["run"] is None


def test_an_unknown_snapshot_is_a_404(client, key_headers, root):
    response = client.get(
        "/api/v1/agent/model-eval?snapshot=../data", headers=key_headers
    )
    assert response.status_code == 404


def test_without_snapshots_the_view_says_so(client, key_headers, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "model_eval_dir", str(tmp_path / "saknas"))
    body = client.get("/api/v1/agent/model-eval", headers=key_headers).json()
    assert body == {"snapshots": [], "snapshot": None, "run": None}


def test_a_human_starts_a_run_of_what_is_left(client, human_headers, root, fake_popen):
    response = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode-go/glm-5.3", "opencode/claude-sonnet-5"]},
        headers=human_headers,
    )
    assert response.status_code == 202, response.text
    run = response.json()
    # glm's error is retried, sonnet runs both cases; glm's A-1 is done.
    assert run["total"] == 3
    assert run["running"] is True
    assert run["started_by"] == "stefan"
    (cmd,) = fake_popen.started
    assert cmd[cmd.index("--models") + 1] == (
        "opencode-go/glm-5.3,opencode/claude-sonnet-5"
    )
    assert "--retry-errors" in cmd and "--force" not in cmd
    catalog = json.loads(open(cmd[cmd.index("--catalog-json") + 1]).read())
    assert any(r["model"] == "opencode/claude-sonnet-5" for r in catalog)
    audit = db.execute(
        "SELECT actor FROM audit_log WHERE entity_type = 'model_eval_run'"
    ).fetchone()
    assert audit["actor"] == "stefan"

    # One at a time.
    again = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode/claude-sonnet-5"]},
        headers=human_headers,
    )
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "eval_running"

    # The view follows the run until the process has ended.
    _result(root / "2026-10-06", "opencode/claude-sonnet-5", "A-1")
    seen = client.get("/api/v1/agent/model-eval", headers=human_headers).json()
    assert seen["run"]["done"] == 1
    model_eval._run["proc"].returncode = 0
    seen = client.get("/api/v1/agent/model-eval", headers=human_headers).json()
    assert seen["run"]["running"] is False
    assert seen["run"]["failed"] is False


def test_a_finished_model_needs_force(client, human_headers, root, fake_popen):
    response = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode-go/deepseek-v4.1-flash"]},
        headers=human_headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "nothing_to_run"
    forced = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode-go/deepseek-v4.1-flash"], "force": True},
        headers=human_headers,
    )
    assert forced.status_code == 202
    assert forced.json()["total"] == 2
    assert "--force" in fake_popen.started[0]


def test_the_api_key_cannot_start_a_run(client, key_headers, root, fake_popen):
    response = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode/claude-sonnet-5"]},
        headers=key_headers,
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "human_only"
    assert fake_popen.started == []


@pytest.mark.parametrize(
    "models, code",
    [
        (["opencode/finns-inte"], "unknown_model"),
        ([" "], "no_models"),
    ],
)
def test_a_run_that_cannot_start_is_refused(
    client, human_headers, root, fake_popen, models, code
):
    response = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": models},
        headers=human_headers,
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == code
    assert fake_popen.started == []


def test_a_model_without_a_key_is_refused(
    client, human_headers, root, fake_popen, monkeypatch
):
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_go_api_key", "")
    response = client.post(
        "/api/v1/agent/model-eval/runs",
        json={"models": ["opencode/claude-sonnet-5"]},
        headers=human_headers,
    )
    assert response.json()["detail"]["code"] == "no_key"


def test_the_script_report_counts_as_the_view(root, capsys):
    from scripts.model_eval import cmd_report

    cmd_report(argparse.Namespace(root=root, snapshot="2026-10-06"))
    report = (root / "2026-10-06" / "report.md").read_text()
    assert "| opencode-go/deepseek-v4.1-flash | 2 | 1 | 1 | 0 | 0 | 0 | 0 |" in report
    assert "| A-2 * | Lysa.pdf | ≈d | E |" in report

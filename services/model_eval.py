"""The model evaluation, as the Modell view shows and starts it.

`scripts/model_eval.py` freezes snapshots of the books and runs models on
them (`docs/modellutvardering.md`). This module is the part of it the API
needs: scoring a booking against the answer key, summarising a snapshot's
results per model, and starting `model_eval.py run` in the background for
the models a human picked. The script imports the scoring from here, so the
view and `report.md` count the same way.

Snapshots live in `config.model_eval_dir`, outside the repo: they hold the
company's books. Freezing one, and reviewing its answer key, stays a
command-line job; the view only runs models on a snapshot that exists.

A run is a child process of the API. One runs at a time. It works on
scratch copies of the snapshot and never touches the live books, but it
costs money, so only a logged-in human may start one (`human_only`), and
the start is audit-logged. A run that is cut short (a restart) is resumed by
starting it again: finished model/case pairs are skipped.
"""

import json
import subprocess
import sys
import threading
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# No module-level import of config (or anything that imports it): the
# script's workers import the scoring from here before they point
# DATABASE_URL at their scratch copy, and `settings` is read once, at import.
# Imported at module level, it would hold the live database's path, and a
# worker would run the model against the live books.

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "model_eval.py"

#: The verdicts, best first; `error` is a run that never got a verdict.
VERDICTS = (
    "correct",
    "right_rows_wrong_date",
    "right_accounts_wrong_amounts",
    "wrong",
    "no_booking",
    "error",
)

#: At most this many models in one run: each is a full pass over every case.
MAX_MODELS_PER_RUN = 12
DEFAULT_JOBS = 4


class ModelEvalError(Exception):
    """A run that cannot start. `code` is the API's error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Scoring -- shared with scripts/model_eval.py
# ---------------------------------------------------------------------------


def net_by_account(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    net: Dict[str, int] = defaultdict(int)
    for row in rows:
        net[str(row["account"])] += int(row["debit"]) - int(row["credit"])
    return {account: amount for account, amount in net.items() if amount}


def score(expected: Dict[str, Any], booked: Optional[Dict[str, Any]]) -> str:
    """One booking against the answer key: a verdict from `VERDICTS`."""
    if booked is None:
        return "no_booking"
    want, got = net_by_account(expected["rows"]), net_by_account(booked["rows"])
    # A receipt in foreign currency fixes no SEK amount: the conversion
    # differs between the card statement and any rate a model uses. Such a
    # case sets "amount_tolerance" (a fraction, e.g. 0.05) and each account's
    # amount may differ by that much; the accounts must still match.
    tolerance = float(expected.get("amount_tolerance") or 0)
    same_amounts = set(want) == set(got) and all(
        abs(got[account] - amount) <= abs(amount) * tolerance
        for account, amount in want.items()
    )
    if same_amounts:
        if expected.get("date") and expected["date"] != booked["date"]:
            return "right_rows_wrong_date"
        return "correct"
    if set(want) == set(got):
        return "right_accounts_wrong_amounts"
    return "wrong"


def result_path(snap: Path, model: str, case_id: str) -> Path:
    return snap / "results" / model.replace("/", "__") / f"{case_id}.json"


def _mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def summarize(snap: Path) -> Dict[str, Any]:
    """A snapshot's results per model, rescored against `cases.json` as it
    is now, so a corrected answer key takes effect without a new run.

    Models are ranked by correct bookings, then by fewest wrong ones.
    """
    meta = json.loads((snap / "meta.json").read_text())
    cases = json.loads((snap / "cases.json").read_text())
    expected = {case["id"]: case["expected"] for case in cases}
    results: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)
    for path in sorted((snap / "results").glob("*/*.json")):
        try:
            result = json.loads(path.read_text())
        except (OSError, ValueError):
            continue  # a result being written right now
        if result.get("case") not in expected:
            continue  # a case since removed from cases.json
        if result.get("verdict") != "error":
            result["verdict"] = score(expected[result["case"]], result.get("booked"))
        results[result["model"]][result["case"]] = result

    models: List[Dict[str, Any]] = []
    for model, by_case in results.items():
        done = [r for r in by_case.values() if r["verdict"] != "error"]
        counts = {v: sum(r["verdict"] == v for r in by_case.values()) for v in VERDICTS}
        models.append(
            {
                "model": model,
                "runs": len(by_case),
                "counts": counts,
                "seconds_per_case": _mean([r.get("seconds", 0) for r in done]),
                "input_tokens_per_case": _mean(
                    [r.get("input_tokens", 0) for r in done]
                ),
                "output_tokens_per_case": _mean(
                    [r.get("output_tokens", 0) for r in done]
                ),
                "reasoning_tokens_per_case": _mean(
                    [r.get("reasoning_tokens", 0) for r in done]
                ),
                "cost_ore_per_case": _mean([r.get("cost_ore_bok", 0) for r in done]),
                "gateway_cost_ore_per_case": _mean(
                    [r.get("cost_ore_gateway_estimate", 0) for r in done]
                ),
                "verdicts": {case: r["verdict"] for case, r in by_case.items()},
            }
        )
    models.sort(key=lambda m: (-m["counts"]["correct"], m["counts"]["wrong"]))

    finished = [
        r
        for by_case in results.values()
        for r in by_case.values()
        if r["verdict"] != "error"
    ]
    return {
        "name": meta["name"],
        "frozen_at": meta.get("frozen_at"),
        "repo_commit": meta.get("repo_commit"),
        "instructions_version": meta.get("instructions_version"),
        "cases": [
            {
                "id": case["id"],
                "filename": case.get("filename", ""),
                "verified": bool(case.get("verified")),
            }
            for case in cases
        ],
        "models": models,
        # What a case has taken on average across every model: the basis of
        # the view's cost estimate for a model with no results yet.
        "input_tokens_per_case": _mean([r.get("input_tokens", 0) for r in finished]),
        "output_tokens_per_case": _mean([r.get("output_tokens", 0) for r in finished]),
    }


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------


def _root() -> Path:
    from config import settings

    return Path(settings.model_eval_dir)


def list_snapshots() -> List[str]:
    """Snapshot names, newest first (they are named by date)."""
    root = _root()
    if not root.is_dir():
        return []
    return sorted(
        (
            p.name
            for p in root.iterdir()
            if (p / "meta.json").is_file() and (p / "cases.json").is_file()
        ),
        reverse=True,
    )


def _snapshot_dir(name: str) -> Path:
    if name not in list_snapshots():
        raise ModelEvalError("unknown_snapshot", f"Ingen ögonblicksbild {name!r}.")
    return _root() / name


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

_lock = threading.Lock()
#: The running run, or the last one since the API started.
_run: Optional[Dict[str, Any]] = None


def _poll(run: Dict[str, Any]) -> None:
    """Reap the child once it has exited and note how it ended."""
    if run["finished_at"] is not None:
        return
    code = run["proc"].poll()
    if code is None:
        return
    run["finished_at"] = datetime.now().isoformat(timespec="seconds")
    run["returncode"] = code
    if code != 0:
        try:
            run["log_tail"] = Path(run["log"]).read_text(errors="replace")[-2000:]
        except OSError:
            run["log_tail"] = ""


def run_status() -> Optional[Dict[str, Any]]:
    """The running run, or the last one, as the view shows it."""
    with _lock:
        run = _run
        if run is None:
            return None
        _poll(run)
    snap = _root() / run["snapshot"]
    started = run["started_ts"]
    done = 0
    for model, case_id in run["pending"]:
        path = result_path(snap, model, case_id)
        try:
            if path.stat().st_mtime >= started:
                done += 1
        except OSError:
            pass
    return {
        "id": run["id"],
        "snapshot": run["snapshot"],
        "models": run["models"],
        "started_by": run["started_by"],
        "started_at": run["started_at"],
        "finished_at": run["finished_at"],
        "running": run["finished_at"] is None,
        "failed": run["finished_at"] is not None and run["returncode"] != 0,
        "log_tail": run.get("log_tail"),
        "done": done,
        "total": len(run["pending"]),
    }


def _pending_pairs(snap: Path, models: List[str], force: bool) -> List[tuple]:
    """The pairs `model_eval.py run --retry-errors` will run: what has no
    result yet or ended in an error -- or every pair with `force`."""
    cases = json.loads((snap / "cases.json").read_text())
    pairs = []
    for model in models:
        for case in cases:
            path = result_path(snap, model, case["id"])
            if not force and path.exists():
                try:
                    if json.loads(path.read_text()).get("verdict") != "error":
                        continue
                except (OSError, ValueError):
                    pass
            pairs.append((model, case["id"]))
    return pairs


def start_run(
    models: List[str], snapshot: Optional[str], force: bool, actor: str
) -> Dict[str, Any]:
    """Start `model_eval.py run` for `models` on `snapshot` (the newest if
    None). Raises `ModelEvalError` if it cannot start."""
    global _run
    from config import settings
    from services.llm import UnknownModelError, current_catalog, get_model_info
    from services.llm_catalog import catalog_to_json

    models = list(dict.fromkeys(m.strip() for m in models if m.strip()))
    if not models:
        raise ModelEvalError("no_models", "Välj minst en modell.")
    if len(models) > MAX_MODELS_PER_RUN:
        raise ModelEvalError(
            "too_many_models", f"Högst {MAX_MODELS_PER_RUN} modeller per körning."
        )
    for model in models:
        try:
            info = get_model_info(model)
        except UnknownModelError as exc:
            raise ModelEvalError(
                "unknown_model", f"{model} finns inte i modellistan."
            ) from exc
        if not settings.gateway_for(info.provider)[1]:
            raise ModelEvalError(
                "no_key", f"Leverantörens nyckel för {model} är inte satt i servern."
            )

    snapshots = list_snapshots()
    if not snapshots:
        raise ModelEvalError(
            "no_snapshot", "Det finns ingen ögonblicksbild att köra jämförelsen på."
        )
    snap = _snapshot_dir(snapshot or snapshots[0])

    with _lock:
        if _run is not None:
            _poll(_run)
            if _run["finished_at"] is None:
                raise ModelEvalError(
                    "eval_running",
                    "En jämförelse pågår redan. Vänta tills den är klar.",
                )
        pending = _pending_pairs(snap, models, force)
        if not pending:
            raise ModelEvalError(
                "nothing_to_run",
                "Modellerna har redan körts på alla fall. Välj Kör om för att köra igen.",
            )

        run_id = datetime.now().strftime("%Y%m%dT%H%M%S-") + uuid.uuid4().hex[:6]
        runs_dir = snap / "runs"
        runs_dir.mkdir(exist_ok=True)
        # The workers run on a copy of old books, without the stored list:
        # they get the catalogue in force here, so a refreshed model runs.
        catalog_file = runs_dir / f"{run_id}.catalog.json"
        catalog_file.write_text(json.dumps(catalog_to_json(current_catalog())))
        log = runs_dir / f"{run_id}.log"
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(_root()),
            "run",
            "--snapshot",
            snap.name,
            "--models",
            ",".join(models),
            "--jobs",
            str(DEFAULT_JOBS),
            "--retry-errors",
            "--catalog-json",
            str(catalog_file),
        ]
        if force:
            cmd.append("--force")
        started = datetime.now()
        with open(log, "wb") as out:
            proc = subprocess.Popen(
                cmd,
                cwd=REPO,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
            )
        _run = {
            "id": run_id,
            "proc": proc,
            "snapshot": snap.name,
            "models": models,
            "started_by": actor,
            "started_at": started.isoformat(timespec="seconds"),
            # A pair counts as done once its result file is newer than this;
            # the script removes a pair's old result before it reruns it.
            "started_ts": started.timestamp(),
            "finished_at": None,
            "returncode": None,
            "log": str(log),
            "pending": pending,
        }
    from domain.types import AuditAction
    from repositories.audit_repo import AuditRepository

    AuditRepository.log(
        "model_eval_run",
        run_id,
        AuditAction.CREATED.value,
        actor,
        {"snapshot": snap.name, "models": models, "runs": len(pending), "force": force},
    )
    return run_status() or {}


def overview(snapshot: Optional[str]) -> Dict[str, Any]:
    """What the view shows: the snapshots, one snapshot's results (the
    newest by default) and the run, if any."""
    snapshots = list_snapshots()
    chosen = snapshot or (snapshots[0] if snapshots else None)
    return {
        "snapshots": snapshots,
        "snapshot": summarize(_snapshot_dir(chosen)) if chosen else None,
        "run": run_status(),
    }


__all__ = [
    "ModelEvalError",
    "VERDICTS",
    "list_snapshots",
    "net_by_account",
    "overview",
    "result_path",
    "run_status",
    "score",
    "start_run",
    "summarize",
]

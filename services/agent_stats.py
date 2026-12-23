"""The agent's cost and accuracy per month (#79).

`GET /api/v1/agent/stats` and the view `installningar.agent` read this. The
figures are counted here, on the server, so the web only shows them.

Every month that has a run or a posting gets a row, newest first:

- **Cost.** The sum of `agent_runs.cost_ore`, split into the intake pass and
  thread turns. The pass's cost is split again into what its underlag cost
  and what its statement transactions cost: a pass also works on statement
  transactions, which have no underlag. Each session's outcome row carries
  its own cost, so the split is exact. A run from before that (no cost on its
  outcome rows) that worked on both is split by the number of sessions, and
  the month says the figure is estimated (`cost_per_source_estimated`). The
  cost per underlag is the underlag's share, divided by the underlag. Thread
  turns are left out of it, because a thread turn is not about one underlag.
- **Outcome per underlag.** Each underlag the pass worked on that month falls
  in exactly one group, first match wins:
  1. `card`: it has a decision card, so a human had to press.
  2. `posted_without_human`: the pass posted it.
  3. `linked`: the pass linked it to a voucher that was already booked.
  4. `abstained`: the pass abstained without a card.
  5. `other`: a session that failed or never got to an outcome.
  Each group gets a share of the underlag, with `None` when there were none.
- **Corrections.** Vouchers the agent posted that month, in a pass or a
  thread, and how many of them a posted voucher has corrected since
  (`correction_of`, the B-series reversal). A correction in a later month
  counts against the month the voucher was posted in.
- **Models.** Runs and cost per model and kind of run.
"""

from __future__ import annotations

from typing import Optional

from repositories.agent_run_repo import AgentRunRepository


def _share(part: int, whole: int) -> Optional[float]:
    return round(part / whole, 4) if whole else None


def _split_pass_cost(run: dict) -> tuple[int, int, bool]:
    """One pass run's cost as (underlag, statement transactions, estimated).

    What the outcome rows carry goes where it belongs. What is left -- all
    of it for a run from before the rows carried a cost -- goes to the
    underlag if the run worked on no statement transaction, to the statement
    transactions if it worked on no underlag, and otherwise by the number of
    sessions; only that last case is an estimate.
    """
    source_part = run["source_cost_ore"]
    statement_part = run["other_cost_ore"]
    rest = run["cost_ore"] - source_part - statement_part
    if rest <= 0:
        return source_part, statement_part, False
    sources, others = run["source_sessions"], run["other_sessions"]
    if not others:
        return source_part + rest, statement_part, False
    if not sources:
        return source_part, statement_part + rest, False
    to_sources = rest * sources // (sources + others)
    return source_part + to_sources, statement_part + rest - to_sources, True


def _empty_month(month: str) -> dict:
    return {
        "month": month,
        "cost_ore": 0,
        "pass_cost_ore": 0,
        "thread_cost_ore": 0,
        "passes": 0,
        "thread_turns": 0,
        "source_cost_ore": 0,
        "statement_cost_ore": 0,
        "statement_sessions": 0,
        "sources": 0,
        "cost_per_source_ore": None,
        "cost_per_source_estimated": False,
        "posted_without_human": 0,
        "linked": 0,
        "abstained": 0,
        "card": 0,
        "other": 0,
        "posted_without_human_share": None,
        "linked_share": None,
        "abstained_share": None,
        "card_share": None,
        "agent_vouchers": 0,
        "corrected_vouchers": 0,
        "models": [],
    }


def monthly_stats() -> list[dict]:
    """One row per month, newest first. See the module docstring."""
    months: dict[str, dict] = {}

    def month_row(month: str) -> dict:
        if month not in months:
            months[month] = _empty_month(month)
        return months[month]

    for row in AgentRunRepository.monthly_cost_by_model():
        m = month_row(row["month"])
        m["cost_ore"] += row["cost_ore"]
        if row["kind"] == "thread":
            m["thread_cost_ore"] += row["cost_ore"]
            m["thread_turns"] += row["runs"]
        else:
            m["pass_cost_ore"] += row["cost_ore"]
            m["passes"] += row["runs"]
        m["models"].append(
            {
                "model": row["model"],
                "kind": row["kind"],
                "runs": row["runs"],
                "cost_ore": row["cost_ore"],
                "input_tokens": row["input_tokens"],
                "output_tokens": row["output_tokens"],
                "cache_read_tokens": row["cache_read_tokens"],
            }
        )

    for row in AgentRunRepository.pass_sessions():
        m = month_row(row["month"])
        source_part, statement_part, estimated = _split_pass_cost(row)
        m["source_cost_ore"] += source_part
        m["statement_cost_ore"] += statement_part
        m["statement_sessions"] += row["other_sessions"]
        m["cost_per_source_estimated"] |= estimated

    for row in AgentRunRepository.monthly_pass_sources():
        m = month_row(row["month"])
        m["sources"] += 1
        if row["card"]:
            m["card"] += 1
        elif row["posted"]:
            m["posted_without_human"] += 1
        elif row["linked"]:
            m["linked"] += 1
        elif row["abstained"]:
            m["abstained"] += 1
        else:
            m["other"] += 1

    for row in AgentRunRepository.monthly_agent_vouchers():
        m = month_row(row["month"])
        m["agent_vouchers"] += row["vouchers"]
        m["corrected_vouchers"] += row["corrected"] or 0

    for m in months.values():
        n = m["sources"]
        if n:
            # Whole öre, half up: the figure is for reading, not booking.
            m["cost_per_source_ore"] = (m["source_cost_ore"] * 2 + n) // (2 * n)
        m["posted_without_human_share"] = _share(m["posted_without_human"], n)
        m["linked_share"] = _share(m["linked"], n)
        m["abstained_share"] = _share(m["abstained"], n)
        m["card_share"] = _share(m["card"], n)

    return [months[k] for k in sorted(months, reverse=True)]

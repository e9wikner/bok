"""The agent's cost and accuracy per month (#79).

`GET /api/v1/agent/stats` and the view `installningar.agent` read this. The
figures are counted here, on the server, so the web only shows them.

Every month that has a run or a posting gets a row, newest first:

- **Cost.** The sum of `agent_runs.cost_ore`, split into the intake pass and
  thread turns. The cost per underlag is what the pass cost, divided by the
  underlag it worked on. Thread turns are left out of that, because a thread
  turn is not about one underlag.
- **Outcome per underlag.** Each underlag the pass worked on that month falls
  in exactly one group, first match wins:
  1. `card`: it has a decision card, so a human had to press.
  2. `posted_without_human`: the pass posted it.
  3. `abstained`: the pass abstained without a card.
  4. `other`: a session that failed or never got to an outcome.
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


def _empty_month(month: str) -> dict:
    return {
        "month": month,
        "cost_ore": 0,
        "pass_cost_ore": 0,
        "thread_cost_ore": 0,
        "passes": 0,
        "thread_turns": 0,
        "sources": 0,
        "cost_per_source_ore": None,
        "posted_without_human": 0,
        "abstained": 0,
        "card": 0,
        "other": 0,
        "posted_without_human_share": None,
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

    for row in AgentRunRepository.monthly_pass_sources():
        m = month_row(row["month"])
        m["sources"] += 1
        if row["card"]:
            m["card"] += 1
        elif row["posted"]:
            m["posted_without_human"] += 1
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
            m["cost_per_source_ore"] = (m["pass_cost_ore"] * 2 + n) // (2 * n)
        m["posted_without_human_share"] = _share(m["posted_without_human"], n)
        m["abstained_share"] = _share(m["abstained"], n)
        m["card_share"] = _share(m["card"], n)

    return [months[k] for k in sorted(months, reverse=True)]

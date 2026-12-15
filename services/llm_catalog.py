"""The list of models a human may choose from, refreshed from the gateways.

The built-in table in `services/llm` goes stale: providers add models every
month and retire old ones. A logged-in human refreshes the list in
Inställningar -> Modell; this reads models.dev (the catalogue OpenCode itself
ships, `config.llm_catalog_url`), keeps the models Bok can run, and stores
them as a refresh (migration 062, append-only). The newest refresh *is* the
catalogue: a model missing from it can no longer be chosen or run, and a
chosen model that disappears shows as retired (`llm_selection._effective`).

A model is kept only if Bok can run it and budget it:

- its gateway is Zen (`opencode`) or Go (`opencode-go`);
- it speaks a protocol Bok has an adapter for: Messages (`@ai-sdk/anthropic`)
  or Chat Completions (no SDK of its own, or `openai-compatible`). Models
  served only over `/responses` (`@ai-sdk/openai`) or Google's API are left
  out, as in the built-in table;
- it is not `deprecated`, it can call tools, and it has a price above zero.
  Free models are left out on purpose: a free tier may keep what it is sent,
  and what Bok sends is the company's books.

Prices are converted from USD per million tokens to öre at
`ORE_PER_USD`, the same ~10 SEK/USD the built-in table uses; tiered prices
for very long contexts are ignored (an intake pass stays far below them).
"""

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional

from db.database import db
from domain.types import AuditAction
from repositories.audit_repo import AuditRepository
from repositories.llm_catalog_repo import LlmCatalogRepository
from services.llm import (
    Catalog,
    ModelPrice,
    ProtocolName,
    current_catalog,
    set_catalog,
)

logger = logging.getLogger(__name__)

#: 1 USD in öre -- the same illustrative ~10 SEK/USD as `services/llm`.
ORE_PER_USD = 1000

#: The gateways' entries in models.dev, and Bok's prefix for each.
GATEWAYS = ("opencode", "opencode-go")

#: An SDK package as models.dev names it -> the protocol Bok speaks to it.
#: `None` is "no package of its own": the gateway's default, Chat Completions.
_PROTOCOL_BY_NPM: Dict[Optional[str], ProtocolName] = {
    None: "chat",
    "@ai-sdk/openai-compatible": "chat",
    "@ai-sdk/anthropic": "messages",
}


class CatalogUnavailableError(Exception):
    """The catalogue could not be fetched, or held no model Bok can run.
    Nothing is stored: the list in force stays as it was."""


def _ore(usd: Any) -> int:
    return int(
        (Decimal(str(usd)) * ORE_PER_USD).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    )


def parse_catalog(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """models.dev's `api.json` -> the rows Bok stores, Zen first, each
    gateway's models in the catalogue's own order. Pure; no network."""
    rows: List[Dict[str, Any]] = []
    for gateway in GATEWAYS:
        provider = data.get(gateway) or {}
        default_npm = provider.get("npm")
        for model_id, model in (provider.get("models") or {}).items():
            npm = (model.get("provider") or {}).get("npm") or default_npm
            protocol = _PROTOCOL_BY_NPM.get(npm)
            cost = model.get("cost") or {}
            if (
                protocol is None
                or model.get("status") == "deprecated"
                or not model.get("tool_call")
                or not cost.get("input")
                or not cost.get("output")
            ):
                continue
            rows.append(
                {
                    "model": f"{gateway}/{model_id}",
                    "protocol": protocol,
                    "input_ore_per_million_tokens": _ore(cost["input"]),
                    "output_ore_per_million_tokens": _ore(cost["output"]),
                    # Without a published cache price a cached token costs
                    # what an uncached one does: an overestimate, never under.
                    "cache_read_ore_per_million_tokens": _ore(
                        cost.get("cache_read", cost["input"])
                    ),
                }
            )
    return rows


def _as_catalog(rows: List[Dict[str, Any]]) -> Catalog:
    return {
        r["model"]: (
            r["protocol"],
            ModelPrice(
                input_ore_per_million_tokens=r["input_ore_per_million_tokens"],
                output_ore_per_million_tokens=r["output_ore_per_million_tokens"],
                cache_read_ore_per_million_tokens=r[
                    "cache_read_ore_per_million_tokens"
                ],
            ),
        )
        for r in rows
    }


def catalog_to_json(catalog: Catalog) -> List[Dict[str, Any]]:
    """The catalogue as stored rows -- what `scripts/model_eval.py` hands its
    workers, which run on a copy of old books without migration 062."""
    return [
        {
            "model": model,
            "protocol": protocol,
            "input_ore_per_million_tokens": price.input_ore_per_million_tokens,
            "output_ore_per_million_tokens": price.output_ore_per_million_tokens,
            "cache_read_ore_per_million_tokens": (
                price.cache_read_ore_per_million_tokens
            ),
        }
        for model, (protocol, price) in catalog.items()
    ]


def catalog_from_json(rows: List[Dict[str, Any]]) -> Catalog:
    return _as_catalog(rows)


def load_stored_catalog() -> Optional[Dict[str, Any]]:
    """Put the newest stored refresh in force; at startup. Returns the
    refresh, or None when there is none and the built-in table applies."""
    refresh = LlmCatalogRepository.newest_refresh()
    if refresh is None:
        set_catalog(None)
        return None
    set_catalog(_as_catalog(LlmCatalogRepository.models(refresh["id"])))
    return refresh


def fetch_catalog() -> Dict[str, Any]:
    import httpx

    from config import settings

    try:
        response = httpx.get(
            settings.llm_catalog_url,
            timeout=30.0,
            headers={"Accept": "application/json", "User-Agent": "bok"},
            follow_redirects=True,
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CatalogUnavailableError(
            f"Modellistan kunde inte hämtas: {type(exc).__name__}"
        ) from exc
    if not isinstance(data, dict):
        raise CatalogUnavailableError("Modellistan hade ett okänt format.")
    return data


def status() -> Dict[str, Any]:
    """Where the list in force comes from -- shown next to the refresh button."""
    refresh = LlmCatalogRepository.newest_refresh()
    if refresh is None:
        return {"source": "builtin", "refreshed_at": None, "refreshed_by": None}
    return {
        "source": refresh["source"],
        "refreshed_at": refresh["created_at"].isoformat(),
        "refreshed_by": refresh["refreshed_by"],
    }


def refresh(actor: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Fetch the gateways' catalogue, store it as the list in force, and say
    what changed. `data` is for tests; production fetches it.

    Raises `CatalogUnavailableError` -- and stores nothing -- if the fetch
    fails or leaves no model, so a broken catalogue never empties the list.
    """
    from config import LLM_FALLBACK_MODEL, settings

    if data is None:
        data = fetch_catalog()
    rows = parse_catalog(data)
    if not rows:
        raise CatalogUnavailableError(
            "Modellistan innehöll ingen modell som Bok kan köra."
        )
    before = current_catalog()
    after = _as_catalog(rows)
    added = [m for m in after if m not in before]
    removed = [m for m in before if m not in after]
    repriced = [m for m in after if m in before and before[m][1] != after[m][1]]
    with db.transaction():
        refresh_id = LlmCatalogRepository.record(
            settings.llm_catalog_url, actor, rows, _commit=False
        )
        AuditRepository.log(
            "llm_catalog",
            refresh_id,
            AuditAction.UPDATED.value,
            actor,
            {"models": len(rows), "added": added, "removed": removed},
            _commit=False,
        )
    set_catalog(after)
    if LLM_FALLBACK_MODEL not in after:
        logger.warning(
            "The fallback model %s is no longer in the model list: the agent "
            "cannot run until a human chooses a model.",
            LLM_FALLBACK_MODEL,
        )
    return {
        "models": len(rows),
        "added": added,
        "removed": removed,
        "repriced": repriced,
        "fallback_missing": LLM_FALLBACK_MODEL not in after,
    }


__all__ = [
    "CatalogUnavailableError",
    "catalog_from_json",
    "catalog_to_json",
    "load_stored_catalog",
    "parse_catalog",
    "refresh",
    "status",
]

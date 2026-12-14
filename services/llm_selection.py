"""Which model the agent runs on, chosen by a human in the frontend.

Replaces the `LLM_DEFAULT_MODEL` environment variable. The gateway (the
provider: OpenCode Zen or Go) is the model id's prefix, so one stored model id
is both choices. The current choice is the newest row of `llm_model_settings`
(migration 061, append-only); with no row the fallback in `config.py` applies.
A stored model that has since left the price table (`services/llm`) is not run:
the fallback applies, and `status()` names the retired model so the UI can ask
a human for a new choice.

API keys are *not* settings and stay in the environment. `status()` reports
whether each gateway has one, so the UI can say a choice will not work yet,
but never the key itself.

There is one model for everything: the intake pass and every thread read
`current_model()` when a run starts, so a new choice applies from the next run
in every thread. A thread has no model of its own. Earlier runs keep their own
`agent_runs.model`.
"""

from typing import Any, Dict, List, Optional, Tuple

from config import LLM_FALLBACK_MODEL, settings
from domain.types import AuditAction
from repositories.audit_repo import AuditRepository
from repositories.llm_selection_repo import LlmModelSettingsRepository
from services.llm import UnknownModelError, get_model_info, list_models

#: Shown in the UI; the id prefix is the key.
PROVIDER_LABELS = {
    "opencode": "OpenCode Zen (betalar per token)",
    "opencode-go": "OpenCode Go (abonnemang)",
}


def _effective(
    chosen: Optional[Dict[str, Any]],
) -> Tuple[str, str]:
    """The model to run and why: `chosen`, `default` (nothing chosen yet) or
    `retired` (the stored model has no price row any more)."""
    if not chosen:
        return LLM_FALLBACK_MODEL, "default"
    try:
        get_model_info(chosen["model"])
    except UnknownModelError:
        return LLM_FALLBACK_MODEL, "retired"
    return chosen["model"], "chosen"


def current_model() -> str:
    """The model a pass or a thread turn uses right now."""
    return _effective(LlmModelSettingsRepository.current())[0]


class LlmSelectionService:
    def __init__(self) -> None:
        self.settings = LlmModelSettingsRepository
        self.audit = AuditRepository

    def status(self) -> Dict[str, Any]:
        chosen = self.settings.current()
        model, source = _effective(chosen)
        options: List[Dict[str, Any]] = []
        for info in list_models():
            _, api_key = settings.gateway_for(info.provider)
            options.append(
                {
                    "model": info.model,
                    "name": info.api_model,
                    "provider": info.provider,
                    "provider_label": PROVIDER_LABELS[info.provider],
                    "protocol": info.protocol,
                    "input_ore_per_million_tokens": (
                        info.price.input_ore_per_million_tokens
                    ),
                    "output_ore_per_million_tokens": (
                        info.price.output_ore_per_million_tokens
                    ),
                    "key_configured": bool(api_key),
                }
            )
        return {
            "model": model,
            "source": source,
            "retired_model": (
                chosen["model"] if chosen and source == "retired" else None
            ),
            "set_by": chosen["set_by"] if chosen else None,
            "set_at": chosen["created_at"].isoformat() if chosen else None,
            "runtime_enabled": settings.agent_runtime_enabled,
            "options": options,
        }

    def set_model(self, model: str, actor: str) -> Dict[str, Any]:
        """Record a human's choice. Raises `UnknownModelError` for a model
        with no price row -- refused when chosen, not at the first run. A
        choice equal to the current one is not written again."""
        get_model_info(model)
        chosen = self.settings.current()
        # Compared with the stored row, not `current_model()`: after a
        # retirement the fallback runs, and choosing it must still be written.
        if not chosen or chosen["model"] != model:
            setting_id = self.settings.record(model, actor)
            self.audit.log(
                "llm_model",
                setting_id,
                AuditAction.UPDATED.value,
                actor,
                {"model": model},
            )
        return self.status()


__all__ = ["LlmSelectionService", "UnknownModelError", "current_model"]

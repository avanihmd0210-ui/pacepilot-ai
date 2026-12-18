"""Orchestrator Agent — fast intent classification, entity extraction, and routing."""

from __future__ import annotations

import logging

from app.clients.gemini import GeminiClient
from app.models.agent_io import OrchestratorOutput
from app.models.enums import Intent
from app.prompts.loader import load_prompt

logger = logging.getLogger(__name__)


class OrchestratorAgent:
    def __init__(self, gemini: GeminiClient, model: str) -> None:
        self._gemini = gemini
        self._model = model

    def route(self, *, session_context: str, user_message: str) -> OrchestratorOutput:
        """Never raises — logs any failure and falls back safely to conversation mode."""
        prompt = load_prompt(
            "orchestrator",
            session_context=session_context,
            user_message=user_message,
        )
        try:
            return self._gemini.generate_structured(
                model=self._model,
                prompt=prompt,
                response_schema=OrchestratorOutput,
            )
        except Exception:
            logger.exception("Orchestrator routing failed; degrading to conversation fallback.")
            return OrchestratorOutput(
                intent=Intent.UNCLEAR,
                target_entity=None,
                needs_data=["none"],
                needs_chart=False,
                resolved_pronouns=[],
                route_to="conversation",
            )

import json
import logging

logger = logging.getLogger(__name__)
import re
from typing import Any
from pydantic import BaseModel, Field
from app.config import settings
from app.observability import trace
from app.prompts.routing import ROUTING_SYSTEM_PROMPT


class RoutingDecision(BaseModel):
     provider: str = Field(min_length=1, description="Selected LLM provider name")
     model: str = Field(min_length=1, description="Selected model identifier")
     reason: str = Field(description="Brief justification for the routing decision")


class LLMRouter:

    def __init__(self, default_provider: str = "bedrock", default_model: str = ""):
        self.default_provider = default_provider
        self.default_model = default_model

    def _build_provider_spec(self, providers: dict[str, Any]) -> str:
        lines = []
        for name, p in providers.items():
            models = getattr(p, "supported_models", [])
            default = getattr(p, "default_model", "default")
            model_list = ", ".join(models) if models else default
            lines.append(f"- Provider '{name}': default model '{default}', available models: [{model_list}]")
        return "\n".join(lines) if lines else "- Provider 'bedrock': amazon.nova-lite-v1:0"


    def _parse_decision(self, raw_output: str) -> dict:
        text = raw_output.strip()
        # Strip markdown code blocks if present
        if "```" in text:
            match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
            if match:
                text = match.group(1).strip()

        # Find first JSON object
        brace_start = text.find("{")
        brace_end = text.rfind("}")
        if brace_start != -1 and brace_end != -1:
            text = text[brace_start:brace_end + 1]

        return json.loads(text)

    def validate_decision(self,raw_decision: dict, registered_providers: dict[str, Any]) -> RoutingDecision:

        if not registered_providers:
            raise ValueError("No LLM providers are registered.")

        if not isinstance(raw_decision, dict):
            raise ValueError("Routing response must be a JSON object.")

        provider = str(raw_decision.get("provider", "")).strip().lower()
        model = str(raw_decision.get("model", "")).strip()
        reason = str(raw_decision.get("reason", "Intelligent LLM routing selection.")).strip()

        # 1. Validate provider
        if provider not in registered_providers:
            old_provider = provider

            provider = (
                self.default_provider
                if self.default_provider in registered_providers
                else next(iter(registered_providers))
            )

            reason = f"Provider '{old_provider}' invalid; using '{provider}'."

        # 2. Get selected provider details
        provider_obj = registered_providers[provider]

        supported_models = getattr(provider_obj, "supported_models", [])
        default_model = getattr(provider_obj, "default_model", "")

        # 3. Validate model
        if not model or (supported_models and model not in supported_models):
            model = default_model or (
                supported_models[0]
                if supported_models
                else settings().bedrock_chat_model
            )

            reason += f" Model adjusted to '{model}'."

        # 4. Return final routing decision
        return RoutingDecision(
            provider=provider,
            model=model,
            reason=reason
        )


    @trace("route_query")
    def route(self, query: str, evidence: str,registered_providers: dict[str, Any], routing_executor=None,history: list = None ) -> RoutingDecision:
        """
        Invokes the routing LLM to select a provider and model.
        Falls back to the default provider if routing fails.
        """

        if not registered_providers:
            raise ValueError("No LLM providers are registered.")

        # Build routing prompt
        spec = self._build_provider_spec(registered_providers)

        system_prompt = ROUTING_SYSTEM_PROMPT.format(
            available_providers_spec=spec
        )

        evidence_snippet = (
            evidence[:800] + "..."
            if len(evidence) > 800
            else evidence
        )

        routing_prompt = (
            f"USER QUERY: {query}\n\n"
            f"EVIDENCE SUMMARY LENGTH: {len(evidence)} characters\n"
            f"EVIDENCE PREVIEW:\n{evidence_snippet}\n\n"
            "Analyze complexity, reasoning, and context. "
            "Output the JSON routing decision:"
        )

        try:
            # Execute routing LLM
            if routing_executor is None:

                provider_name = settings().routing_provider or self.default_provider

                if provider_name not in registered_providers:
                    provider_name = next(iter(registered_providers))

                provider = registered_providers[provider_name]

                routing_model = (
                    settings().routing_model
                    or getattr(provider, "default_model", settings().bedrock_chat_model)
                )

                raw_output = provider.chat(
                    messages=[{"role": "user", "content": routing_prompt}],
                    system=system_prompt,
                    model=routing_model,
                    max_tokens=200,
                    temperature=0.0
                )

            else:
                raw_output = routing_executor(system_prompt, routing_prompt)

            # Parse and validate routing decision
            raw_dict = self._parse_decision(raw_output)

            return self.validate_decision(raw_dict, registered_providers)

        except Exception as exc:
            logger.warning(
                "LLM routing failed (%s); using default provider",
                type(exc).__name__
            )

            # Fallback to default provider
            fallback_provider = (
                self.default_provider
                if self.default_provider in registered_providers
                else next(iter(registered_providers))
            )

            provider = registered_providers[fallback_provider]

            fallback_model = getattr(
                provider,
                "default_model",
                settings().bedrock_chat_model
            )

            return RoutingDecision(
                provider=fallback_provider,
                model=fallback_model,
                reason=(
                    f"Routing evaluation encountered an error "
                    f"({type(exc).__name__}); using reliable default."
                )
            )

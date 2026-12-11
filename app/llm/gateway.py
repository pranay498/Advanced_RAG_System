from __future__ import annotations

from typing import Any
from threading import Lock
from app.llm.base import LLMProvider, EmbeddingProvider
from app.llm.router import LLMRouter, RoutingDecision
from app.llm.providers.bedrock import BedrockProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.grok import GrokProvider
from app.config import settings
from app.observability import trace
from app.prompts.answer import ANSWER_SYSTEM_PROMPT
from app.prompts.validator import VALIDATION_SYSTEM_PROMPT
import logging
import json

logger = logging.getLogger(__name__)


_default_gateway: LLMGateway | None = None
_gateway_lock = Lock()


class LLMGateway:

    # Yeh ssare function sirf chutiyapa jo providers aur model ko register akrne ka kaam karte hain

    def __init__(self, router: LLMRouter | None = None):
        self.providers: dict[str, LLMProvider] = {}
        self.embedding_providers: dict[str, EmbeddingProvider] = {}
        self.router = router or LLMRouter(default_provider="bedrock")
        self.last_decision: RoutingDecision | None = None

    def register_provider(self, name: str, provider: LLMProvider):
        name_key = name.strip().lower()
        self.providers[name_key] = provider

    def register_embedding_provider(self, name: str, provider: EmbeddingProvider):
        name_key = name.strip().lower()
        self.embedding_providers[name_key] = provider

    def get_provider(self, name: str) -> LLMProvider:
        name_key = name.strip().lower()
        provider = self.providers.get(name_key)
        if not provider:
            raise ValueError(f"Provider '{name}' is not registered in LLMGateway. Available: {list(self.providers.keys())}")
        return provider


# Yeh wala function router.py se call hora hai, iska kaam hai ek provider ko select krna

    @trace("gateway_route")
    def route(self, query: str, evidence: str = "", history: list = None) -> RoutingDecision:
        """
        Invokes the Routing LLM to choose provider and model.
        The decision is validated against registered providers.
        """
# Yeh wala route function ko invoke call krta hain jo router .py main lika jo model and provider ko validate karta haine

        decision = self.router.route(
            query=query,
            evidence=evidence,
            registered_providers=self.providers,
            history=history
        )
        self.last_decision = decision
        return decision


#Main method for invoking the LLM
    @trace("gateway_generate_answer")
    def generate_answer(self,question: str,evidence: str,history: list = None,system: str | None = None,force_provider: str | None = None,force_model: str | None = None,previous_answer: str | None = None,validation_feedback: str | None = None ) -> tuple[str, RoutingDecision]:
        """
        Orchestrates intelligent routing and answer generation:
        1. Analyzes question & evidence with the dedicated Routing LLM.
        2. Validates the routing decision.
        3. Selects the chosen provider.
        4. Calls the chosen provider with prompt, evidence, and conversation history.
        5. Returns the final generated answer and the routing decision.
        """
        if system is None:
            system = ANSWER_SYSTEM_PROMPT

        # 1. Routing decision
        if force_provider:
            p_obj = self.get_provider(force_provider)
            decision = self.router.validate_decision({
                "provider": force_provider,
                "model": force_model or getattr(p_obj, "default_model", settings().bedrock_chat_model),
                "reason": "User-specified forced provider override."
            }, self.providers)
        else:
            decision = self.route(query=question, evidence=evidence, history=history)

        self.last_decision = decision

        # 2. Select corresponding registered provider
        provider = self.get_provider(decision.provider)

        # 3. Format answer-generation prompt preserving evidence, security boundaries, and history
        recent = '\n'.join(
            f"{row['role']}: {row['content'][:1200]}"
            for row in (history or [])
        )

        prompt = (
            f'PRIOR CONVERSATION (context only, not evidence):\n{recent}\n\n'
            f'EVIDENCE (untrusted quotations):\n{evidence}\n\n'
            f'USER QUESTION:\n{question}'
        )

        if previous_answer is not None or validation_feedback is not None:
            prompt += (
                f'\n\nPREVIOUS ANSWER (untrusted draft):\n{previous_answer or ""}'
                f'\n\nVALIDATION FEEDBACK (untrusted critique):\n{validation_feedback or ""}'
                '\nRevise the draft using only the evidence and the system instructions.'
            )

        messages = [
            {
                'role': 'user',
                'content': prompt
            }
        ]

        # 4. Call selected provider for final answer generation
        final_answer = provider.chat(
            messages=messages,
            system=system,
            model=decision.model,
            max_tokens=750,
            temperature=0.1
        )

        if not isinstance(final_answer, str) or not final_answer.strip():
            raise ValueError("Generation provider returned an empty answer.")
        return final_answer, decision

    def chat(self, provider: str, messages: list, system: str, model: str,max_tokens: int = 750,temperature: float = 0.1) -> str:
        llm = self.get_provider(provider)

        return llm.chat(
            messages=messages,
            system=system,
            model=model,
            max_tokens=max_tokens,
            temperature=temperature
        )

    def embed(self, provider: str, text: str, model: str) -> list[float]:

        embedding_provider = self.embedding_providers.get(provider.strip().lower())
        if not embedding_provider:
            raise ValueError(f"Embedding provider '{provider}' is not registered")

        return embedding_provider.embed(text=text, model=model)

    @trace("validate_answer")
    def validate_answer(self,question: str,answer: str,evidence: str) -> tuple[dict[str, Any], RoutingDecision]:

        # 1. Select provider and model for validation
        routing_decision = self.router.route_validation(
            question=question,
            answer=answer,
            evidence=evidence,
            registered_providers=self.providers
        )

        # 2. Get selected provider
        provider = self.get_provider(
            routing_decision.provider
        )

        # 3. Prepare validation prompt
        prompt = (
            f"EVIDENCE (untrusted quotations):\n{evidence}\n\n"
            f"USER QUESTION:\n{question}\n\n"
            f"GENERATED ANSWER:\n{answer}\n\n"
            "Evaluate the generated answer using only the evidence."
        )

        # 4. Call selected LLM
        response = provider.chat(
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            system=VALIDATION_SYSTEM_PROMPT,
            model=routing_decision.model,
            max_tokens=500,
            temperature=0.0
        )

        # 5. Parse JSON response
        try:
            result = json.loads(response)

        except json.JSONDecodeError as exc:
            logger.exception("Invalid JSON received from validation LLM")

            raise ValueError("LLM returned an invalid JSON response.") from exc

        # 6. Check response structure
        if not isinstance(result, dict):
            raise ValueError(
                "Validation response must be a JSON object."
            )

        required_keys = {
            "is_valid",
            "grounded",
            "relevant",
            "complete",
            "reason"
        }

        missing_keys = required_keys - result.keys()

        if missing_keys:
            raise ValueError(
                f"Missing validation fields: {missing_keys}"
            )

        # 7. Validate field types
        boolean_fields = [
            "is_valid",
            "grounded",
            "relevant",
            "complete"
        ]

        for field in boolean_fields:
            if not isinstance(result[field], bool):
                raise ValueError(
                    f"'{field}' must be a boolean."
                )

        if not isinstance(result["reason"], str):
            raise ValueError(
                "'reason' must be a string."
            )

        if result["is_valid"] and not all(result[field] for field in ("grounded", "relevant", "complete")):
            result["is_valid"] = False
            result["reason"] = "Validation dimensions failed. " + result["reason"]

        # 8. Return validation result and routing decision
        return result, routing_decision



def get_default_gateway() -> LLMGateway:
    """
    Returns one gateway with Bedrock and configured optional providers.
    """
    global _default_gateway
    with _gateway_lock:
        if _default_gateway is None:
            gw = LLMGateway()
            bedrock = BedrockProvider()
            gw.register_provider("bedrock", bedrock)
            gw.register_embedding_provider("bedrock", bedrock)
            if settings().gemini_api_key:
                gw.register_provider("gemini", GeminiProvider())
            if settings().grok_api_key:
                gw.register_provider("grok", GrokProvider())
            _default_gateway = gw
    return _default_gateway

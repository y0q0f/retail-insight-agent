"""Opt-in compatible-API runtime configuration, injected through process variables."""

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..evaluation.pilot_ledger import PilotLedger
from ..evaluation.provider_pilot import REQUESTS_PER_MODE, Budget, endpoint_allowed


@dataclass(frozen=True)
class ProviderSettings:
    provider: str
    model: str
    endpoint: str
    host: str
    api_key: str = field(repr=False)

    @classmethod
    def approved(cls, host, model):
        settings = cls(
            os.environ.get("LLM_PROVIDER", ""),
            os.environ.get("LLM_MODEL", ""),
            os.environ.get("LLM_BASE_URL", ""),
            host or "",
            os.environ.get("LLM_API_KEY", ""),
        )
        if (
            settings.provider not in {"qwen", "deepseek"}
            or not settings.api_key
            or not settings.model
            or settings.model != model
            or not endpoint_allowed(settings.endpoint, settings.host)
        ):
            raise ValueError("Provider configuration differs from approved scope")
        return settings

    def budget(
        self, path, requests, tokens, usd, input_price, output_price, *, mode_cap
    ):
        scope = "|".join(
            (
                self.provider,
                self.model,
                self.endpoint,
                str(input_price),
                str(output_price),
            )
        )
        budget = Budget(min(requests, mode_cap), usd, input_price, output_price)
        budget.ledger = PilotLedger(
            path, max_requests=requests, max_tokens=tokens, max_usd=usd, scope=scope
        )
        return budget

    @contextmanager
    def client(self):
        import httpx
        from openai import OpenAI

        with (
            httpx.Client(trust_env=False, follow_redirects=False) as transport,
            OpenAI(
                api_key=self.api_key,
                base_url=self.endpoint,
                http_client=transport,
                max_retries=0,
                timeout=10,
            ) as client,
        ):
            yield client


def runtime_provider():
    mode = os.environ.get("RETAIL_PLANNER_MODE", "local")
    if mode == "local":
        return None
    if mode != "llm":
        raise ValueError("RETAIL_PLANNER_MODE must be local or llm")
    if (
        os.environ.get("RETAIL_LIVE_AUTHORIZED") != "1"
        or os.environ.get("LLM_VERIFIED_BYTE_TOKEN_BOUND") != "1"
    ):
        raise ValueError(
            "Model mode needs live authorization and a verified token bound"
        )
    provider = ProviderSettings.approved(
        os.environ.get("LLM_APPROVED_HOST"), os.environ.get("LLM_APPROVED_MODEL")
    )
    try:
        budget = provider.budget(
            Path(os.environ["LLM_BUDGET_LEDGER"]),
            int(os.environ["LLM_MAX_REQUESTS"]),
            int(os.environ["LLM_MAX_TOKENS"]),
            Decimal(os.environ["LLM_MAX_USD"]),
            Decimal(os.environ["LLM_INPUT_USD_PER_MILLION"]),
            Decimal(os.environ["LLM_OUTPUT_USD_PER_MILLION"]),
            mode_cap=REQUESTS_PER_MODE,
        )
    except (KeyError, ValueError, InvalidOperation) as error:
        raise ValueError(
            "Model mode needs approved billing limits and a budget ledger"
        ) from error
    budget.reconcile_verified = True
    return provider, budget

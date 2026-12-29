"""One door to every model: budget, retries, circuit breaker, validation and fallback."""
import json
import random
import time
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from .providers import (
    MAX_OUTPUT, Bedrock, OfflinePlanner, Ollama, Provider, TransientError, prompt_and_schema)
from .schemas import Step, parse_step
from .settings import Settings
from .store import Store
from .telemetry import Tracer


T = TypeVar("T")


class Unavailable(Exception):
    """No provider could return a valid step."""


@dataclass
class Usage:
    provider: str = "none"
    degraded: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


class Breaker:
    """After `limit` failures in a row, skip the provider for `cooldown` seconds."""

    def __init__(self, limit: int = 3, cooldown: float = 30, clock: Callable[[], float] = time.monotonic):
        self.limit, self.cooldown, self.clock = limit, cooldown, clock
        self.failures, self.opened_at = 0, 0.0

    def allows(self) -> bool:
        return self.failures < self.limit or self.clock() - self.opened_at >= self.cooldown

    def record(self, ok: bool) -> None:
        self.failures = 0 if ok else self.failures + 1
        if self.failures >= self.limit:
            self.opened_at = self.clock()


class Gateway:
    def __init__(self, providers: list[Provider], settings: Settings, store: Store,
                 sleep: Callable[[float], None] = time.sleep, attempts: int = 2):
        if any(p.paid for p in providers) and not (
                settings.input_usd_per_mtok > 0 and settings.output_usd_per_mtok > 0):
            raise ValueError("Set COST_INPUT_USD_PER_MTOK and COST_OUTPUT_USD_PER_MTOK for paid models")
        self.providers, self.settings, self.store = providers, settings, store
        self.sleep, self.attempts = sleep, attempts
        self.breakers = {p.name: Breaker() for p in providers}

    def _cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.settings.input_usd_per_mtok
                + tokens_out * self.settings.output_usd_per_mtok) / 1e6

    @staticmethod
    def _most_tokens(payload: dict[str, Any]) -> int:
        """Upper estimate: one token per UTF-8 byte, plus room for the tool schema."""
        return len((prompt_and_schema(payload)[0] + json.dumps(payload, ensure_ascii=False)).encode()) + 2000

    def next_step(self, payload: dict[str, Any], tracer: Tracer, usage: Usage) -> Step:
        return self.ask(payload, parse_step, tracer, usage)

    def ask(self, payload: dict[str, Any], parse: Callable[[str], T], tracer: Tracer,
            usage: Usage) -> T:
        for position, provider in enumerate(self.providers):
            breaker = self.breakers[provider.name]
            for attempt in range(self.attempts):
                if not breaker.allows():
                    break
                reservation = None
                if provider.paid:
                    held = self._cost(self._most_tokens(payload), MAX_OUTPUT)
                    # If the call fails, the hold stays: a timed-out call may still be billed.
                    reservation = self.store.reserve(held, self.settings.daily_budget_usd)
                    if reservation is None:
                        break
                try:
                    with tracer.span("chat", **{"gen_ai.request.model": provider.name,
                                                "task": payload.get("task", "step"),
                                                "attempt": attempt + 1}) as attributes:
                        raw, tokens_in, tokens_out = provider.complete(payload)
                        cost = 0.0
                        if provider.paid:
                            cost = self._cost(tokens_in, tokens_out)
                            self.store.settle(reservation, cost)
                        usage.tokens_in += tokens_in
                        usage.tokens_out += tokens_out
                        usage.cost_usd += cost
                        attributes.update({"gen_ai.usage.input_tokens": tokens_in,
                                           "gen_ai.usage.output_tokens": tokens_out})
                        parsed = parse(raw)
                except (TransientError, ValueError) as exc:
                    breaker.record(False)
                    if isinstance(exc, TransientError) and attempt + 1 < self.attempts:
                        self.sleep(0.2 * 2 ** attempt + random.uniform(0, 0.1))
                    continue
                except Exception:  # e.g. bad credentials: retrying cannot help
                    breaker.record(False)
                    break
                breaker.record(True)
                usage.provider = provider.name
                usage.degraded = usage.degraded or position > 0
                return parsed
        raise Unavailable


def build(settings: Settings, store: Store) -> Gateway:
    if settings.provider == "ollama":
        providers: list[Provider] = [
            Ollama(settings.ollama_url, settings.ollama_model, settings.timeout_s)]
    elif settings.provider == "bedrock":
        providers = [Bedrock(settings.bedrock_model, settings.aws_region, settings.timeout_s)]
    elif settings.provider == "offline":
        providers = [OfflinePlanner()]
    else:
        raise ValueError(f"Unknown AI_PROVIDER: {settings.provider}")
    if settings.fallback == "offline" and settings.provider != "offline":
        providers.append(OfflinePlanner())
    return Gateway(providers, settings, store)

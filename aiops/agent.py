"""The agent loop. The model proposes a step; this code decides whether it happens."""
from typing import Any

import engine

from . import guardrails
from .gateway import Gateway, Unavailable, Usage
from .providers import PROMPT_VERSION
from .retrieval import Retriever
from .schemas import Result, Step
from .security import Principal
from .settings import Settings
from .store import Store, open_store
from .telemetry import Tracer
from .tools import ToolBox, ToolError


class Assistant:
    def __init__(self, gateway: Gateway, retriever: Retriever, store: Store, settings: Settings):
        self.gateway, self.retriever, self.store = gateway, retriever, store
        self.settings = settings

    def ask(self, who: Principal, question: str, cutoff: int = 60) -> Result:
        tracer, usage = Tracer(), Usage()
        question = guardrails.redact(question)  # before the model, the trace and the audit log
        with tracer.span("invoke_agent", role=who.role):
            result = self._decide(who, question, cutoff, tracer, usage)
        result.provider, result.degraded = usage.provider, usage.degraded
        result.tokens_in, result.tokens_out = usage.tokens_in, usage.tokens_out
        result.cost_usd, result.ms = round(usage.cost_usd, 6), tracer.elapsed_ms()
        self.store.save(who, question, result, tracer.spans, {
            "prompt": PROMPT_VERSION, "knowledge": self.retriever.version, "rules": engine.VERSION})
        return result

    def _decide(self, who: Principal, question: str, cutoff: int, tracer: Tracer,
                usage: Usage) -> Result:
        def finish(status: str, reason: str, answer: str, **extra: Any) -> Result:
            return Result(trace_id=tracer.trace_id, status=status, reason=reason, answer=answer,
                          tools=used, evidence=evidence, **extra)

        used: list[str] = []
        evidence: dict[str, Any] = {}
        # 1. Input checks. A refusal here costs nothing because no model is called.
        if guardrails.looks_like_injection(question):
            return finish("refused", "suspected_injection", "请求包含可疑指令。Suspicious instructions found.")
        orders = guardrails.find_orders(question)
        if any(not who.may_access(order) for order in orders):
            return finish("refused", "order_not_permitted", "无权查看该订单。You cannot view this order.")

        # 2. Bounded loop.
        toolbox, feedback, repaired = ToolBox(who, self.retriever, cutoff), [], False
        for _ in range(self.settings.max_steps):
            allowed = sorted(who.tools - ({"search_knowledge"} if "search_knowledge" in used else set()))
            try:
                step = self.gateway.next_step({
                    "question": question, "orders": orders, "allowed_tools": allowed,
                    "evidence": evidence, "feedback": feedback}, tracer, usage)
            except Unavailable:
                return finish("review", "model_unavailable", self._facts(evidence))
            if step.kind == "escalate":
                return finish("review", "model_escalated", self._facts(evidence))
            if step.kind == "answer":
                with tracer.span("verify_answer") as attributes:
                    feedback = guardrails.verify(
                        step.answer, step.citations, evidence, question)
                    attributes["problems"] = ",".join(feedback)
                if not feedback:
                    if self._only_unknown(evidence):
                        return finish("review", "insufficient_evidence", step.answer,
                                      citations=step.citations)
                    return finish("answered", "verified", step.answer, citations=step.citations)
                if repaired:
                    return finish("review", "+".join(feedback), self._facts(evidence))
                repaired = True  # one chance to fix it
                continue
            # 3. A tool call. Check it, run it, and record what it returned.
            try:
                self._validate(step, allowed, orders, used, evidence)
                with tracer.span("execute_tool", **{"gen_ai.tool.name": step.tool,
                                                    "order": step.order or ""}):
                    if step.tool == "propose_action":
                        number = self.store.propose(
                            tracer.trace_id, step.order, step.action,
                            guardrails.redact(step.reason)[:300], who.user)
                    elif step.tool == "search_knowledge":
                        evidence.update(toolbox.search_knowledge(guardrails.redact(step.query)))
                    else:
                        evidence.update(getattr(toolbox, step.tool)(step.order))
            except ToolError as exc:
                return finish("review", str(exc), self._facts(evidence))
            except (OSError, ValueError):
                return finish("review", "tool_failed", self._facts(evidence))
            used.append(step.tool)
            if step.tool == "propose_action":
                return finish("awaiting_approval", "proposal_created",
                              f"提议 #{number}（{step.action}，{step.order}）等待主管审批，尚未执行。"
                              f" Proposal #{number} is waiting for a lead. Nothing has been executed.",
                              proposal_id=number, citations=list(evidence))
        return finish("review", "step_limit", self._facts(evidence))

    @staticmethod
    def _validate(step: Step, allowed: list[str], orders: list[str], used: list[str],
                  evidence: dict[str, Any]) -> None:
        if step.tool not in allowed:
            raise ToolError("tool_not_permitted")
        if step.tool == "search_knowledge":
            if not step.query:
                raise ToolError("missing_query")
            return
        if step.order not in orders:  # the model may not widen the user's question
            raise ToolError("order_not_in_question")
        if step.tool == "propose_action":
            if not step.action or not step.reason:
                raise ToolError("incomplete_proposal")
            if not any(key.endswith(f":{step.order}") for key in evidence):
                raise ToolError("proposal_without_evidence")
        elif f"{step.tool.removeprefix('get_')}:{step.order}" in evidence:
            raise ToolError("repeated_tool")

    @staticmethod
    def _only_unknown(evidence: dict[str, Any]) -> bool:
        """True if the live records that were read all say that nothing is known."""
        records = [v for k, v in evidence.items() if not k.startswith("kb:")]
        return bool(records) and all(
            v.get("code") == "UNKNOWN" or v.get("status") in ("NOT_FOUND", "WAITING", "HOLD")
            for v in records)

    @staticmethod
    def _facts(evidence: dict[str, Any]) -> str:
        """Safe summary written by code, used whenever model text is not trusted."""
        facts = [f"{k} = {v.get('code') or v.get('status')}" for k, v in evidence.items()
                 if not k.startswith("kb:")]
        return "需要人工复核。Needs human review. " + "; ".join(facts or ["没有证据 No evidence"])


def build(settings: Settings | None = None) -> Assistant:
    from .gateway import build as build_gateway
    from .retrieval import hashing_embedder, ollama_embedder
    settings = settings or Settings.from_env()
    store = open_store(settings.database_url)
    embed = (ollama_embedder(settings.ollama_url, settings.embed_model) if settings.embed_model
             else hashing_embedder)
    if settings.database_url:
        from .retrieval import PgRetriever
        retriever: Retriever = PgRetriever(store.pool, settings.embed_model or "hashing", embed=embed)
    else:
        retriever = Retriever(embed=embed)
    return Assistant(build_gateway(settings, store), retriever, store, settings)

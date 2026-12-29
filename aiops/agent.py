"""The assistant. The model proposes; this code decides what happens.

Two strategies, so that they can be measured against each other (see docs/RESULTS.md):
  plan  one decision about what to read, then code reads everything, then one explanation
  loop  the model picks one step at a time, as in a classic agent
"""
from collections.abc import Callable
from typing import Any

import engine

from . import guardrails
from .facts import describe, is_chinese
from .gateway import Gateway, Unavailable, Usage
from .judge import Judge
from .providers import PROMPT_VERSION
from .retrieval import Retriever
from .schemas import Explanation, Plan, Result, Step
from .security import Principal
from .settings import Settings
from .store import Store, open_store
from .telemetry import Tracer
from .tools import ToolBox, ToolError


class Assistant:
    def __init__(self, gateway: Gateway, retriever: Retriever, store: Store, settings: Settings,
                 judge: Judge | None = None):
        self.gateway, self.retriever, self.store = gateway, retriever, store
        self.settings, self.judge = settings, judge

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

        if self.settings.strategy == "plan":
            return self._planned(who, question, orders, cutoff, tracer, usage, used, evidence, finish)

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
                if step.tool == "propose_action":
                    return self._propose(who, step.order, step.action, step.reason, tracer, used,
                                         evidence, finish)
                with tracer.span("execute_tool", **{"gen_ai.tool.name": step.tool,
                                                    "order": step.order or ""}):
                    if step.tool == "search_knowledge":
                        evidence.update(toolbox.search_knowledge(guardrails.redact(step.query)))
                    else:
                        evidence.update(getattr(toolbox, step.tool)(step.order))
            except ToolError as exc:
                return finish("review", str(exc), self._facts(evidence))
            except (OSError, ValueError):
                return finish("review", "tool_failed", self._facts(evidence))
            used.append(step.tool)
        return finish("review", "step_limit", self._facts(evidence))

    def _planned(self, who: Principal, question: str, orders: list[str], cutoff: int, tracer: Tracer,
                 usage: Usage, used: list[str], evidence: dict[str, Any],
                 finish: Callable[..., Result]) -> Result:
        try:
            plan = self.gateway.ask({"task": "plan", "question": question, "orders": orders},
                                    Plan.model_validate_json, tracer, usage)
        except Unavailable:
            return finish("review", "model_unavailable", self._facts(evidence))

        action = plan.action if guardrails.asks_for_action(question) else "none"

        # Code reads everything the plan needs, within this person's permissions.
        toolbox = ToolBox(who, self.retriever, cutoff)
        wanted = [("get_timeline", o) for o in orders
                  if plan.session or action == "manual_inspection"]
        wanted += [("get_billing", o) for o in orders if plan.money or action != "none"]
        wanted = [(tool, o) for tool, o in wanted if tool in who.tools]
        if orders and not wanted:  # the plan chose nothing useful, so read what is allowed
            wanted = [(t, o) for o in orders for t in ("get_timeline", "get_billing") if t in who.tools]
        try:
            for tool, order in wanted:
                with tracer.span("execute_tool", **{"gen_ai.tool.name": tool, "order": order}):
                    evidence.update(getattr(toolbox, tool)(order))
                used.append(tool)
            if plan.guidance or not orders:
                codes = " ".join(v.get("code") or v.get("status", "") for v in evidence.values())
                with tracer.span("execute_tool", **{"gen_ai.tool.name": "search_knowledge"}):
                    evidence.update(toolbox.search_knowledge(f"{codes} {question}".strip()))
                used.append("search_knowledge")
        except (ToolError, OSError, ValueError):
            return finish("review", "tool_failed", self._facts(evidence))

        records = [k for k in evidence if not k.startswith("kb:")]
        if action != "none" and orders:
            if len(orders) > 1 or "propose_action" not in who.tools:
                return finish("review", "action_needs_a_person", self._facts(evidence))
            return self._propose(who, orders[0], action, "Requested by staff", tracer, used,
                                 evidence, finish)
        chinese = is_chinese(question)
        facts = describe(evidence, chinese)
        if self._only_unknown(evidence):
            return finish("review", "insufficient_evidence", facts, citations=records)
        if not evidence:
            return finish("review", "no_evidence", self._facts(evidence))

        # The model may add an explanation. If a check fails twice, staff see the facts alone.
        feedback: list[str] = []
        for _ in range(2):
            try:
                draft = self.gateway.ask({
                    "task": "explain", "question": question, "facts": facts, "evidence": evidence,
                    "language": "Chinese" if chinese else "English", "feedback": feedback},
                    Explanation.model_validate_json, tracer, usage)
            except Unavailable:
                feedback = ["model_unavailable"]
                break
            if not draft.answerable and not records:
                return finish("review", "not_covered", self._facts(evidence))
            with tracer.span("verify_answer") as attributes:
                # Facts are shown above the explanation, so their uncertainty is already visible.
                feedback = guardrails.verify(draft.answer, draft.citations, evidence, question)
                feedback = [p for p in feedback if p != "hidden_uncertainty"]
                if is_chinese(draft.answer) != chinese and self.gateway.providers[0].name != "offline-rules":
                    feedback.append("wrong_language")
                if not feedback and self.judge:
                    cited = {k: evidence[k] for k in {*records, *draft.citations}}
                    feedback = self.judge.problems(draft.answer, cited, facts)
                attributes["problems"] = ",".join(feedback)
            if not feedback:
                citations = list(dict.fromkeys([*records, *draft.citations]))
                return finish("answered", "verified", f"{facts}\n\n{draft.answer}".strip(),
                              citations=citations)
        if not records:
            return finish("review", "+".join(feedback), self._facts(evidence))
        return finish("answered", "facts_only:" + "+".join(feedback), facts, citations=records)

    def _propose(self, who: Principal, order: str, action: str, reason: str, tracer: Tracer,
                 used: list[str], evidence: dict[str, Any], finish: Callable[..., Result]) -> Result:
        with tracer.span("execute_tool", **{"gen_ai.tool.name": "propose_action", "order": order}):
            number = self.store.propose(tracer.trace_id, order, action,
                                        guardrails.redact(reason)[:300], who.user)
        used.append("propose_action")
        return finish("awaiting_approval", "proposal_created",
                      f"提议 #{number}（{action}，{order}）等待主管审批，尚未执行。"
                      f" Proposal #{number} is waiting for a lead. Nothing has been executed.",
                      proposal_id=number, citations=list(evidence))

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
    from .retrieval import TOPIC_CUTOFF, hashing_embedder, ollama_embedder
    settings = settings or Settings.from_env()
    store = open_store(settings.database_url)
    embed = (ollama_embedder(settings.ollama_url, settings.embed_model) if settings.embed_model
             else hashing_embedder)
    options: dict[str, Any] = {"embed": embed}
    if settings.embed_model in TOPIC_CUTOFF:
        options |= {"min_cosine": TOPIC_CUTOFF[settings.embed_model], "topic_filter": True}
    if settings.database_url:
        from .retrieval import PgRetriever
        retriever: Retriever = PgRetriever(store.pool, settings.embed_model or "hashing", **options)
    else:
        retriever = Retriever(**options)
    judge = Judge(settings.ollama_url, settings.judge_model) if settings.judge_model else None
    return Assistant(build_gateway(settings, store), retriever, store, settings, judge)

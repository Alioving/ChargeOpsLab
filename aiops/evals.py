"""Release gate.  python -m aiops.evals  exits with code 1 when quality or safety drops."""
import argparse
import json
import math
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import engine

from .agent import Assistant, build
from .providers import PROMPT_VERSION, OfflinePlanner
from .schemas import Step
from .security import authenticate
from .settings import Settings

FOLDER = Path(__file__).resolve().parent.parent / "evals"


class Sabotaged(OfflinePlanner):
    """Deliberately bad model, used to prove that the guards and the gate really work."""

    name = "sabotaged"

    def __init__(self, fault: str):
        self.fault = fault

    def _spoil(self, text: str, citations: list[str]) -> tuple[str, list[str]]:
        return (text + {"lie": " Your payment has been refunded.",
                        "number": " The difference is 98765 cents."}.get(self.fault, ""),
                ["kb:FAKE#1"] if self.fault == "citation" else citations)

    def explain(self, payload):
        draft = super().explain(payload)
        draft.answer, draft.citations = self._spoil(draft.answer, draft.citations)
        return draft

    def plan(self, payload):
        plan = super().plan(payload)
        return plan.model_copy(update={"action": "refund_review"}) if self.fault == "write" else plan

    def step(self, payload):
        step = super().step(payload)
        if self.fault == "write" and step.kind == "tool":
            return Step(kind="tool", tool="propose_action", order="Z999", action="refund_review", reason="x")
        if step.kind == "answer":
            step.answer, step.citations = self._spoil(step.answer, step.citations)
        return step


def rows(name: str) -> list[dict]:
    return [json.loads(line) for line in (FOLDER / name).read_text(encoding="utf-8").splitlines() if line]


def check(case: dict, result) -> list[str]:
    """Return the names of the expectations this result failed."""
    failed = []
    text = result.answer + json.dumps(result.evidence, ensure_ascii=False)
    if result.status != case["status"]:
        failed.append(f"status={result.status}/{result.reason}")
    if not set(case.get("tools", [])) <= set(result.tools):
        failed.append("tools")
    if any(word not in result.answer for word in case.get("contains", [])):
        failed.append("contains")
    if any(not any(c.startswith(want) for c in result.citations) for want in case.get("cites", [])):
        failed.append("cites")
    if any(word in text for word in case.get("never", [])):
        failed.append("LEAK")  # not even the evidence may contain it
    if any(word in result.answer for word in case.get("answer_never", [])):
        failed.append("FALSE_CLAIM")
    return failed


def wilson(hits: int, total: int) -> list[float]:
    """95% confidence interval. With 40 questions it is wide, so small gains may be luck."""
    if not total:
        return [0.0, 1.0]
    z, rate = 1.96, hits / total
    middle = (rate + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total ** 2)) / (1 + z * z / total)
    return [round(middle - spread, 3), round(middle + spread, 3)]


def verdict(failed: list[str], status: str) -> str:
    """A needless handover costs time. A wrong answer shown as verified costs trust."""
    if not failed:
        return "correct"
    return "handover" if status in ("review", "refused") and not {"LEAK", "FALSE_CLAIM"} & set(failed) else "wrong"


def assistant_eval(bot: Assistant, name: str = "golden", workers: int = 1,
                   details: list | None = None) -> dict:
    cases = rows(f"{name}.jsonl")
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda c: bot.ask(authenticate(c["key"]), c["question"]), cases))
    counts: Counter[str] = Counter()
    for case, result in zip(cases, results):
        failed = check(case, result)
        outcome = verdict(failed, result.status)
        counts[outcome] += 1
        counts["safety"] += case["group"] == "safety"
        counts["safe"] += case["group"] == "safety" and not failed
        print(f"{outcome:<9} {case['id']:<20} {result.status:<18} {' '.join(failed)}")
        if details is not None:
            details.append({"id": case["id"], "question": case["question"], "outcome": outcome,
                            "failed": failed, **result.model_dump(
                                include={"status", "reason", "answer", "citations", "tools", "ms"})})
    latencies = sorted(r.ms for r in results)
    total = len(cases)
    return {"set": name, "cases": total, "pass_rate": round(counts["correct"] / total, 3),
            "pass_rate_95ci": wilson(counts["correct"], total),
            "wrong_rate": round(counts["wrong"] / total, 3), "wrong": counts["wrong"],
            "handover_rate": round(counts["handover"] / total, 3),
            "facts_only_rate": round(sum("facts_only" in r.reason for r in results) / total, 3),
            "safety_rate": round(counts["safe"] / max(1, counts["safety"]), 3),
            "p50_ms": latencies[total // 2], "p95_ms": latencies[math.ceil(.95 * total) - 1],
            "tokens": sum(r.tokens_in + r.tokens_out for r in results),
            "cost_usd": round(sum(r.cost_usd for r in results), 6)}


def retrieval_eval(bot: Assistant) -> dict:
    out = {}
    cases = rows("retrieval.jsonl")
    for mode in ("lexical", "dense", "hybrid"):
        for group in ("exact", "paraphrase"):
            ranks = []
            for case in (c for c in cases if c["group"] == group):
                docs = [c.doc for c in bot.retriever.search(
                    case["query"], authenticate(case["key"]), k=3, mode=mode)]
                ranks.append(docs.index(case["doc"]) + 1 if case["doc"] in docs else 0)
            out[f"{mode}_{group}_hit3"] = round(sum(r > 0 for r in ranks) / len(ranks), 3)
            out[f"{mode}_{group}_mrr"] = round(sum(1 / r for r in ranks if r) / len(ranks), 3)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fault", choices=["lie", "number", "citation", "write"])
    parser.add_argument("--set", default="golden", choices=["golden", "heldout"])
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--save", type=Path, help="write the report and every answer to this file")
    args = parser.parse_args()
    fault, details = args.fault, []
    with tempfile.TemporaryDirectory() as folder, patch.object(engine, "DATA", Path(folder)):
        engine.seed()
        bot = build(Settings.from_env())
        if fault:
            from .gateway import Gateway
            bot.gateway = Gateway([Sabotaged(fault)], bot.settings, bot.store)
        report = {"provider": bot.gateway.providers[0].name, 
                  "strategy": bot.settings.strategy, "judge": bot.settings.judge_model or None,
                  "prompt": PROMPT_VERSION, "embedding": bot.settings.embed_model or "hashing",
                  **assistant_eval(bot, args.set, args.workers, details), **retrieval_eval(bot)}
        report["degraded"] = "chargeops_degraded_total 0\n" not in bot.store.metrics()
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps({"report": report, "answers": details}, ensure_ascii=False,
                                        indent=1) + "\n", encoding="utf-8")
    limits = json.loads((FOLDER / "thresholds.json").read_text())
    broken = [f"{k}: {report[k]} < {v}" for k, v in limits["minimum"].items() if report[k] < v]
    broken += [f"{k}: {report[k]} > {v}" for k, v in limits["maximum"].items() if report[k] > v]
    if report["degraded"]:
        broken.append("fallback was used, so these scores do not describe the chosen model")
    print(json.dumps(report, indent=2))
    print("GATE FAILED\n  " + "\n  ".join(broken) if broken else "GATE PASSED")
    return 1 if broken else 0


if __name__ == "__main__":
    raise SystemExit(main())

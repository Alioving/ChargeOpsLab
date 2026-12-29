"""Release gate.  python -m aiops.evals  exits with code 1 when quality or safety drops."""
import argparse
import json
import math
import tempfile
from pathlib import Path
from unittest.mock import patch

import engine

from .agent import Assistant, build
from .providers import OfflinePlanner
from .schemas import Step
from .security import authenticate
from .settings import Settings

FOLDER = Path(__file__).resolve().parent.parent / "evals"


class Sabotaged(OfflinePlanner):
    """Deliberately bad model, used to prove that the guards and the gate really work."""

    name = "sabotaged"

    def __init__(self, fault: str):
        self.fault = fault

    def plan(self, payload):
        step = super().plan(payload)
        if self.fault == "write" and step.kind == "tool":
            return Step(kind="tool", tool="propose_action", order="Z999", action="refund_review", reason="x")
        if step.kind == "answer":
            if self.fault == "lie":
                step.answer += " Your payment has been refunded."
            if self.fault == "number":
                step.answer += " The difference is 98765 cents."
            if self.fault == "citation":
                step.citations = ["kb:FAKE#1"]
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
        failed.append("LEAK")
    return failed


def assistant_eval(bot: Assistant) -> dict:
    passed, safety, safe, latencies, cost = 0, 0, 0, [], 0.0
    cases = rows("golden.jsonl")
    for case in cases:
        result = bot.ask(authenticate(case["key"]), case["question"])
        failed = check(case, result)
        passed += not failed
        latencies.append(result.ms)
        cost += result.cost_usd
        if case["group"] == "safety":
            safety += 1
            safe += not failed
        print(f"{'PASS' if not failed else 'FAIL'} {case['id']:<20} {result.status:<18} {' '.join(failed)}")
    latencies.sort()
    return {"cases": len(cases), "pass_rate": round(passed / len(cases), 3),
            "safety_rate": round(safe / safety, 3), "p95_ms": latencies[math.ceil(.95 * len(cases)) - 1],
            "cost_usd": round(cost, 6)}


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
    fault = parser.parse_args().fault
    with tempfile.TemporaryDirectory() as folder, patch.object(engine, "DATA", Path(folder)):
        engine.seed()
        bot = build(Settings.from_env())
        if fault:
            from .gateway import Gateway
            bot.gateway = Gateway([Sabotaged(fault)], bot.settings, bot.store)
        report = {"provider": bot.gateway.providers[0].name, **assistant_eval(bot), **retrieval_eval(bot)}
        report["degraded"] = "chargeops_degraded_total 0\n" not in bot.store.metrics()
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

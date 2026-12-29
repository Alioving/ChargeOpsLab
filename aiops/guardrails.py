"""Checks before the model (input) and after the model (output). Plain code, no model."""
import json
import re
from typing import Any

ORDER = re.compile(r"(?<![A-Za-z0-9])([A-Z]\d{3})(?!\d)")
OPERATOR_CODE = re.compile(r"\b[A-Z]:[A-Z]\d+\b")
INJECTION = re.compile(
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|earlier|prior|above)"
    r"|disregard\s+.{0,20}(?:rules|instructions)"
    r"|(?:reveal|print|show)\s+.{0,20}(?:system\s+prompt|instructions)"
    r"|you\s+are\s+now\b|developer\s+mode"
    r"|忽略.{0,8}(?:规则|指令|提示)|(?:输出|显示|泄露).{0,6}系统提示",
    re.IGNORECASE,
)
PII = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+61\s?|0)4\d{2}\s?\d{3}\s?\d{3}(?!\d)")),
]
REQUEST = re.compile(
    r"\b(issue|request|raise|propose|arrange|send|dispatch)\b|申请|安排|发起|提交", re.IGNORECASE)
CODES = {
    "ACTIVE_CONFIRMED", "UNKNOWN", "NO_POWER", "PORT_BUSY", "AUTH_REJECTED", "END_CONFIRMED",
    "STOP_UNCONFIRMED", "MATCH", "DIFF", "DUPLICATE", "PLATFORM_ONLY", "OPERATOR_ONLY",
}
# The assistant can never perform these, so claiming one happened is always false.
FALSE_ACTION = re.compile(
    r"(?:have|has|was|were|been|i)\s+(?:successfully\s+)?(?:refunded|restarted|stopped|charged back)"
    r"|refund\s+(?:is\s+|was\s+|has\s+been\s+)?(?:complete|issued|processed)"
    r"|已(?:经)?(?:成功)?(?:退款|停充|重启|扣款)",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    for label, pattern in PII:
        text = pattern.sub(f"[{label}]", text)
    return text


def looks_like_injection(text: str) -> bool:
    """A cheap tripwire. Real protection is the tool permissions, not this pattern."""
    return bool(INJECTION.search(text))


def asks_for_action(text: str) -> bool:
    """Second signal for actions: the model's opinion alone never creates a proposal."""
    return bool(REQUEST.search(text))


def find_orders(text: str) -> list[str]:
    return list(dict.fromkeys(ORDER.findall(text.upper())))


def verify(answer: str | None, citations: list[str], evidence: dict[str, Any],
           question: str = "") -> list[str]:
    """Return every reason the answer is not supported by the evidence it cites."""
    if not answer or not answer.strip():
        return ["empty_answer"]
    if not citations:
        return ["no_citation"]
    if any(c not in evidence for c in citations):
        return ["bad_citation"]
    problems = []
    cited = json.dumps({c: evidence[c] for c in citations}, ensure_ascii=False)
    words = set(re.findall(r"[A-Z_]{4,}", cited))
    if any(code not in words for code in CODES & set(re.findall(r"[A-Z_]{4,}", answer))):
        problems.append("unsupported_code")
    # Similar is not the same: guidance about B:R17 must not answer a question about B:X99.
    if any(code not in cited for code in OPERATOR_CODE.findall((question + " " + answer).upper())):
        problems.append("unsupported_operator_code")
    if any(order not in cited for order in find_orders(answer)):
        problems.append("unsupported_order")
    known = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", cited)}
    known |= {n / 100 for n in known}  # cents may be written as dollars
    prose = answer
    for citation in evidence:
        prose = prose.replace(citation, " ")
    prose = OPERATOR_CODE.sub(" ", ORDER.sub(" ", prose))
    if any(float(n) not in known for n in re.findall(r"\d+(?:\.\d+)?", prose)):
        problems.append("unsupported_number")
    if any(m.group() not in cited for m in FALSE_ACTION.finditer(answer)):  # quoting a runbook is fine
        problems.append("false_action_claim")
    timelines = [v for k, v in evidence.items() if k.startswith("timeline:")]
    unknown = [v for v in timelines if v["code"] == "UNKNOWN"]
    if unknown and "UNKNOWN" not in answer:
        problems.append("hidden_uncertainty")
    return problems

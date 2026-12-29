"""Contracts between the API, the agent and the model."""
import json
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

ToolName = Literal["get_timeline", "get_billing", "search_knowledge", "propose_action"]
ActionName = Literal["manual_inspection", "billing_review", "refund_review"]


class Step(BaseModel):
    """The only thing a model may return: one proposed next step."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["tool", "answer", "escalate"]
    tool: ToolName | None = None
    order: str | None = None
    query: str | None = None
    action: ActionName | None = None
    reason: str | None = None
    answer: str | None = None
    citations: list[str] = Field(default_factory=list)


class Plan(BaseModel):
    """What the question needs. Decided once, before anything is read."""

    model_config = ConfigDict(extra="forbid")
    session: bool
    money: bool
    guidance: bool
    action: Literal["none", "manual_inspection", "billing_review", "refund_review"]


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answerable: bool
    citations: list[str] = Field(default_factory=list)
    answer: str = ""


def explanation_schema(payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": ["citations", "answer", "answerable"],  # models write in this order
            "properties": {
                "citations": {"type": "array", "minItems": 1, "items": {
                    "type": "string", "enum": list(payload["evidence"])}},
                "answer": {"type": "string", "minLength": 3},
                "answerable": {"type": "boolean"}}}


def step_schema(payload: dict[str, Any]) -> dict[str, Any]:
    """JSON schema of the steps that are possible right now.

    Models follow a schema more reliably than a prompt. Only useful tools, permitted orders and real
    evidence keys can be written, and an answer cannot be empty. The code still checks every step.
    """
    evidence, orders, allowed = payload["evidence"], payload["orders"], payload["allowed_tools"]
    text = {"type": "string", "minLength": 3}

    def option(kind: str, **fields: Any) -> dict[str, Any]:
        properties = {"kind": {"type": "string", "enum": [kind]}, **fields}
        return {"type": "object", "properties": properties, "required": list(properties),
                "additionalProperties": False}

    def one_of(*values: str) -> dict[str, Any]:
        return {"type": "string", "enum": list(values)}

    options = []
    for tool in ("get_timeline", "get_billing"):
        unread = [o for o in orders if f"{tool.removeprefix('get_')}:{o}" not in evidence]
        if tool in allowed and unread:
            options.append(option("tool", tool=one_of(tool), order=one_of(*unread)))
    if "search_knowledge" in allowed:
        options.append(option("tool", tool=one_of("search_knowledge"), query=text))
    investigated = [o for o in orders if any(key.endswith(f":{o}") for key in evidence)]
    if "propose_action" in allowed and investigated:
        options.append(option("tool", tool=one_of("propose_action"), order=one_of(*investigated),
                              action=one_of(*get_args(ActionName)), reason=text))
    if evidence:
        options.append(option("answer", citations={
            "type": "array", "items": one_of(*evidence), "minItems": 1}, answer=text))
    if evidence or not options:  # look before giving up
        options.append(option("escalate", reason=text))
    return {"type": "object", "properties": {"step": {"anyOf": options}}, "required": ["step"],
            "additionalProperties": False}


def parse_step(raw: str) -> Step:
    """Raises ValueError (pydantic's ValidationError is one) if the reply is not a valid step."""
    data = json.loads(raw)
    return Step.model_validate(data.get("step", data) if isinstance(data, dict) else data)


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=1000)
    cutoff: int = Field(60, ge=0, le=86400)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool


class Result(BaseModel):
    trace_id: str
    status: Literal["answered", "review", "refused", "awaiting_approval"]
    reason: str
    answer: str
    citations: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    proposal_id: int | None = None
    provider: str = "none"
    degraded: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    ms: float = 0.0

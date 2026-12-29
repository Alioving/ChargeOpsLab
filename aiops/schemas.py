"""Contracts between the API, the agent and the model."""
from typing import Any, Literal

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

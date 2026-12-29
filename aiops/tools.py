"""Everything the assistant can do. Permission is checked here, on every call."""
from typing import Any

import engine

from .retrieval import Retriever
from .security import Principal


class ToolError(Exception):
    """The proposed call is not allowed or not valid."""


class ToolBox:
    def __init__(self, who: Principal, retriever: Retriever, cutoff: int = 60, day: str = engine.DEMO):
        self.who, self.retriever, self.cutoff, self.day = who, retriever, cutoff, day

    def _check(self, tool: str, order: str | None = None) -> None:
        if tool not in self.who.tools:
            raise ToolError("tool_not_permitted")
        if order is not None and not self.who.may_access(order):
            raise ToolError("order_not_permitted")

    def get_timeline(self, order: str) -> dict[str, Any]:
        self._check("get_timeline", order)
        if order not in engine.EVENTS:
            return {f"timeline:{order}": {
                "code": "UNKNOWN", "reason": "没有事件记录 No events recorded",
                "next": "只读查询运营商会话 Query the operator session", "facts": []}}
        report = engine.diagnose(order, self.cutoff)
        return {f"timeline:{order}": {
            "code": report["code"], "reason": report["reason"], "next": report["next"],
            "facts": [f"{x['fact']} at {x['event_s']}s, seen {x['observed_s']}s"
                      for x in report["evidence"]]}}

    def get_billing(self, order: str) -> dict[str, Any]:
        self._check("get_billing", order)
        report = engine.reconcile(self.day)
        rows = {row["order"]: row for row in report.get("rows", [])}
        if order not in rows:
            return {f"billing:{order}": {"status": "NOT_FOUND" if rows else report["status"],
                                         "delta_cents": None, "next": "人工核对 Check manually"}}
        row = rows[order]

        def lines(side: str) -> list[dict[str, int]]:
            return [dict(zip(engine.HEADER[3:], line), net_cents=engine.net(line)) for line in row[side]]
        return {f"billing:{order}": {
            "status": row["status"], "delta_cents": row["delta_cents"], "fields": row["fields"],
            "platform": lines("platform"), "operator": lines("operator"), "next": row["next"]}}

    def search_knowledge(self, query: str) -> dict[str, Any]:
        self._check("search_knowledge")
        return {c.id: {"text": c.text} for c in self.retriever.search(query, self.who)}

"""Audit log, trace spans and approvals in SQLite. Swap for PostgreSQL in production."""
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

import engine

from .schemas import Result
from .security import Principal

SCHEMA = """
CREATE TABLE IF NOT EXISTS audits(
  trace_id TEXT PRIMARY KEY, at TEXT, user TEXT, role TEXT, question TEXT, status TEXT,
  reason TEXT, answer TEXT, citations TEXT, provider TEXT, degraded INTEGER,
  tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, ms REAL, versions TEXT);
CREATE TABLE IF NOT EXISTS spans(trace_id TEXT, seq INTEGER, name TEXT, ms REAL, attributes TEXT);
CREATE TABLE IF NOT EXISTS spend(day TEXT, usd REAL);
CREATE TABLE IF NOT EXISTS proposals(
  id INTEGER PRIMARY KEY, trace_id TEXT, order_id TEXT, action TEXT, reason TEXT,
  requested_by TEXT, status TEXT DEFAULT 'pending', decided_by TEXT, decided_at TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        engine.DATA.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(engine.DATA / "aiops.db", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.executescript(SCHEMA)
            with db:
                yield db
        finally:
            db.close()

    def save(self, who: Principal, question: str, r: Result, spans: list[dict],
             versions: dict[str, str]) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO audits VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                r.trace_id, now(), who.user, who.role, question, r.status, r.reason, r.answer,
                json.dumps(r.citations), r.provider, r.degraded, r.tokens_in, r.tokens_out,
                r.cost_usd, r.ms, json.dumps(versions)))
            db.executemany("INSERT INTO spans VALUES (?,?,?,?,?)", [
                (r.trace_id, i, s["name"], s["ms"], json.dumps(s["attributes"], ensure_ascii=False))
                for i, s in enumerate(spans)])

    def trace(self, trace_id: str, who: Principal) -> dict[str, Any] | None:
        with self.connect() as db:
            audit = db.execute("SELECT * FROM audits WHERE trace_id=?", (trace_id,)).fetchone()
            if not audit or (audit["user"] != who.user and who.role != "lead"):
                return None
            spans = db.execute("SELECT name,ms,attributes FROM spans WHERE trace_id=? ORDER BY seq",
                               (trace_id,)).fetchall()
        return {**dict(audit), "spans": [
            {"name": s["name"], "ms": s["ms"], "attributes": json.loads(s["attributes"])}
            for s in spans]}

    # --- spend -----------------------------------------------------------------
    def add_spend(self, usd: float) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO spend VALUES (?,?)", (now()[:10], usd))

    def spent_today(self) -> float:
        with self.connect() as db:
            return db.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE day=?",
                              (now()[:10],)).fetchone()[0]

    # --- approvals ---------------------------------------------------------------
    def propose(self, trace_id: str, order: str, action: str, reason: str, user: str) -> int:
        with self.connect() as db:
            return db.execute(
                "INSERT INTO proposals(trace_id,order_id,action,reason,requested_by) "
                "VALUES (?,?,?,?,?)", (trace_id, order, action, reason, user)).lastrowid

    def proposals(self, who: Principal) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM proposals ORDER BY id DESC LIMIT 200").fetchall()
        return [dict(r) for r in rows if who.may_access(r["order_id"])
                and (who.role == "lead" or r["requested_by"] == who.user)]

    def decide(self, proposal_id: int, who: Principal, approve: bool) -> str:
        """The WHERE clause makes the decision atomic, so two leads cannot both decide."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
            if not row or not who.may_access(row["order_id"]):
                return "not_found"
            if who.role != "lead" or row["requested_by"] == who.user:
                return "forbidden"
            changed = db.execute(
                "UPDATE proposals SET status=?,decided_by=?,decided_at=? "
                "WHERE id=? AND status='pending'",
                ("approved" if approve else "rejected", who.user, now(), proposal_id)).rowcount
            return ("approved" if approve else "rejected") if changed else "conflict"

    def metrics(self) -> str:
        """Prometheus text format."""
        with self.connect() as db:
            rows = db.execute("SELECT status,COUNT(*) n FROM audits GROUP BY status").fetchall()
            t = db.execute("SELECT COUNT(*) n,COALESCE(SUM(ms),0) ms,COALESCE(SUM(tokens_in),0) i,"
                           "COALESCE(SUM(tokens_out),0) o,COALESCE(SUM(degraded),0) d "
                           "FROM audits").fetchone()
            usd = db.execute("SELECT COALESCE(SUM(usd),0) FROM spend").fetchone()[0]
        lines = ["# TYPE chargeops_requests_total counter"]
        lines += [f'chargeops_requests_total{{status="{r["status"]}"}} {r["n"]}' for r in rows]
        for name, value in [("latency_ms_sum", t["ms"]), ("latency_ms_count", t["n"]),
                            ("input_tokens_total", t["i"]), ("output_tokens_total", t["o"]),
                            ("degraded_total", t["d"]), ("cost_usd_total", usd)]:
            lines += [f"# TYPE chargeops_{name} counter", f"chargeops_{name} {value}"]
        return "\n".join(lines) + "\n"

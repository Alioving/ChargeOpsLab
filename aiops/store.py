"""Audit log, trace spans, spending and approvals.

SQLite by default. Set DATABASE_URL to use PostgreSQL, which several servers can share.
"""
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
  trace_id TEXT PRIMARY KEY, at TEXT, actor TEXT, role TEXT, question TEXT, status TEXT,
  reason TEXT, answer TEXT, citations TEXT, provider TEXT, degraded INTEGER,
  tokens_in INTEGER, tokens_out INTEGER, cost_usd {float}, ms {float}, versions TEXT);
CREATE TABLE IF NOT EXISTS spans(trace_id TEXT, seq INTEGER, name TEXT, ms {float}, attributes TEXT);
CREATE INDEX IF NOT EXISTS spans_trace ON spans(trace_id);
CREATE TABLE IF NOT EXISTS spend(id {serial}, day TEXT, usd {float});
CREATE INDEX IF NOT EXISTS spend_day ON spend(day);
CREATE TABLE IF NOT EXISTS proposals(
  id {serial}, trace_id TEXT, order_id TEXT, action TEXT, reason TEXT,
  requested_by TEXT, status TEXT DEFAULT 'pending', decided_by TEXT, decided_at TEXT);
"""
SPEND_LOCK, SCHEMA_LOCK = 710001, 710002  # any fixed numbers, shared by all servers


LAYOUT = 2  # raise this and extend upgrade() whenever a SQLite table changes


def upgrade(db: sqlite3.Connection) -> None:
    """Bring a database file from an older version up to date, keeping its records."""
    if db.execute("PRAGMA user_version").fetchone()[0] >= LAYOUT:
        return
    db.execute("BEGIN IMMEDIATE")  # only one process upgrades; the others wait, then look again
    with db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= LAYOUT:
            return

        def columns(table: str) -> set[str]:
            return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}

        if "user" in columns("audits"):
            db.execute("ALTER TABLE audits RENAME COLUMN user TO actor")
        if columns("spend") == {"day", "usd"}:
            db.execute("ALTER TABLE spend RENAME TO spend_old")
            db.execute("CREATE TABLE spend(id INTEGER PRIMARY KEY, day TEXT, usd REAL)")
            db.execute("INSERT INTO spend(day,usd) SELECT day,usd FROM spend_old")
            db.execute("DROP TABLE spend_old")
        db.execute(f"PRAGMA user_version={LAYOUT}")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    """SQLite. Good for one server and for tests."""

    @contextmanager
    def connect(self, exclusive: bool = False) -> Iterator[Any]:
        """One transaction: commit on success, roll back on error."""
        engine.DATA.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(engine.DATA / "aiops.db", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            upgrade(db)
            db.executescript(SCHEMA.format(float="REAL", serial="INTEGER PRIMARY KEY"))
            if exclusive:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def save(self, who: Principal, question: str, r: Result, spans: list[dict],
             versions: dict[str, str]) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO audits VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                r.trace_id, now(), who.user, who.role, question, r.status, r.reason, r.answer,
                json.dumps(r.citations), r.provider, int(r.degraded), r.tokens_in, r.tokens_out,
                r.cost_usd, r.ms, json.dumps(versions)))
            for i, s in enumerate(spans):
                db.execute("INSERT INTO spans VALUES (?,?,?,?,?)", (
                    r.trace_id, i, s["name"], s["ms"], json.dumps(s["attributes"], ensure_ascii=False)))

    def trace(self, trace_id: str, who: Principal) -> dict[str, Any] | None:
        with self.connect() as db:
            audit = db.execute("SELECT * FROM audits WHERE trace_id=?", (trace_id,)).fetchone()
            if not audit or (audit["actor"] != who.user and who.role != "lead"):
                return None
            spans = db.execute("SELECT name,ms,attributes FROM spans WHERE trace_id=? ORDER BY seq",
                               (trace_id,)).fetchall()
        return {**dict(audit), "spans": [
            {"name": s["name"], "ms": s["ms"], "attributes": json.loads(s["attributes"])}
            for s in spans]}

    # --- spending ----------------------------------------------------------------
    def reserve(self, usd: float, limit: float) -> int | None:
        """Hold the largest possible cost BEFORE calling, so parallel calls cannot overspend."""
        with self.connect(exclusive=True) as db:
            spent = db.execute("SELECT COALESCE(SUM(usd),0) AS usd FROM spend WHERE day=?",
                               (now()[:10],)).fetchone()["usd"]
            if spent + usd > limit:
                return None
            return db.execute("INSERT INTO spend(day,usd) VALUES (?,?) RETURNING id",
                              (now()[:10], usd)).fetchone()["id"]

    def settle(self, reservation: int, usd: float) -> None:
        """Replace the held amount with the real cost."""
        with self.connect() as db:
            db.execute("UPDATE spend SET usd=? WHERE id=?", (usd, reservation))

    # --- approvals ---------------------------------------------------------------
    def propose(self, trace_id: str, order: str, action: str, reason: str, user: str) -> int:
        with self.connect() as db:
            return db.execute(
                "INSERT INTO proposals(trace_id,order_id,action,reason,requested_by) "
                "VALUES (?,?,?,?,?) RETURNING id",
                (trace_id, order, action, reason, user)).fetchone()["id"]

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
            rows = db.execute("SELECT status,COUNT(*) AS n FROM audits GROUP BY status").fetchall()
            t = db.execute("SELECT COUNT(*) AS n,COALESCE(SUM(ms),0) AS ms,"
                           "COALESCE(SUM(tokens_in),0) AS i,COALESCE(SUM(tokens_out),0) AS o,"
                           "COALESCE(SUM(degraded),0) AS d FROM audits").fetchone()
            usd = db.execute("SELECT COALESCE(SUM(usd),0) AS usd FROM spend").fetchone()["usd"]
        lines = ["# TYPE chargeops_requests_total counter"]
        lines += [f'chargeops_requests_total{{status="{r["status"]}"}} {r["n"]}' for r in rows]
        for name, value in [("latency_ms_sum", t["ms"]), ("latency_ms_count", t["n"]),
                            ("input_tokens_total", t["i"]), ("output_tokens_total", t["o"]),
                            ("degraded_total", t["d"]), ("cost_usd_total", usd)]:
            lines += [f"# TYPE chargeops_{name} counter", f"chargeops_{name} {value}"]
        return "\n".join(lines) + "\n"


class _Postgres:
    """Lets the SQL above use '?' with both databases."""

    def __init__(self, connection: Any):
        self.connection = connection

    def execute(self, sql: str, values: tuple = ()) -> Any:
        return self.connection.execute(sql.replace("?", "%s"), values)


class PostgresStore(Store):
    def __init__(self, url: str, size: int = 10):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        self.pool = ConnectionPool(url, min_size=1, max_size=size, open=True,
                                   kwargs={"row_factory": dict_row})
        with self.pool.connection() as db:  # two servers may start at the same moment
            db.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
            db.execute(SCHEMA.format(float="DOUBLE PRECISION", serial="BIGSERIAL PRIMARY KEY"))

    @contextmanager
    def connect(self, exclusive: bool = False) -> Iterator[Any]:
        with self.pool.connection() as db:
            if exclusive:
                db.execute("SELECT pg_advisory_xact_lock(%s)", (SPEND_LOCK,))
            yield _Postgres(db)


def open_store(url: str = "") -> Store:
    return PostgresStore(url) if url else Store()

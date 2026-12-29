"""The storage, approval and search tests again, on a real PostgreSQL.

Skipped unless TEST_DATABASE_URL is set. Its data is deleted, so never use a real database.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from aiops.retrieval import PgRetriever, Retriever
from aiops.store import PostgresStore

from . import test_aiops as base

URL = os.environ.get("TEST_DATABASE_URL", "")


@unittest.skipUnless(URL, "set TEST_DATABASE_URL")
class Postgres:
    def setUp(self):
        self.pg = PostgresStore(URL)
        self.addCleanup(self.pg.pool.close)
        with self.pg.pool.connection() as db:
            db.execute("TRUNCATE audits, spans, spend, proposals RESTART IDENTITY")
        super().setUp()
        self.store = self.pg


class PgApiTests(Postgres, base.ApiTests):
    pass


class PgGatewayTests(Postgres, base.GatewayTests):
    pass


class PgAgentTests(Postgres, base.AgentTests):
    pass


class PgPlanTests(Postgres, base.PlanTests):
    pass


class PgServersTests(Postgres, base.Base):
    def test_two_servers_share_one_budget_and_one_decision(self):
        other = PostgresStore(URL)
        self.addCleanup(other.pool.close)
        servers = [self.pg, other] * 15
        number = self.pg.propose("t", "A105", "refund_review", "x", "fiona")
        with ThreadPoolExecutor(12) as pool:
            held = list(pool.map(lambda s: s.reserve(1.0, limit=7), servers))
            decided = list(pool.map(lambda s: s.decide(number, base.LEAD, True), servers))
        self.assertEqual(sum(h is not None for h in held), 7)
        self.assertEqual(decided.count("approved"), 1)

    def test_search_matches_memory_and_respects_permissions(self):
        memory, stored = Retriever(), PgRetriever(self.pg.pool, "hashing")
        for who in (base.OPS_A, base.OPS_B, base.FINANCE, base.LEAD):
            for query in ("token denied B:R17", "payment ledger", "回调积压", "zero power"):
                with self.subTest(who=who.user, query=query):
                    self.assertEqual(stored.dense(query, [], who),
                                     memory.dense(query, memory.visible(who), who))

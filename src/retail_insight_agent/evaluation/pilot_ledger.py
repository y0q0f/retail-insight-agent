"""Persist conservative spend reservations across Pilot processes."""

import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal

from ..query.models import ErrorCategory, QueryIssue

MAX_REQUESTS = 80
MAX_TOKENS = 300_000
MAX_USD = Decimal(2)


class PilotLedger:
    def __init__(self, path, *, max_requests, max_tokens, max_usd, scope):
        if not (
            1 <= max_requests <= MAX_REQUESTS
            and 1 <= max_tokens <= MAX_TOKENS
            and max_usd.is_finite()
            and 0 < max_usd <= MAX_USD
        ):
            raise ValueError("Pilot authorization exceeds the hard limits")
        self.path = path
        self.limits = max_requests, max_tokens, max_usd
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS approved (scope TEXT, cap TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls "
                "(tokens INTEGER, usd TEXT, complete INTEGER DEFAULT 0)"
            )
            signature = (scope, f"{max_requests}/{max_tokens}/{max_usd.normalize()}")
            row = db.execute("SELECT scope, cap FROM approved").fetchone()
            if row is None:
                db.execute("INSERT INTO approved VALUES (?, ?)", signature)
            elif row != signature:
                raise ValueError("Pilot authorization differs from the existing ledger")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def reserve(self, tokens, usd):
        requests_cap, token_cap, cost_cap = self.limits
        with self._transaction() as db:
            rows = db.execute("SELECT tokens, usd, complete FROM calls").fetchall()
            if (
                any(not complete for _, _, complete in rows)
                or len(rows) >= requests_cap
                or sum(count for count, _, _ in rows) + tokens > token_cap
                or sum(Decimal(cost) for _, cost, _ in rows) + usd > cost_cap
            ):
                raise QueryIssue(
                    ErrorCategory.QUOTA_ERROR,
                    "Shared pilot limit reached or a prior request has unverified usage.",
                )
            return db.execute(
                "INSERT INTO calls (tokens, usd) VALUES (?, ?)", (tokens, str(usd))
            ).lastrowid

    def complete(self, reservation, *, tokens=None, usd=None):
        with self._transaction() as db:
            if tokens is None and usd is None:
                db.execute("UPDATE calls SET complete=1 WHERE rowid=?", (reservation,))
                return
            held = db.execute(
                "SELECT tokens, usd FROM calls WHERE rowid=? AND complete=0",
                (reservation,),
            ).fetchone()
            if (
                held is None
                or not 0 <= tokens <= held[0]
                or not 0 <= usd <= Decimal(held[1])
            ):
                raise QueryIssue(
                    ErrorCategory.QUOTA_ERROR, "Unverified reservation reconciliation."
                )
            db.execute(
                "UPDATE calls SET tokens=?, usd=?, complete=1 WHERE rowid=?",
                (tokens, str(usd), reservation),
            )

    def totals(self):
        with self._transaction() as db:
            rows = db.execute("SELECT tokens, usd, complete FROM calls").fetchall()
        return (
            len(rows),
            sum(row[0] for row in rows),
            sum((Decimal(row[1]) for row in rows), Decimal(0)),
            any(not row[2] for row in rows),
        )

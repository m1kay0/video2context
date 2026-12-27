"""Durable admission ledger. Unreconciled jobs retain their estimated charge."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import os
from pathlib import Path
import sqlite3


class BudgetError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class Budget:
    def __init__(self, path, *, daily=None, monthly=None, rate=None, clock=lambda: datetime.now(timezone.utc)):
        self.path = Path(path)
        self.clock = clock
        self.daily, self.monthly, self.rate = daily, monthly, rate
        existed = self.path.exists()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(reservations)")}
            if existed and not {"billed_ms", "dispatch_started"} <= columns:
                with closing(sqlite3.connect(str(self.path) + ".pre-budget.bak")) as backup:
                    db.backup(backup)
            db.execute("""CREATE TABLE IF NOT EXISTS reservations (
                job TEXT PRIMARY KEY, day TEXT NOT NULL, estimate INTEGER NOT NULL,
                cost_reserved_micro INTEGER NOT NULL, cost_actual_micro INTEGER,
                state TEXT NOT NULL, rate INTEGER NOT NULL, billed_ms INTEGER,
                dispatch_started INTEGER NOT NULL DEFAULT 0
            )""")
            db.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in db.execute("PRAGMA table_info(reservations)")}
            if "billed_ms" not in columns:
                db.execute("ALTER TABLE reservations ADD COLUMN billed_ms INTEGER")
                db.execute("""UPDATE reservations SET billed_ms=(cost_actual_micro * 1000)/rate
                    WHERE cost_actual_micro IS NOT NULL""")
            if "dispatch_started" not in columns:
                db.execute("ALTER TABLE reservations ADD COLUMN dispatch_started INTEGER NOT NULL DEFAULT 1")
            if db.execute("PRAGMA user_version").fetchone()[0] < 2:
                db.execute("PRAGMA user_version=2")

    @classmethod
    def from_env(cls, path):
        def positive(name):
            value = os.getenv(name, "")
            return int(value) if value.isascii() and value.isdecimal() and len(value) <= 12 and int(value) else None
        return cls(path, daily=positive("V2C_DAILY_MICRO"),
                   monthly=positive("V2C_MONTHLY_MICRO"), rate=positive("V2C_MICRO_PER_SECOND"))

    def reserve(self, job, seconds):
        if not self.daily or not self.monthly:
            raise BudgetError("budget_not_configured")
        if not self.rate:
            raise BudgetError("price_unknown")
        estimate = seconds * self.rate
        day = self.clock().date().isoformat()
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for prefix, limit in ((day, self.daily), (day[:7], self.monthly)):
                if len(prefix) == 10 and db.execute(
                    "SELECT 1 FROM reservations WHERE day=? AND cost_actual_micro>estimate", (day,)
                ).fetchone():
                    raise BudgetError("budget_overrun")
                used = db.execute("""SELECT COALESCE(SUM(COALESCE(cost_actual_micro, estimate)),0)
                    FROM reservations WHERE day LIKE ?""", (prefix + "%",)).fetchone()[0]
                if used + estimate > limit:
                    raise BudgetError("budget_exceeded")
            db.execute("INSERT INTO reservations (job, day, estimate, cost_reserved_micro, state, rate) VALUES (?, ?, ?, ?, 'reserved', ?)",
                       (job, day, estimate, estimate, self.rate))

    def mark_dispatch(self, job):
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            changed = db.execute("""UPDATE reservations SET dispatch_started=1
                WHERE job=? AND state='reserved' AND dispatch_started=0""", (job,)).rowcount
            return changed == 1

    def outstanding(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            return db.execute(
                "SELECT job, dispatch_started FROM reservations WHERE state='reserved'").fetchall()

    def metrics(self, job):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM reservations WHERE job=?", (job,)).fetchone()
        if row is None:
            return {}
        actual = row["cost_actual_micro"]
        return {
            "cost_reserved_micro": row["cost_reserved_micro"],
            "cost_estimated_micro": row["estimate"],
            "cost_actual_micro": actual,
            "billed_seconds": row["billed_ms"] / 1000 if row["billed_ms"] is not None else None,
            "cost_variance_micro": actual - row["estimate"] if actual is not None else None,
            "billing_state": row["state"],
        }

    def settle(self, job, billed_seconds=None, *, correction=False):
        millis = None
        if type(billed_seconds) in (int, float) and 0 <= billed_seconds <= 86400:
            millis = int((Decimal(str(billed_seconds)) * 1000).to_integral_value(rounding=ROUND_CEILING))
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            changed = db.execute("""UPDATE reservations SET cost_reserved_micro=0,
                cost_actual_micro=(?*rate+999)/1000, billed_ms=?, state=?
                WHERE job=? AND (state='reserved' OR (? IS NOT NULL AND (cost_actual_micro IS NULL OR (? AND billed_ms IS NOT ?))))""",
                       (millis, millis, "estimated" if millis is None else "reconciled", job, millis, correction, millis)).rowcount
            return bool(changed)

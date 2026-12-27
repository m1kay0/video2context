from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import multiprocessing
import tempfile
from threading import Barrier
import unittest

from budget import Budget, BudgetError


class BudgetTest(unittest.TestCase):
    def test_migration_concurrent_admission_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE legacy (id INTEGER)")
                db.execute("INSERT INTO legacy VALUES (42)")
                db.execute("PRAGMA user_version=1")
            ledger = Budget(path, daily=10, monthly=15, rate=1)
            self.assertTrue(path.with_suffix(".sqlite.pre-budget.bak").is_file())
            Budget(path)
            barrier = Barrier(2)
            def reserve(job):
                if job in {"a", "b"}:
                    barrier.wait(timeout=5)
                try:
                    ledger.reserve(job, 10)
                    return job
                except BudgetError as exc:
                    self.assertEqual(exc.code, "budget_exceeded")
                    return None
            with ThreadPoolExecutor(max_workers=2) as pool:
                accepted = [job for job in pool.map(reserve, ("a", "b")) if job]
            self.assertEqual(len(accepted), 1)
            ledger.settle(accepted[0])
            self.assertIsNone(reserve("c"))
            ledger.settle(accepted[0], 0)
            self.assertEqual(reserve("d"), "d")
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT id FROM legacy").fetchone()[0], 42)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            with closing(sqlite3.connect(path.with_suffix(".sqlite.pre-budget.bak"))) as backup:
                self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 1)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT SUM(cost_reserved_micro) FROM reservations").fetchone()[0], 10)

    def test_overrun_blocks_today_and_counts_against_month(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = datetime(2026, 12, 30, tzinfo=timezone.utc)
            ledger = Budget(Path(tmp)/"budget.sqlite", daily=10, monthly=10, rate=1, clock=lambda: now)
            ledger.reserve("a", 3)
            ledger.settle("a", 4)
            with self.assertRaisesRegex(BudgetError, "budget_overrun"):
                ledger.reserve("b", 1)
            now = datetime(2026, 12, 31, tzinfo=timezone.utc)
            with self.assertRaisesRegex(BudgetError, "budget_exceeded"):
                ledger.reserve("b", 7)
            now = datetime(2027, 1, 1, tzinfo=timezone.utc)
            ledger.reserve("b", 7)


def reserve_in_child(path, job, barrier, result):
    budget = Budget(path, daily=10, monthly=10, rate=1)
    barrier.wait(timeout=15)
    try:
        budget.reserve(job, 10)
        result.put("accepted")
    except BudgetError as exc:
        result.put(exc.code)


class MultiProcessBudgetTest(unittest.TestCase):
    def test_two_processes_contend_for_the_same_sqlite_reserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"budget.sqlite"
            Budget(path)
            context = multiprocessing.get_context("spawn")
            barrier = context.Barrier(2)
            result = context.Queue()
            workers = [
                context.Process(target=reserve_in_child, args=(path, job, barrier, result))
                for job in ("a", "b")
            ]
            try:
                for worker in workers:
                    worker.start()
                self.assertCountEqual([result.get(timeout=20), result.get(timeout=20)],
                                      ["accepted", "budget_exceeded"])
                for worker in workers:
                    worker.join(10)
                    self.assertEqual(worker.exitcode, 0)
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT SUM(cost_reserved_micro) FROM reservations").fetchone()[0], 10)
            finally:
                for worker in workers:
                    if worker.is_alive():
                        worker.terminate()
                        worker.join()
                result.close()

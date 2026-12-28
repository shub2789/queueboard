import csv
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from store import Conflict, LEASE, Queue
from worker import process, work_once

TEXT = {"kind": "text", "data": "Solar solar grid"}


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite"
        self.now = 1000
        self.q = Queue(self.path, clock=lambda: self.now)

    def test_reopen(self):
        job, _ = self.q.enqueue(TEXT)
        self.assertEqual(Queue(self.path).detail(job)["status"], "queued")

    def test_concurrent_key_reuse(self):
        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(lambda _: self.q.enqueue(TEXT, "abc"), range(24)))
        self.assertEqual(len({job for job, _ in replies}), 1)
        self.assertEqual(sum(created for _, created in replies), 1)

    def test_key_conflict(self):
        self.q.enqueue(TEXT, "abc")
        with self.assertRaises(Conflict):
            self.q.enqueue(dict(TEXT, data="different"), "abc")

    def test_concurrent_claims(self):
        for _ in range(30):
            self.q.enqueue(TEXT)
        with ThreadPoolExecutor(8) as pool:
            claims = list(pool.map(lambda _: self.q.claim(), range(40)))
        ids = [row[0] for row in claims if row]
        self.assertEqual(sorted(ids), list(range(1, 31)))

    def test_stale_worker_cannot_overwrite(self):
        self.q.enqueue(TEXT)
        job, old, _ = self.q.claim()
        self.now += LEASE
        self.assertFalse(self.q.finish(job, old, result="expired"))
        _, new, _ = self.q.claim()
        self.assertFalse(self.q.finish(job, old, result="late"))
        self.assertTrue(self.q.finish(job, new, result="fresh"))
        self.assertEqual(self.q.detail(job)["result"], "fresh")

    def test_expirations_exhaust_budget(self):
        first, _ = self.q.enqueue(TEXT)
        for _ in range(3):
            self.q.claim()
            self.now += LEASE
        second, _ = self.q.enqueue(TEXT)
        self.assertEqual(self.q.claim()[0], second)
        self.assertEqual(self.q.detail(first)["status"], "dead")

    def test_backoff_and_success(self):
        job, _ = self.q.enqueue(dict(TEXT, simulate_failures=2))
        for delay in (2, 4):
            self.assertTrue(work_once(self.q))
            self.assertEqual(self.q.detail(job)["status"], "retry")
            self.now += delay - 0.01
            self.assertIsNone(self.q.claim())
            self.now += 0.01
        work_once(self.q)
        row = self.q.detail(job)
        self.assertEqual(row["result"]["frequent_words"], {"solar": 2, "grid": 1})
        self.assertEqual(len(row["events"]), 7)

    def test_dead_letter(self):
        job, _ = self.q.enqueue(dict(TEXT, simulate_failures=3))
        for _ in range(3):
            work_once(self.q)
            self.now += 10
        self.assertEqual(self.q.detail(job)["status"], "dead")
        self.assertFalse(work_once(self.q))

    def test_invalid_csv_is_permanent(self):
        job, _ = self.q.enqueue({"kind": "csv", "data": "a,b\n1"})
        work_once(self.q)
        row = self.q.detail(job)
        self.assertEqual((row["status"], row["attempt"]), ("dead", 1))

    def test_cancel_scheduled_retry(self):
        job, _ = self.q.enqueue(dict(TEXT, simulate_failures=1))
        work_once(self.q)
        self.q.cancel(job)
        self.now += 10
        self.assertFalse(work_once(self.q))
        self.assertEqual(self.q.detail(job)["status"], "cancelled")

    def test_csv_with_quotes_and_duplicates(self):
        result = process("csv", 'city,n\n"A,B",1\n"A,B",1\nDelhi,')
        self.assertEqual(result, {"columns": 2, "rows": 3, "duplicate_rows": 1,
                                  "blank_cells": {"city": 0, "n": 1}})

    def test_csv_bad_headers(self):
        for data in ("a,a", "a,", " ", '"unclosed'):
            with self.assertRaises((ValueError, csv.Error)):
                process("csv", data)

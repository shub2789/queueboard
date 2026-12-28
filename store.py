"""Durable job state. Each mutation and its audit event commit together."""
import json
import sqlite3
import time
from contextlib import closing, contextmanager

MAX_ATTEMPTS = 3
LEASE = 30


class Conflict(Exception):
    pass


class Queue:
    def __init__(self, path, clock=time.time):
        self.path, self.clock = path, clock
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY,
                    request_key TEXT UNIQUE,
                    payload TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN
                      ('queued','running','retry','done','dead','cancelled')),
                    created REAL NOT NULL,
                    due REAL NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    result TEXT
                );
                CREATE INDEX IF NOT EXISTS ready ON jobs(status, due, id);
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY,
                    job INTEGER NOT NULL REFERENCES jobs(id),
                    at REAL NOT NULL,
                    message TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS history ON events(job, seq);
            """)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def event(db, job_id, now, message):
        db.execute("INSERT INTO events(job,at,message) VALUES(?,?,?)",
                   (job_id, now, message))

    def enqueue(self, payload, key=None):
        body = json.dumps(payload, sort_keys=True)
        with self.connect(write=True) as db:
            now = self.clock()
            existing = db.execute("SELECT id,payload FROM jobs WHERE request_key=?", (key,)).fetchone()
            if existing:
                if existing["payload"] != body:
                    raise Conflict("Key already used with different input")
                return existing["id"], False
            job = db.execute("""INSERT INTO jobs(request_key,payload,kind,status,created,due)
                                VALUES(?,?,?,'queued',?,?)""",
                             (key, body, payload["kind"], now, now)).lastrowid
            self.event(db, job, now, "Job accepted")
            return job, True

    def claim(self):
        # Acquire the writer lock before looking for work, then release it
        # before executing the handler. The attempt number fences late results.
        with self.connect(write=True) as db:
            now = self.clock()
            while True:
                row = db.execute("""SELECT * FROM jobs
                    WHERE status IN ('queued','retry','running') AND due <= ?
                    ORDER BY due,id LIMIT 1""", (now,)).fetchone()
                if row is None:
                    return None
                job, attempt = row["id"], row["attempt"] + 1
                if row["status"] == "running":
                    self.event(db, job, now, "Worker lease expired")
                    if attempt > MAX_ATTEMPTS:
                        db.execute("UPDATE jobs SET status='dead' WHERE id=?", (job,))
                        self.event(db, job, now, "Retry budget exhausted")
                        continue
                db.execute("UPDATE jobs SET status='running',attempt=?,due=? WHERE id=?",
                           (attempt, now + LEASE, job))
                self.event(db, job, now, f"Attempt {attempt} started")
                return job, attempt, json.loads(row["payload"])

    def finish(self, job, attempt, *, result=None, error=None, transient=False):
        with self.connect(write=True) as db:
            now = self.clock()
            delay = 0
            if error is None:
                status, message = "done", "Processing complete"
            elif transient and attempt < MAX_ATTEMPTS:
                delay = 2 ** attempt
                status, message = "retry", f"{error}. Retrying in {delay}s"
            else:
                status, message = "dead", error
            updated = db.execute("""UPDATE jobs SET status=?,result=?,due=?
                WHERE id=? AND status='running' AND attempt=? AND due>?""",
                (status, json.dumps(result), now + delay, job, attempt, now))
            if not updated.rowcount:
                return False
            self.event(db, job, now, message)
            return True

    def cancel(self, job):
        with self.connect(write=True) as db:
            updated = db.execute("""UPDATE jobs SET status='cancelled'
                                    WHERE id=? AND status IN ('queued','retry')""", (job,))
            if not updated.rowcount:
                if db.execute("SELECT 1 FROM jobs WHERE id=?", (job,)).fetchone():
                    raise Conflict("Only waiting jobs can be cancelled")
                raise KeyError(job)
            self.event(db, job, self.clock(), "Cancelled")

    def detail(self, job):
        with self.connect() as db:
            row = db.execute("""SELECT id,kind,status,created,attempt,due,result
                                FROM jobs WHERE id=?""", (job,)).fetchone()
            if not row:
                raise KeyError(job)
            data = dict(row)
            data["result"] = json.loads(row["result"] or "null")
            data["events"] = [dict(e) for e in db.execute(
                "SELECT at,message FROM events WHERE job=? ORDER BY seq", (job,))]
            return data

    def recent(self, limit, status=None):
        with self.connect() as db:
            counts = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
            rows = db.execute("""SELECT id,kind,status,created,attempt FROM jobs
                WHERE (? IS NULL OR status=?) ORDER BY id DESC LIMIT ?""", (status, status, limit))
            return {"counts": counts, "jobs": [dict(r) for r in rows]}

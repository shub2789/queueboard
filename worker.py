"""Only local, deterministic tasks. A worker never executes user code."""
import csv
import io
import logging
import re
import sqlite3
from collections import Counter


def process(kind, data):
    if kind == "text":
        words = re.findall(r"\w+", data.casefold())
        return {"words": len(words), "characters": len(data), "unique_words": len(set(words)),
                "frequent_words": dict(Counter(words).most_common(5))}
    if kind != "csv":
        raise ValueError("Unknown job type")
    reader = csv.reader(io.StringIO(data, newline=""), strict=True)
    header = [value.strip() for value in next(reader, [])]
    if not 1 <= len(header) <= 32 or not all(header) or len(set(header)) != len(header):
        raise ValueError("Provide 1 to 32 distinct, nonempty column names")
    missing = dict.fromkeys(header, 0)
    seen = set()
    rows = 0
    for row in reader:
        if not row:
            continue
        if len(row) != len(header):
            raise ValueError(f"Wrong column count at line {reader.line_num}")
        for key, value in zip(header, row):
            missing[key] += int(not value.strip())
        rows += 1
        seen.add(tuple(row))
    return {"rows": rows, "columns": len(header), "duplicate_rows": rows - len(seen),
            "blank_cells": missing}


def work_once(queue):
    claimed = queue.claim()
    if not claimed:
        return False
    job, attempt, payload = claimed
    try:
        if attempt <= payload.get("simulate_failures", 0):
            raise TimeoutError("Simulated timeout")
        result = process(payload["kind"], payload["data"])
    except (csv.Error, ValueError) as exc:
        queue.finish(job, attempt, error=str(exc))
    except TimeoutError as exc:
        queue.finish(job, attempt, error=str(exc), transient=True)
    except Exception:
        logging.exception("Handler failed for job %s", job)
        queue.finish(job, attempt, error="Handler failed", transient=True)
    else:
        queue.finish(job, attempt, result=result)
    return True


def run(queue, stop):
    while not stop.is_set():
        try:
            if not work_once(queue):
                stop.wait(0.3)
        except sqlite3.Error:
            logging.exception("Storage unavailable")
            stop.wait(1)

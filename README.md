# Queueboard

[![Tests](https://github.com/shub2789/queueboard/actions/workflows/test.yml/badge.svg)](https://github.com/shub2789/queueboard/actions/workflows/test.yml)

What happens if a background worker times out halfway through a job? Queueboard lets you trigger that failure, watch a second attempt finish and inspect the event history in a browser.

A FastAPI service accepts CSV and text jobs. Two worker threads share a SQLite queue. The dashboard uses plain JavaScript and refreshes once per second.

## Run locally

Use Python 3.12. On macOS or Linux, run the following commands.

```bash
git clone https://github.com/shub2789/queueboard.git
cd queueboard
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open [the dashboard](http://127.0.0.1:8000). Select **New job**, keep the sample CSV and choose **First attempt** under **Simulate timeouts**. Click **Queue job**.

The first attempt times out. After two seconds, the next attempt processes four rows and finds one duplicate and one blank cell in the orders column. Try **All three attempts** to see how the queue handles repeated failures.

## API

[Interactive docs](http://127.0.0.1:8000/docs) · [OpenAPI schema](http://127.0.0.1:8000/openapi.json)

```bash
curl -i http://127.0.0.1:8000/api/jobs \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: sample-01' \
  -d '{"kind":"text","data":"One queue, two workers, one result.","simulate_failures":1}'
```

Follow the URL in the response's `Location` header to inspect the job. Repeat the same request to reuse the original job. Change the text while keeping the key to trigger a conflict.

| Request | Behavior |
| --- | --- |
| `POST /api/jobs` | Returns 202 for a new job, 200 for a replay and 409 for a key reused with different input. Without a key, each call creates a job. |
| `GET /api/jobs?status=done&limit=10` | Lists recent matching jobs and counts across all states. Both parameters are optional. The default limit is 50 and the maximum is 100. |
| `GET /api/jobs/{id}` | Returns the current state, attempt number, ordered events and result. Timestamps are Unix seconds. |
| `POST /api/jobs/{id}/cancel` | Cancels queued jobs or scheduled retries. Returns 409 if the worker has already started or the job has ended. |

Input must contain 1–32,768 characters and cannot be all whitespace. Set `simulate_failures` to an integer from 0 to 3. It defaults to 0.

- **csv** expects 1–32 distinct nonempty column names. It checks row widths, counts exact duplicate rows and reports blank cells by column. Empty lines are skipped.
- **text** counts characters, words and unique words. It groups words without regard to case and lists the five most frequent.

## How recovery works

1. [The queue](store.py) takes a SQLite write lock before selecting the earliest due job, breaking ties by ID. It records the claim and its event in the same transaction, then releases the lock.
2. [The worker](worker.py) runs outside that transaction. A temporary failure schedules a retry after two seconds, then four. A malformed CSV fails immediately.
3. Each claim lasts 30 seconds. If a worker stops, another worker can reclaim the job when its lease expires. Only the current attempt can save a result, and only while its lease is valid. Each job gets at most three attempts.

A request key prevents duplicate submissions. A worker can still execute the same job twice after a crash. The built-in handlers only compute results. Any future handler that sends messages or updates an external service would need its own duplicate protection.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite uses temporary databases, a controllable clock for retries and a real HTTP server for API tests. It also checks simultaneous claims and late worker results.

To run the optional desktop and mobile browser checks, install Playwright and Chromium in the same environment.

```bash
python -m pip install playwright
python -m playwright install chromium
python -m tests.browser
```

## Scope

This is a single-machine demo. SQLite serializes writes and the workers share the API process. The dashboard has no login. Keep the server on loopback and use sample data. Inputs, results and request keys persist in plaintext in `queueboard.sqlite` until you remove the database. Set `QUEUEBOARD_DB` to choose another path.

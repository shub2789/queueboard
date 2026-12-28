import json
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.server import serve


def call(url, body=None, key=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Idempotency-Key"] = key
    data = json.dumps(body).encode() if body is not None else None
    try:
        response = urlopen(Request(url, data, headers), timeout=3)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


class HTTPTests(unittest.TestCase):
    def test_worker_and_browser_assets(self):
        with serve() as url:
            for path in ("/", "/static/style.css", "/static/app.js", "/openapi.json"):
                with urlopen(url + path, timeout=3) as response:
                    self.assertEqual(response.status, 200)
            api = url + "/api/jobs"
            code, data = call(api, {"kind": "text", "data": "hello world"})
            self.assertEqual(code, 202)
            target = api + "/" + str(data["id"])
            for _ in range(50):
                _, job = call(target)
                if job["status"] == "done":
                    break
                time.sleep(.05)
            self.assertEqual(job["result"]["words"], 2)
            self.assertNotIn("payload", job)
            self.assertEqual(call(target + "/cancel", {})[0], 409)

    def test_replay_conflict_and_cancellation(self):
        with serve(workers=0) as url:
            api = url + "/api/jobs"
            body = {"kind": "text", "data": "example"}
            self.assertEqual(call(api, body, "abc")[0], 202)
            self.assertEqual(call(api, body, "abc"), (200, {"id": 1, "created": False}))
            self.assertEqual(call(api, dict(body, data="new"), "abc")[0], 409)
            self.assertEqual(call(api + "/1/cancel", {})[1]["status"], "cancelled")
            self.assertEqual(call(api + "?status=queued")[1]["jobs"], [])
            self.assertEqual(call(api)[1]["counts"], {"cancelled": 1})

    def test_validation(self):
        with serve(workers=0) as url:
            api = url + "/api/jobs"
            for body in ({"kind": "other", "data": "x"}, {"kind": "text", "data": " "},
                         {"kind": "csv", "data": "x" * 32769},
                         {"kind": "csv", "data": "x", "simulate_failures": 4}):
                self.assertEqual(call(api, body)[0], 422)
            self.assertEqual(call(api + "?limit=0")[0], 422)
            self.assertEqual(call(api + "/8")[0], 404)

    def test_out_of_range_ids(self):
        with serve(workers=0) as url:
            for job_id in (0, -1, 2**63):
                endpoint = f"{url}/api/jobs/{job_id}"
                self.assertEqual(call(endpoint)[0], 422)
                self.assertEqual(call(endpoint + "/cancel", {})[0], 422)

"""Queueboard HTTP interface and in-process worker lifecycle."""
import os
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from store import Conflict, Queue
from worker import run

WEB = Path(__file__).parent / "web"
JobId = Annotated[int, PathParam(gt=0, le=2**63 - 1)]
State = Literal["queued", "running", "retry", "done", "dead", "cancelled"]


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["text", "csv"]
    data: str = Field(min_length=1, max_length=32768)
    simulate_failures: int = Field(default=0, ge=0, le=3, strict=True)

    @field_validator("data")
    @classmethod
    def nonempty(cls, data):
        if not data.strip():
            raise ValueError("Input cannot be blank")
        return data


def create_app(path=None, workers=2):
    @asynccontextmanager
    async def lifespan(app):
        queue = Queue(path or os.getenv("QUEUEBOARD_DB", "queueboard.sqlite"))
        app.state.queue = queue
        stop = Event()
        pool = [Thread(target=run, args=(queue, stop), daemon=True) for _ in range(workers)]
        for thread in pool:
            thread.start()
        try:
            yield
        finally:
            stop.set()
            for thread in pool:
                thread.join(timeout=6)

    app = FastAPI(title="Queueboard", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(WEB / "index.html")

    @app.post("/api/jobs", status_code=202, responses={200: {"description": "Replayed request"}})
    def submit(payload: Submission, response: Response,
               idempotency_key: str | None = Header(None, pattern=r"^[a-zA-Z0-9._:-]{1,96}$")):
        try:
            job, created = app.state.queue.enqueue(payload.model_dump(), idempotency_key)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        response.status_code = 202 if created else 200
        response.headers["Location"] = f"/api/jobs/{job}"
        return {"id": job, "created": created}

    @app.get("/api/jobs")
    def recent(limit: int = Query(50, ge=1, le=100), status: State | None = None):
        return app.state.queue.recent(limit, status)

    @app.get("/api/jobs/{job_id}")
    def inspect(job_id: JobId):
        try:
            return app.state.queue.detail(job_id)
        except KeyError as exc:
            raise HTTPException(404, "No such job") from exc

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: JobId):
        try:
            app.state.queue.cancel(job_id)
        except KeyError as exc:
            raise HTTPException(404, "No such job") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        return inspect(job_id)

    return app


app = create_app()

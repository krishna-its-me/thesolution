from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .analyzer import AnalysisError, analyze, canonical_url
from .report import build_report

DATABASE = Path(os.getenv("REFACTAI_DB", "data/refactai.sqlite3"))
logger = logging.getLogger(__name__)


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


@asynccontextmanager
async def lifespan(_app):
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with database() as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL, date TEXT NOT NULL,
            status TEXT NOT NULL, error TEXT, result TEXT
        )""")
        connection.execute("UPDATE runs SET status='failed', error=? WHERE status='running'",
                           ("Analysis interrupted by server restart. Submit the repository again.",))
    yield


app = FastAPI(title="RefactAI", lifespan=lifespan)


class Submission(BaseModel):
    url: str = Field(max_length=250)


class Rating(BaseModel):
    path: str = Field(max_length=10000)
    importance: Literal["Low", "Medium", "High"] | None


def execute(run_id, url, name):
    result, error = None, None
    try:
        result = analyze(url, name)
        if not result["files"]:
            error = "No supported Python files were available for analysis."
    except AnalysisError as exc:
        error = str(exc)
    except Exception:
        logger.exception("Analysis failed for %s", run_id)
        error = "Analysis could not be completed."
    with database() as connection:
        connection.execute("UPDATE runs SET status=?, error=?, result=? WHERE id=?",
                           ("failed" if error else "complete", error, json.dumps(result) if result else None, run_id))


@app.post("/api/runs", status_code=202)
def submit(submission: Submission, tasks: BackgroundTasks):
    try:
        url, name = canonical_url(submission.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    run_id = uuid4().hex
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT count(*) FROM runs WHERE status='running'").fetchone()[0] >= 2:
            raise HTTPException(429, "Two analyses are already running. Try again shortly.")
        connection.execute("INSERT INTO runs (id, name, url, date, status) VALUES (?, ?, ?, ?, 'running')",
                           (run_id, name, url, datetime.now(timezone.utc).isoformat()))
    tasks.add_task(execute, run_id, url, name)
    return {"id": run_id}


@app.get("/api/runs")
def runs():
    with database() as connection:
        return [dict(row) for row in connection.execute(
            "SELECT id, name, url, date, status FROM runs ORDER BY date DESC")]


def get_run(connection, run_id):
    row = connection.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Analysis not found.")
    run = dict(row)
    run["result"] = json.loads(run["result"]) if run["result"] else None
    return run


@app.get("/api/runs/{run_id}")
def read(run_id: str):
    with database() as connection:
        return get_run(connection, run_id)


@app.patch("/api/runs/{run_id}/importance")
def rate(run_id: str, rating: Rating):
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        run = get_run(connection, run_id)
        if run["status"] != "complete":
            raise HTTPException(409, "Analysis has no results to rate.")
        result = run["result"]
        for file in result["files"]:
            if file["path"] == rating.path:
                file["importance"] = rating.importance
                break
        else:
            raise HTTPException(404, "File not found.")
        connection.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps(result), run_id))
    return run


@app.get("/api/runs/{run_id}/report.pdf")
def report(run_id: str):
    with database() as connection:
        run = get_run(connection, run_id)
    if run["status"] != "complete":
        raise HTTPException(409, "Report is available after a successful analysis.")
    return Response(build_report(run["result"]), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="refactai-report.pdf"'})


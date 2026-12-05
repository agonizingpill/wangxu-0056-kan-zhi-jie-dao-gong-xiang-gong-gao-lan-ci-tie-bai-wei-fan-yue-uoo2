from fastapi import APIRouter, Depends
from psycopg.types.json import Jsonb

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain.borrowed_trials import guard_job_read

router = APIRouter(tags=["Worker"])
JOB_FIELDS = "id, kind, status, result, error, created_at, completed_at"


def enqueue(conn, kind: str, payload: dict) -> dict:
    return conn.execute(
        "INSERT INTO jobs (kind,payload) VALUES (%s,%s) RETURNING id, kind, status",
        (kind, Jsonb(payload)),
    ).fetchone()


@router.get("/jobs/{job_id}")
def detail(job_id: int, _user=Depends(allow())):
    with transaction() as conn:
        row = conn.execute(
            f"SELECT {JOB_FIELDS} FROM jobs WHERE id=%s", (job_id,)
        ).fetchone()
    if row is None:
        raise DomainError(404, "Job not found")
    # Re-check neighbor grants: a withdrawn grant hides the borrowed estimate
    # even when the caller already holds the original job id.
    with transaction() as conn:
        guard_job_read(conn, row)
    return row

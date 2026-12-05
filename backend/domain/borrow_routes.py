"""Read back a borrowed placement trial, refusing once its neighbor grants are withdrawn."""

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import access_grants
from domain.placement_plans import get as get_plan
from domain.notice_permits import get as get_notice

router = APIRouter(tags=["借样试算回读"])


@router.get("/placement-plans/{code}/borrowed-trial/{job_id}")
def read_borrowed_trial(
    code: str, job_id: int, _actor=Depends(allow("operator", "admin", "viewer"))
):
    with transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        plan = get_plan(conn, code)
        notice = get_notice(conn, plan["notice"])
        task = conn.execute("SELECT * FROM jobs WHERE id=%s", (job_id,)).fetchone()
        if task is None or task["kind"] != "predict_board_flips":
            raise DomainError(404, "Placement forecast job not found")
        snapshot = conn.execute(
            "SELECT * FROM forecast_borrow_snapshots WHERE job_id=%s",
            (job_id,),
        ).fetchone()
        if snapshot is None:
            raise DomainError(404, "This trial did not use borrowed neighbor readings")
        if snapshot["plan"] != code or snapshot["holder_board"] != notice["board"]:
            raise DomainError(409, "Trial does not belong to this placement plan")
        # Withdrawal after the fact closes access even with a previously valid job id.
        access_grants.assert_grants_still_valid(conn, snapshot, plan["starts_at"])
        if task["status"] != "succeeded":
            return {
                "job": {
                    key: task[key]
                    for key in (
                        "id",
                        "kind",
                        "status",
                        "error",
                        "created_at",
                        "completed_at",
                    )
                },
                "borrow_snapshot": _public_snapshot(snapshot),
            }
        return {
            "job": {
                key: task[key]
                for key in (
                    "id",
                    "kind",
                    "status",
                    "result",
                    "created_at",
                    "completed_at",
                )
            },
            "borrow_snapshot": _public_snapshot(snapshot),
        }


def _public_snapshot(snapshot):
    return {
        "job_id": snapshot["job_id"],
        "plan": snapshot["plan"],
        "holder_board": snapshot["holder_board"],
        "donor_boards": snapshot["donor_boards"],
        "grant_ids": snapshot["grant_ids"],
        "training_sha256": snapshot["training_sha256"],
    }

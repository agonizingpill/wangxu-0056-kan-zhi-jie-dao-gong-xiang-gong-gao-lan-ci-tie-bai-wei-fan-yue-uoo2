"""Estimate count potential for every eligible magnetic slot.

A board with enough of its own windows keeps the original single-board fit. A
sparse board (the rainy-history case) may pool readings from neighbor boards,
but only through grants that are valid at the moment the queued job actually
runs — a grant revoked after submission invalidates the trial even though the
job id was issued earlier.
"""

from core.errors import DomainError
from core.jobs import enqueue
from domain import access_grants, borrowed_trials
from domain.board_directory import slots
from domain.flip_history import history
from domain.negative_binomial import learn, predict
from domain.placement_plans import locked
from domain.slot_policy import failure

MIN_SELF_HISTORY = 30


def submit(conn, code):
    # Only validate that the plan exists and its board row is locked. Grants are
    # re-read when the worker performs the job, so withdrawal always wins.
    locked(conn, code)
    return enqueue(conn, "predict_board_flips", {"plan": code})


def calculate(conn, code, job_id=None):
    plan, notice = locked(conn, code)
    self_rows = history(conn, notice["board"])
    grants = access_grants.active_grants(conn, notice["board"], plan["starts_at"])

    if _self_sufficient(self_rows):
        return _single_board_fit(conn, code, plan, notice, self_rows)
    if not grants:
        raise DomainError(
            409,
            "Board history is below 30 windows and no active neighbor-board grant supports a borrowed trial",
        )
    return borrowed_trials.build_trial(conn, plan, notice, grants, job_id)


def _self_sufficient(rows):
    return (
        len(rows) >= MIN_SELF_HISTORY and len({row["visibility"] for row in rows}) >= 2
    )


def _single_board_fit(conn, code, plan, notice, rows):
    coeff, report = learn(rows)
    candidates = [
        {
            "slot": rail["code"],
            "visibility": rail["visibility"],
            "estimated_flips": predict(coeff, rail, notice, plan),
        }
        for rail in slots(conn, notice["board"])
        if failure(notice, rail) is None
    ]
    candidates.sort(key=lambda item: (-item["estimated_flips"], item["slot"]))
    report["borrowed_donor_boards"] = []
    report["opposing_slot_strengths"] = False
    report["ranking_source"] = "pooled_model_estimate"
    report["holdout"] = {"holdout_windows": 0, "mae": None, "rmse": None, "details": []}
    return {
        "plan": code,
        "estimated_visits": plan["estimated_visits"],
        "candidates": candidates,
        **report,
    }

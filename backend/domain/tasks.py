"""Dispatch negative-binomial bulletin placement estimates."""

from core.errors import DomainError
from domain.placement_jobs import calculate


def run(conn, kind, payload, job=None):
    if kind != "predict_board_flips":
        raise DomainError(422, "Unknown board audience task")
    return calculate(conn, payload["plan"], job_id=job["id"] if job else None)

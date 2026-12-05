"""End-to-end rule tests for late job execution and read guards, on a scripted fake connection."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from core.errors import DomainError
from domain import borrowed_trials, placement_jobs
from domain.contracts import GrantInput
from domain import tasks

NOW = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)


def _history_rows(n=36, board="WY-STREET"):
    rows = []
    for i in range(n):
        visibility = ("eye", "middle", "edge")[i % 3]
        slot = {"eye": "RAIL-EYE", "middle": "RAIL-MID", "edge": "RAIL-EDGE"}[
            visibility
        ]
        rate = {"eye": 14, "middle": 8, "edge": 3}[visibility]
        rows.append(
            {
                "source_ref": f"{board}-{i}",
                "board": board,
                "slot": slot,
                "visibility": visibility,
                "category": "service",
                "visits": 100,
                "flips": rate,
                "rainy": i % 9 == 0,
                "evaluation_holdout": False,
            }
        )
    return rows


def _slots():
    return [
        {
            "code": "RAIL-EYE",
            "board": "WY-STREET",
            "visibility": "eye",
            "clear_width_mm": 280,
            "emergency_only": False,
        },
        {
            "code": "RAIL-MID",
            "board": "WY-STREET",
            "visibility": "middle",
            "clear_width_mm": 300,
            "emergency_only": False,
        },
        {
            "code": "RAIL-EDGE",
            "board": "WY-STREET",
            "visibility": "edge",
            "clear_width_mm": 170,
            "emergency_only": False,
        },
    ]


PLAN = {
    "code": "PLAN-1",
    "notice": "NOTE-A12",
    "starts_at": NOW,
    "ends_at": NOW + timedelta(hours=4),
    "estimated_visits": 160,
    "rainy": True,
    "requested_by": "operator",
}
NOTICE = {
    "code": "NOTE-A12",
    "board": "WY-STREET",
    "permit_ref": "P12",
    "category": "service",
    "tile_width_mm": 150,
    "priority_rank": 2,
    "valid_from": NOW - timedelta(hours=1),
    "valid_until": NOW + timedelta(hours=8),
}


class ScriptedConn:
    def __init__(self, grants, rows=None, holdout=()):
        self.grants = grants
        self.rows = _history_rows() if rows is None else rows
        self.holdout = list(holdout)
        self.inserts = []

    def execute(self, query, params=None):
        if "FROM placement_plans" in query:
            return _Result([PLAN])
        if "FROM permit_notices" in query:
            return _Result([NOTICE])
        if "FROM street_boards" in query:
            return _Result([{"code": "WY-STREET", "location": "x"}])
        if "FROM board_access_grants" in query and "ANY" in query:
            ids = set(params[0])
            return _Result([g for g in self.grants if g["id"] in ids])
        if "FROM board_access_grants" in query:
            holder, at = params[0], params[1]
            active = [
                g
                for g in self.grants
                if g["holder_board"] == holder
                and g["revoked_at"] is None
                and g["valid_from"] <= at < g["valid_until"]
            ]
            return _Result(active)
        if "flip_histories" in query and "evaluation_holdout=true" in query:
            return _Result(list(self.holdout))
        if "flip_histories" in query and "ANY" in query:
            boards = set(params[0])
            return _Result([r for r in self.rows if r["board"] in boards])
        if "flip_histories" in query:
            # Single-board history read (the board code is params[0]).
            return _Result([r for r in self.rows if r["board"] == params[0]])
        if "FROM magnetic_slots" in query:
            return _Result(_slots())
        if "INSERT INTO forecast_borrow_snapshots" in query:
            self.inserts.append(("snapshot", params))
            return _Result([{"job_id": params["job_id"]}])
        raise AssertionError(f"unexpected query: {query}")


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def _grant(active=True):
    return {
        "id": 7,
        "holder_board": "WY-STREET",
        "donor_board": "NB",
        "granted_at": NOW - timedelta(days=1),
        "valid_from": NOW - timedelta(days=1),
        "valid_until": NOW + timedelta(days=7),
        "revoked_at": None if active else NOW - timedelta(minutes=1),
        "granted_by": "admin",
    }


def test_sparse_board_with_active_grant_builds_borrowed_trial_and_snapshot():
    # Holder alone is below the 30-window threshold; pooled set clears it.
    conn = ScriptedConn(
        [_grant()], rows=_history_rows(20, "WY-STREET") + _history_rows(24, "NB")
    )
    result = placement_jobs.calculate(conn, "PLAN-1", job_id=42)
    assert result["plan"] == "PLAN-1"
    assert result["borrowed_donor_boards"] == ["NB"]
    assert result["training_windows"] == 44
    assert len(result["candidates"]) == 3
    assert [c["slot"] for c in result["candidates"]] == [
        "RAIL-EYE",
        "RAIL-MID",
        "RAIL-EDGE",
    ]
    assert result["holdout"]["holdout_windows"] == 0
    snapshot_inserts = [item for item in conn.inserts if item[0] == "snapshot"]
    assert snapshot_inserts and snapshot_inserts[0][1]["job_id"] == 42


def test_late_job_after_revocation_fails_and_persists_no_snapshot():
    # Submitted while the grant was valid; by the time the worker runs it is revoked.
    conn = ScriptedConn(
        [_grant(active=False)],
        rows=_history_rows(20, "WY-STREET") + _history_rows(24, "NB"),
    )
    with pytest.raises(DomainError, match="no active neighbor-board grant"):
        placement_jobs.calculate(conn, "PLAN-1", job_id=43)
    assert conn.inserts == []


def test_sparse_board_without_grant_is_refused():
    conn = ScriptedConn([], rows=_history_rows(12))
    with pytest.raises(DomainError, match="below 30 windows"):
        placement_jobs.calculate(conn, "PLAN-1", job_id=44)


def test_holdout_rows_only_appear_in_error_report():
    holdout = [
        {
            "source_ref": "HOLD-1",
            "board": "WY-STREET",
            "slot": "RAIL-EYE",
            "visibility": "eye",
            "category": "service",
            "visits": 100,
            "flips": 13,
            "rainy": False,
            "evaluation_holdout": True,
        }
    ]
    conn = ScriptedConn(
        [_grant()],
        rows=_history_rows(20, "WY-STREET") + _history_rows(24, "NB"),
        holdout=holdout,
    )
    result = placement_jobs.calculate(conn, "PLAN-1", job_id=45)
    assert result["training_windows"] == 44  # holdout row excluded from training count
    assert result["holdout"]["holdout_windows"] == 1
    assert result["holdout"]["details"][0]["source_ref"] == "HOLD-1"


def test_guard_job_read_hides_borrowed_estimate_after_revocation():
    task = {"id": 42, "kind": "predict_board_flips", "status": "succeeded"}
    snapshot = {
        "job_id": 42,
        "plan": "PLAN-1",
        "holder_board": "WY-STREET",
        "donor_boards": ["NB"],
        "grant_ids": [7],
        "training_sha256": "abc",
    }

    class GuardConn(ScriptedConn):
        def execute(self, query, params=None):
            if "FROM forecast_borrow_snapshots" in query:
                return _Result([snapshot])
            if "FROM placement_plans" in query and "FOR UPDATE" not in query:
                return _Result([{"starts_at": NOW}])
            return super().execute(query, params)

    borrowed_trials.guard_job_read(GuardConn([_grant()]), task)  # valid: passes

    with pytest.raises(DomainError, match="withdrawn"):
        borrowed_trials.guard_job_read(GuardConn([_grant(active=False)]), task)


def test_guard_ignores_unrelated_jobs():
    borrowed_trials.guard_job_read(ScriptedConn([]), {"id": 9, "kind": "other"})


def test_grant_contract_rejects_reversed_window_and_self_borrow():
    with pytest.raises(ValidationError):
        GrantInput(
            holder_board="A",
            donor_board="B",
            valid_from=NOW,
            valid_until=NOW - timedelta(hours=1),
        )
    with pytest.raises(ValidationError):
        GrantInput(
            holder_board="A",
            donor_board="A",
            valid_from=NOW,
            valid_until=NOW + timedelta(hours=1),
        )


def test_worker_dispatch_passes_job_identity_through():
    captured = {}

    def fake_calculate(conn, code, job_id):
        captured.update(code=code, job_id=job_id)
        return {"plan": code}

    original = tasks.calculate
    tasks.calculate = fake_calculate
    try:
        out = tasks.run(
            object(),
            "predict_board_flips",
            {"plan": "PLAN-1"},
            job={"id": 77, "kind": "predict_board_flips"},
        )
    finally:
        tasks.calculate = original
    assert captured == {"code": "PLAN-1", "job_id": 77}
    assert out["plan"] == "PLAN-1"


def test_worker_dispatch_rejects_unknown_kind():
    with pytest.raises(DomainError):
        tasks.run(object(), "mystery", {}, job={"id": 1})

"""Grant-window and withdrawal checks use a scripted in-memory connection (no database)."""

from datetime import datetime, timedelta, timezone

import pytest

from core.errors import DomainError
from domain import access_grants

NOW = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, grants):
        self.grants = grants

    def execute(self, query, params=None):
        if "id = ANY" in query:
            ids = set(params[0])
            return FakeResult([row for row in self.grants if row["id"] in ids])
        if "board_access_grants" in query:
            holder = params[0]
            at = params[1]
            rows = [
                row
                for row in self.grants
                if row["holder_board"] == holder
                and row["revoked_at"] is None
                and row["valid_from"] <= at < row["valid_until"]
            ]
            return FakeResult(rows)
        return FakeResult([])


def _grant(gid, donor="NB", revoked_at=None, valid_from=None, valid_until=None):
    return {
        "id": gid,
        "holder_board": "WY-STREET",
        "donor_board": donor,
        "granted_at": NOW - timedelta(days=2),
        "valid_from": valid_from or NOW - timedelta(days=1),
        "valid_until": valid_until or NOW + timedelta(days=7),
        "revoked_at": revoked_at,
        "granted_by": "admin",
    }


def test_active_grants_excludes_revoked_and_expired():
    conn = FakeConn(
        [
            _grant(1),
            _grant(2, revoked_at=NOW - timedelta(hours=1)),
            _grant(3, valid_until=NOW - timedelta(minutes=1)),
            _grant(4, valid_from=NOW + timedelta(hours=2)),
            _grant(5, donor="OTHER"),
        ]
    )
    grants = access_grants.active_grants(conn, "WY-STREET", NOW)
    assert {g["id"] for g in grants} == {1, 5}


def test_snapshot_pass_while_all_grants_remain_valid():
    snapshot = {"holder_board": "WY-STREET", "donor_boards": ["NB"], "grant_ids": [1]}
    conn = FakeConn([_grant(1)])
    access_grants.assert_grants_still_valid(conn, snapshot, NOW)  # no exception


def test_revoked_grant_rejects_original_trial_number():
    snapshot = {"holder_board": "WY-STREET", "donor_boards": ["NB"], "grant_ids": [1]}
    conn = FakeConn([_grant(1, revoked_at=NOW - timedelta(minutes=5))])
    with pytest.raises(DomainError, match="withdrawn"):
        access_grants.assert_grants_still_valid(conn, snapshot, NOW)


def test_expired_grant_rejects_trial():
    snapshot = {"holder_board": "WY-STREET", "donor_boards": ["NB"], "grant_ids": [1]}
    conn = FakeConn([_grant(1, valid_until=NOW - timedelta(seconds=1))])
    with pytest.raises(DomainError):
        access_grants.assert_grants_still_valid(conn, snapshot, NOW)


def test_missing_grant_rejects_trial():
    snapshot = {"holder_board": "WY-STREET", "donor_boards": ["NB"], "grant_ids": [99]}
    conn = FakeConn([_grant(1)])
    with pytest.raises(DomainError, match="no longer exists"):
        access_grants.assert_grants_still_valid(conn, snapshot, NOW)


def test_scope_change_rejects_trial():
    snapshot = {
        "holder_board": "WY-STREET",
        "donor_boards": ["NB", "EXTRA"],
        "grant_ids": [1],
    }
    conn = FakeConn([_grant(1)])
    with pytest.raises(DomainError, match="scope changed"):
        access_grants.assert_grants_still_valid(conn, snapshot, NOW)


def test_wrong_holder_rejects_trial():
    snapshot = {"holder_board": "ELSEWHERE", "donor_boards": ["NB"], "grant_ids": [1]}
    conn = FakeConn([_grant(1)])
    with pytest.raises(DomainError, match="withdrawn"):
        access_grants.assert_grants_still_valid(conn, snapshot, NOW)


def test_empty_grant_list_passes_without_database_lookup():
    snapshot = {"holder_board": "WY-STREET", "donor_boards": [], "grant_ids": []}
    access_grants.assert_grants_still_valid(FakeConn([]), snapshot, NOW)

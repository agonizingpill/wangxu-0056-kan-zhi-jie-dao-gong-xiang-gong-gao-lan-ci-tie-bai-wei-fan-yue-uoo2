"""Manage and verify time-bounded grants that let one board borrow a neighbor's readings."""

from core.errors import DomainError
from domain.board_directory import board


def register_grant(conn, form, actor):
    if form.holder_board == form.donor_board:
        raise DomainError(409, "A board cannot borrow its own readings through a grant")
    board(conn, form.holder_board, lock=True)
    board(conn, form.donor_board)
    return conn.execute(
        """
        INSERT INTO board_access_grants(holder_board,donor_board,valid_from,valid_until,granted_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING *
        """,
        (form.holder_board, form.donor_board, form.valid_from, form.valid_until, actor),
    ).fetchone()


def revoke_grant(conn, grant_id, actor):
    row = conn.execute(
        "SELECT * FROM board_access_grants WHERE id=%s FOR UPDATE", (grant_id,)
    ).fetchone()
    if row is None:
        raise DomainError(404, "Board access grant not found")
    if row["revoked_at"] is not None:
        return row
    return conn.execute(
        "UPDATE board_access_grants SET revoked_at=now() WHERE id=%s RETURNING *",
        (grant_id,),
    ).fetchone()


def list_grants(conn, holder_board):
    board(conn, holder_board)
    return conn.execute(
        "SELECT * FROM board_access_grants WHERE holder_board=%s ORDER BY id",
        (holder_board,),
    ).fetchall()


def active_grants(conn, holder_board, at):
    """Grant rows that are still usable at moment ``at``: unrevoked and inside their window."""
    return conn.execute(
        """
        SELECT * FROM board_access_grants
        WHERE holder_board=%s AND revoked_at IS NULL
          AND valid_from <= %s AND valid_until > %s
        ORDER BY id
        """,
        (holder_board, at, at),
    ).fetchall()


def assert_grants_still_valid(conn, snapshot, at):
    """Re-check a stored trial snapshot; used both at calculation and at mounting time."""
    grant_ids = [int(value) for value in snapshot["grant_ids"]]
    if not grant_ids:
        return
    rows = conn.execute(
        "SELECT id, holder_board, donor_board, revoked_at, valid_from, valid_until "
        "FROM board_access_grants WHERE id = ANY(%s)",
        (grant_ids,),
    ).fetchall()
    if len(rows) != len(grant_ids):
        raise DomainError(
            409, "A neighbor-board grant used by this trial no longer exists"
        )
    for row in rows:
        if (
            row["holder_board"] != snapshot["holder_board"]
            or row["revoked_at"] is not None
            or row["valid_from"] > at
            or row["valid_until"] <= at
        ):
            raise DomainError(
                409,
                "Neighbor-board access was withdrawn; this borrowed trial is unavailable",
            )
    donors = {row["donor_board"] for row in rows}
    if donors != set(snapshot["donor_boards"]):
        raise DomainError(
            409,
            "Neighbor-board grant scope changed; this borrowed trial is unavailable",
        )

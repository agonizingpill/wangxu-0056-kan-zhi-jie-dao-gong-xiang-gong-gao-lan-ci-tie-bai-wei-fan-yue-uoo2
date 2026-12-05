"""Keep historical touch counts tied to measured audience exposure and an exact slot."""

from hashlib import sha256
import json

from domain.board_directory import board, slot


def add(conn, board_code, body, evaluation_holdout=False):
    board(conn, board_code, lock=True)
    slot(conn, board_code, body.slot)
    return conn.execute(
        """
        INSERT INTO flip_histories(source_ref,board,slot,category,visits,flips,rainy,evaluation_holdout)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        (
            body.source_ref,
            board_code,
            body.slot,
            body.category,
            body.visits,
            body.flips,
            body.rainy,
            evaluation_holdout,
        ),
    ).fetchone()


def _select(conn, where, params):
    return conn.execute(
        f"""
        SELECT f.*,s.visibility FROM flip_histories f JOIN magnetic_slots s ON s.code=f.slot
        WHERE {where} ORDER BY f.source_ref LIMIT 1000
        """,
        params,
    ).fetchall()


def history(conn, board_code, include_holdout=False):
    where = "f.board=%s"
    if not include_holdout:
        where += " AND f.evaluation_holdout=false"
    return _select(conn, where, (board_code,))


def training_history(conn, board_codes):
    """Pooled training rows for the holder plus its authorized donor boards; holdouts excluded."""
    if not board_codes:
        return []
    return _select(
        conn, "f.board = ANY(%s) AND f.evaluation_holdout=false", (board_codes,)
    )


def holdout_history(conn, board_code):
    """Holder-only check rows: never trained on, scored for forecast error only."""
    return _select(conn, "f.board=%s AND f.evaluation_holdout=true", (board_code,))


def fingerprint(records):
    return sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()

"""Borrow authorized neighbor-board readings for a sparse board's placement trial.

Three safeguards live here and are deliberately written as pure functions so the
small-sample behavior can be tested without a database:

* :func:`rainy_shrink_prior` decides how hard the rainy coefficient is pulled
  toward the pooled signal when rainy windows are scarce;
* :func:`slot_strength_correlation` / :func:`opposing_slot_strengths` detect
  boards whose slot rankings run in opposite directions;
* :func:`holdout_errors` scores rows that were withheld from every fit, so the
  check set only ever contributes forecast error, never training signal.
"""

from collections import defaultdict
import math

from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain import access_grants, negative_binomial as nb
from domain.board_directory import slots
from domain.flip_history import fingerprint, holdout_history, training_history
from domain.slot_policy import failure as slot_failure

# A rainy stratum at or below this many windows is treated as small-sample and
# shrunk toward the pooled estimate. Above it the prior fades out.
RAINY_SMALL_SAMPLE = 12
# Strongest Gaussian prior precision applied when the rainy stratum is empty.
MAX_RAINY_PRIOR_PRECISION = 4.0


def rainy_window_count(rows):
    return sum(1 for row in rows if row["rainy"])


def rainy_shrink_prior(pooled_rows, holder_rows):
    """Return ``(prior_mean, precision)`` for the rainy coefficient.

    The prior mean comes from the dry-weather rate ratio between rainy-eligible
    and overall evidence on the pooled training set; precision is inversely
    driven by how many rainy windows the *holder* board itself owns, so a board
    with plenty of rainy evidence is effectively left unconstrained.
    """
    rainy_n = rainy_window_count(holder_rows)
    pooled_rainy = [row for row in pooled_rows if row["rainy"]]
    pooled_dry = [row for row in pooled_rows if not row["rainy"]]

    def rate(rows):
        exposure = sum(row["visits"] for row in rows) / 100.0
        flips = sum(row["flips"] for row in rows)
        return flips / exposure if exposure > 0 else 0.0

    rainy_rate = rate(pooled_rainy)
    dry_rate = rate(pooled_dry)
    if rainy_rate <= 0 or dry_rate <= 0:
        prior_mean = 0.0
    else:
        prior_mean = float(math.log(rainy_rate / dry_rate))
    # Full strength with no holder rainy windows; linear fade-out once the
    # holder reaches the small-sample threshold, then a negligible ridge.
    if rainy_n >= RAINY_SMALL_SAMPLE:
        precision = 0.15
    else:
        precision = (
            MAX_RAINY_PRIOR_PRECISION * (1 - rainy_n / RAINY_SMALL_SAMPLE) + 0.15
        )
    return prior_mean, precision


def slot_strength_correlation(rows_a, rows_b):
    """Spearman rank correlation of per-100-visitor flip rates across slot visibilities.

    Boards use the same three visibility levels (eye/middle/edge). Each level's
    strength is its pooled flips-per-100-visitors rate. Returns ``None`` when
    fewer than two levels have evidence on both sides.
    """

    def level_rates(rows):
        buckets = defaultdict(
            lambda: [0, 0.0]
        )  # visibility -> [flips, exposure in 100s]
        for row in rows:
            buckets[row["visibility"]][0] += row["flips"]
            buckets[row["visibility"]][1] += row["visits"] / 100.0
        return {
            level: (flips / exposure if exposure > 0 else 0.0)
            for level, (flips, exposure) in buckets.items()
        }

    rates_a = level_rates(rows_a)
    rates_b = level_rates(rows_b)
    shared = sorted(set(rates_a) & set(rates_b))
    if len(shared) < 2:
        return None
    return _spearman(
        [rates_a[level] for level in shared], [rates_b[level] for level in shared]
    )


def _spearman(a, b):
    rank_a = _average_ranks(a)
    rank_b = _average_ranks(b)
    n = len(a)
    mean_a = sum(rank_a) / n
    mean_b = sum(rank_b) / n
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(rank_a, rank_b))
    var_a = sum((x - mean_a) ** 2 for x in rank_a)
    var_b = sum((y - mean_b) ** 2 for y in rank_b)
    if var_a <= 0 or var_b <= 0:
        return None
    return cov / (var_a**0.5 * var_b**0.5)


def _average_ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = average
        i = j + 1
    return ranks


# Rank correlations at or below this are considered opposing slot strengths.
OPPOSING_CORRELATION_THRESHOLD = -0.5


def opposing_slot_strengths(holder_rows, donor_rows_by_board):
    """True when every usable donor board ranks slots opposite to the holder."""
    correlations = []
    for donor_rows in donor_rows_by_board.values():
        corr = slot_strength_correlation(holder_rows, donor_rows)
        if corr is not None:
            correlations.append(corr)
    if not correlations:
        return False, []
    opposing = all(corr <= OPPOSING_CORRELATION_THRESHOLD for corr in correlations)
    return opposing, [round(corr, 4) for corr in correlations]


def order_candidates(candidates, holder_order):
    """Re-impose the holder board's own slot ranking on borrowed estimates."""
    position = {slot_code: index for index, slot_code in enumerate(holder_order)}
    return sorted(
        candidates,
        key=lambda item: (position.get(item["slot"], len(position)), item["slot"]),
    )


def holder_slot_order(conn, holder_board):
    """Holder's native slot order: observed per-100 rate, then physical slot code."""
    holder_rows = training_history(conn, [holder_board])
    buckets = defaultdict(lambda: [0, 0.0])
    for row in holder_rows:
        buckets[row["slot"]][0] += row["flips"]
        buckets[row["slot"]][1] += row["visits"] / 100.0
    rates = {
        slot_code: (flips / exposure if exposure > 0 else 0.0)
        for slot_code, (flips, exposure) in buckets.items()
    }
    rail_codes = [rail["code"] for rail in slots(conn, holder_board)]
    return sorted(rail_codes, key=lambda code: (-rates.get(code, 0.0), code))


def holdout_errors(coeff, holdout_rows):
    """Forecast error on rows reserved for checking only (never used in fitting)."""
    errors = []
    for row in holdout_rows:
        rate = nb.predict_rate(coeff, row["visibility"], row["category"], row["rainy"])
        predicted = rate * row["visits"] / 100.0
        errors.append(
            {
                "source_ref": row["source_ref"],
                "visits": row["visits"],
                "observed_flips": row["flips"],
                "predicted_flips": round(predicted, 3),
                "abs_error": round(abs(predicted - row["flips"]), 3),
            }
        )
    if not errors:
        return {"holdout_windows": 0, "mae": None, "rmse": None, "details": []}
    mae = sum(item["abs_error"] for item in errors) / len(errors)
    rmse = (
        sum((item["predicted_flips"] - item["observed_flips"]) ** 2 for item in errors)
        / len(errors)
    ) ** 0.5
    return {
        "holdout_windows": len(errors),
        "mae": round(mae, 3),
        "rmse": round(rmse, 3),
        "details": errors,
    }


def build_trial(conn, plan, notice, grants, job_id):
    """Assemble the borrowed training pool, fit the model and persist a snapshot."""
    if job_id is None:
        raise DomainError(409, "A borrowed trial must run as a tracked forecast job")
    holder_board = notice["board"]
    donor_boards = [grant["donor_board"] for grant in grants]
    board_codes = [holder_board] + donor_boards

    pooled_rows = training_history(conn, board_codes)
    holder_rows = training_history(conn, [holder_board])
    donor_rows_by_board = {
        donor: training_history(conn, [donor]) for donor in donor_boards
    }
    if len(pooled_rows) < 30 or len({row["visibility"] for row in pooled_rows}) < 2:
        raise DomainError(
            409,
            "Borrowed trial still needs 30 count windows covering several slot positions",
        )

    prior = rainy_shrink_prior(pooled_rows, holder_rows)
    coeff, report = nb.learn(pooled_rows, rainy_prior=prior)
    report["borrowed_donor_boards"] = donor_boards
    report["holder_rainy_windows"] = rainy_window_count(holder_rows)
    report["pooled_rainy_windows"] = rainy_window_count(pooled_rows)

    opposing, correlations = opposing_slot_strengths(holder_rows, donor_rows_by_board)
    report["slot_strength_correlations"] = correlations
    report["opposing_slot_strengths"] = opposing

    candidates = [
        {
            "slot": rail["code"],
            "visibility": rail["visibility"],
            "estimated_flips": nb.predict(coeff, rail, notice, plan),
        }
        for rail in slots(conn, holder_board)
        if slot_failure(notice, rail) is None
    ]
    if opposing:
        candidates = order_candidates(candidates, holder_slot_order(conn, holder_board))
        report["ranking_source"] = "holder_board_native_order"
    else:
        candidates.sort(key=lambda item: (-item["estimated_flips"], item["slot"]))
        report["ranking_source"] = "pooled_model_estimate"

    report["holdout"] = holdout_errors(coeff, holdout_history(conn, holder_board))

    snapshot = {
        "job_id": job_id,
        "plan": plan["code"],
        "holder_board": holder_board,
        "donor_boards": donor_boards,
        "grant_ids": [grant["id"] for grant in grants],
        "training_sha256": fingerprint(pooled_rows),
    }
    conn.execute(
        """
        INSERT INTO forecast_borrow_snapshots(job_id,plan,holder_board,donor_boards,grant_ids,training_sha256)
        VALUES (%(job_id)s,%(plan)s,%(holder_board)s,%(donor_boards)s,%(grant_ids)s,%(training_sha256)s)
        """,
        {
            **snapshot,
            "donor_boards": Jsonb(donor_boards),
            "grant_ids": Jsonb(snapshot["grant_ids"]),
        },
    )
    return {
        "plan": plan["code"],
        "estimated_visits": plan["estimated_visits"],
        "candidates": candidates,
        "borrow_snapshot": snapshot,
        **report,
    }


def guard_job_read(conn, task):
    """Gate generic job reads: a borrowed trial is unreadable once a grant is withdrawn."""
    if task is None or task["kind"] != "predict_board_flips":
        return
    snapshot = conn.execute(
        "SELECT * FROM forecast_borrow_snapshots WHERE job_id=%s",
        (task["id"],),
    ).fetchone()
    if snapshot is None:
        return
    plan = conn.execute(
        "SELECT starts_at FROM placement_plans WHERE code=%s", (snapshot["plan"],)
    ).fetchone()
    if plan is None:
        raise DomainError(409, "Placement plan behind this borrowed trial is gone")
    access_grants.assert_grants_still_valid(conn, snapshot, plan["starts_at"])

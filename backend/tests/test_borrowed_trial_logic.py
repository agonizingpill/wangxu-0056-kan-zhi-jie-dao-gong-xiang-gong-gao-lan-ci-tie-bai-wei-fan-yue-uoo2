"""Pure-logic tests for small-sample shrinkage, opposing-rank protection and holdout error."""

import math

import pytest

from domain import borrowed_trials as bt
from domain import negative_binomial as nb


def _row(source, visibility, category, visits, flips, rainy, board="H"):
    return {
        "source_ref": source,
        "board": board,
        "slot": "S-" + visibility,
        "visibility": visibility,
        "category": category,
        "visits": visits,
        "flips": flips,
        "rainy": rainy,
    }


def _rate_rows(prefix, rates, rainy=False, n_per_level=8, board="H"):
    """Build rows whose per-100 flips rate approximates each visibility's rate."""
    rows = []
    k = 0
    for visibility, rate in rates.items():
        for i in range(n_per_level):
            visits = 100
            flips = max(0, round(rate * visits / 100))
            rows.append(
                _row(
                    f"{prefix}-{k:02}",
                    visibility,
                    "service",
                    visits,
                    flips,
                    rainy and i % 2 == 0,
                    board,
                )
            )
            k += 1
    return rows


def test_rainy_prior_shrinks_hardest_when_holder_has_no_rainy_windows():
    pooled = _rate_rows(
        "p", {"eye": 12, "middle": 8, "edge": 4}, rainy=True, n_per_level=10
    )
    pooled += _rate_rows(
        "d", {"eye": 10, "middle": 6, "edge": 3}, rainy=False, n_per_level=10
    )
    holder = [row for row in pooled if not row["rainy"]]

    mean0, precision0 = bt.rainy_shrink_prior(pooled, holder)
    assert precision0 == pytest.approx(bt.MAX_RAINY_PRIOR_PRECISION + 0.15)

    few_rainy = holder + pooled[:3]
    _, precision_few = bt.rainy_shrink_prior(pooled, few_rainy)
    assert precision_few < precision0

    enough_rainy = holder + [r for r in pooled if r["rainy"]][: bt.RAINY_SMALL_SAMPLE]
    _, precision_full = bt.rainy_shrink_prior(pooled, enough_rainy)
    assert precision_full == pytest.approx(0.15)


def test_rainy_prior_precision_monotonic_in_holder_rainy_count():
    pooled = _rate_rows("p", {"eye": 12, "middle": 8, "edge": 4}, rainy=True)
    pooled += _rate_rows("d", {"eye": 10, "middle": 6, "edge": 3}, rainy=False)
    base = [row for row in pooled if not row["rainy"]]
    rainy = [row for row in pooled if row["rainy"]]
    precisions = [
        bt.rainy_shrink_prior(pooled, base + rainy[:n])[1] for n in (0, 2, 5, 11)
    ]
    assert precisions == sorted(precisions, reverse=True)


def test_prior_mean_zero_when_a_stratum_has_no_signal():
    pooled = _rate_rows("d", {"eye": 10, "middle": 6, "edge": 3}, rainy=False)
    mean, _ = bt.rainy_shrink_prior(pooled, pooled)
    assert mean == 0.0


def test_spearman_correlation_perfect_and_opposite():
    rows_a = _rate_rows("a", {"eye": 15, "middle": 8, "edge": 3})
    rows_b_same = _rate_rows("b", {"eye": 14, "middle": 9, "edge": 2}, board="B")
    rows_b_opp = _rate_rows("b", {"eye": 2, "middle": 9, "edge": 14}, board="B")
    assert bt.slot_strength_correlation(rows_a, rows_b_same) == pytest.approx(1.0)
    assert bt.slot_strength_correlation(rows_a, rows_b_opp) == pytest.approx(-1.0)


def test_correlation_none_without_shared_levels():
    rows_a = [_row("a1", "eye", "service", 100, 10, False)]
    rows_b = [_row("b1", "middle", "service", 100, 10, False, board="B")]
    assert bt.slot_strength_correlation(rows_a, rows_b) is None


def test_opposing_slot_strengths_requires_every_donor_to_oppose():
    holder = _rate_rows("h", {"eye": 15, "middle": 8, "edge": 3})
    donor_opp = _rate_rows("d1", {"eye": 2, "middle": 9, "edge": 14}, board="D1")
    donor_same = _rate_rows("d2", {"eye": 14, "middle": 9, "edge": 2}, board="D2")
    opposing, correlations = bt.opposing_slot_strengths(holder, {"D1": donor_opp})
    assert opposing is True
    assert correlations == [-1.0]
    opposing, _ = bt.opposing_slot_strengths(
        holder, {"D1": donor_opp, "D2": donor_same}
    )
    assert opposing is False


def test_order_candidates_reimposes_holder_native_ranking():
    holder_order = ["RAIL-EDGE", "RAIL-MID", "RAIL-EYE"]
    candidates = [
        {"slot": "RAIL-EYE", "estimated_flips": 99.0},
        {"slot": "RAIL-MID", "estimated_flips": 50.0},
        {"slot": "RAIL-EDGE", "estimated_flips": 1.0},
    ]
    ranked = bt.order_candidates(candidates, holder_order)
    assert [c["slot"] for c in ranked] == holder_order
    # Estimate values themselves are preserved; only ordering changes.
    assert ranked[2]["estimated_flips"] == 99.0


def test_holdout_errors_never_feed_back_into_fit_and_report_mae_rmse():
    rows = _rate_rows("t", {"eye": 12, "middle": 7, "edge": 4}, n_per_level=12)
    coeff, _ = nb.learn(rows)
    holdout = [
        _row("hold-1", "eye", "service", 100, 12, False),
        _row("hold-2", "edge", "service", 200, 6, False),
    ]
    report = bt.holdout_errors(coeff, holdout)
    assert report["holdout_windows"] == 2
    assert report["mae"] is not None and report["rmse"] is not None
    assert report["rmse"] >= report["mae"]
    assert {d["source_ref"] for d in report["details"]} == {"hold-1", "hold-2"}
    # RMSE by hand over the check rows.
    expected_rmse = math.sqrt(
        sum(
            (d["predicted_flips"] - d["observed_flips"]) ** 2 for d in report["details"]
        )
        / 2
    )
    assert report["rmse"] == pytest.approx(round(expected_rmse, 3))


def test_holdout_empty_report():
    assert bt.holdout_errors(object(), []) == {
        "holdout_windows": 0,
        "mae": None,
        "rmse": None,
        "details": [],
    }


def test_shrinkage_prior_tames_rainy_coefficient_under_synthetic_nb2():
    # Sparse holder: only two rainy windows with an extreme, noisy rate.
    rows = _rate_rows(
        "base", {"eye": 12, "middle": 8, "edge": 4}, rainy=False, n_per_level=14
    )
    rows += [
        _row("r1", "eye", "service", 100, 30, True),
        _row("r2", "middle", "service", 100, 25, True),
    ]
    pooled = rows + _rate_rows(
        "neighbor",
        {"eye": 10, "middle": 6, "edge": 3},
        rainy=True,
        n_per_level=8,
        board="D",
    )
    unconstrained, _ = nb.learn(pooled)
    prior_mean, precision = bt.rainy_shrink_prior(
        pooled, [r for r in rows if r["rainy"]]
    )
    assert precision > 1.0
    shrunk, report = nb.learn(pooled, rainy_prior=(prior_mean, precision))
    assert abs(shrunk[bt_rainy_idx()] - prior_mean) < abs(
        unconstrained[bt_rainy_idx()] - prior_mean
    )
    assert report["rainy_prior"]["precision"] == round(precision, 6)


def bt_rainy_idx():
    return nb.RAINY_INDEX


def test_learn_rejects_short_history():
    with pytest.raises(Exception):
        nb.learn(_rate_rows("x", {"eye": 10}, n_per_level=5))

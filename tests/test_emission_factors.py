"""Tests for the gas emission-factor fit."""
import numpy as np
import pandas as pd
import pytest

from analysis.emission_factors import block_holdout, fit_factors, nnls


def _synthetic(n=3000, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2022-01-01", periods=n, freq="h", tz="UTC")
    truth = pd.Series({"A": 0.37, "B": 0.40, "C": 0.62, "D": 0.70})
    X = pd.DataFrame(rng.uniform(0, 400, (n, 4)) * (rng.random((n, 4)) > 0.4),
                     index=idx, columns=truth.index)
    y = pd.Series(X.values @ truth.values + rng.normal(0, 1.0, n), index=idx)
    return X, y, truth


class TestNnls:
    def test_matches_unconstrained_when_solution_is_positive(self):
        rng = np.random.default_rng(1)
        A = rng.normal(size=(200, 5)); x = np.array([1.0, 2.0, 0.5, 3.0, 0.1])
        assert nnls(A, A @ x) == pytest.approx(x, abs=1e-6)

    def test_never_negative_and_zeroes_irrelevant_columns(self):
        rng = np.random.default_rng(2)
        A = rng.normal(size=(300, 4)); b = A[:, 0] * 2.0 - A[:, 1] * 5.0 + rng.normal(0, .01, 300)
        x = nnls(A, b)
        assert (x >= 0).all() and x[1] == 0.0


class TestFit:
    def test_recovers_known_factors(self):
        X, y, truth = _synthetic()
        assert fit_factors(X, y).round(2).to_dict() == pytest.approx(truth.to_dict(), abs=0.01)

    def test_identical_units_share_weight_instead_of_one_taking_all(self):
        X, y, _ = _synthetic()
        X["A2"] = X["A"]          # a twin of plant A (collinear, like Napanee G1-G3)
        f = fit_factors(X, y)
        assert f["A"] + f["A2"] == pytest.approx(0.37, abs=0.02)
        assert min(f["A"], f["A2"]) > 0.05        # neither is zeroed out

    def test_block_holdout_error_is_small_on_clean_data(self):
        X, y, _ = _synthetic()
        blocks = [(X.index[500], X.index[900]), (X.index[1800], X.index[2200])]
        res = block_holdout(X, y, blocks)
        assert res["hours"] == 800 and res["mae_pct"] < 0.5

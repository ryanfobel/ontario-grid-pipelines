"""Fit per-plant CO2e emission factors for Ontario's gas plants.

Gridwatch reports hourly total emissions (tonnes). Regressing them on each gas plant's
hourly output (MW) with non-negative weights recovers a per-plant factor in tonnes CO2e
per MWh. Applied to IESO plant output it estimates emissions for hours Gridwatch is
missing. A weak ridge toward a prior keeps identical units (e.g. Napanee G1-G3) from
dumping all their weight on one column.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

PRIOR_T_PER_MWH = 0.45          # typical gas plant; only matters for collinear columns
RIDGE_REL = 1e-6                # ridge strength relative to the mean diagonal of X'X


def nnls(A: np.ndarray, b: np.ndarray, tol: float = 1e-10, max_iter: int = 500) -> np.ndarray:
    """Lawson-Hanson non-negative least squares: min ||Ax - b|| s.t. x >= 0."""
    n = A.shape[1]
    x = np.zeros(n)
    passive = np.zeros(n, dtype=bool)
    w = A.T @ (b - A @ x)
    for _ in range(max_iter):
        if passive.all() or w[~passive].max() <= tol:
            break
        j = np.where(~passive)[0][np.argmax(w[~passive])]
        passive[j] = True
        s = np.zeros(n)
        s[passive] = np.linalg.lstsq(A[:, passive], b, rcond=None)[0]
        while s[passive].min() <= tol:
            blocked = passive & (s <= tol)
            alpha = np.min(x[blocked] / (x[blocked] - s[blocked] + 1e-300))
            x = x + alpha * (s - x)
            passive &= x > tol
            s = np.zeros(n)
            s[passive] = np.linalg.lstsq(A[:, passive], b, rcond=None)[0]
        x = s
        w = A.T @ (b - A @ x)
    return x


def fit_factors(X: pd.DataFrame, y: pd.Series, prior: float = PRIOR_T_PER_MWH,
                ridge_rel: float = RIDGE_REL) -> pd.Series:
    """Per-plant factors (t/MWh). ``X``: hours x plants (MW); ``y``: emissions (t)."""
    A = X.values.astype(float)
    lam = ridge_rel * np.mean(np.einsum("ij,ij->j", A, A))
    A_aug = np.vstack([A, np.sqrt(lam) * np.eye(A.shape[1])])
    b_aug = np.concatenate([y.values.astype(float), np.sqrt(lam) * np.full(A.shape[1], prior)])
    return pd.Series(nnls(A_aug, b_aug), index=X.columns)


def block_holdout(X: pd.DataFrame, y: pd.Series, blocks, **kw) -> dict:
    """Leave-one-block-out error: fit without each (start, end) block, predict it."""
    abs_err, truth, n = 0.0, 0.0, 0
    for lo, hi in blocks:
        test = (X.index >= lo) & (X.index < hi)
        if test.sum() == 0 or (~test).sum() == 0:
            continue
        f = fit_factors(X[~test], y[~test], **kw)
        pred = X[test].values @ f.values
        abs_err += np.abs(pred - y[test].values).sum()
        truth += y[test].values.sum()
        n += int(test.sum())
    return {"hours": n, "mae_t": abs_err / n if n else float("nan"),
            "mae_pct": 100 * abs_err / truth if truth else float("nan")}

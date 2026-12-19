"""Overfitting checks for lab strategies (stage 1 of the ML/RL plan).

A single in-sample / out-of-sample split says little once many strategies, parameters or models have been
tried on the same history: the best of many random strategies looks good by chance. This module adds the
standard tools against that:

- `walk_forward_windows` / `walk_forward_report`: rolling train/test windows; a rule strategy is scored on
  every test window, an ML strategy is refitted on each train window and scored on the next test window.
- `purged_kfold` / `cpcv_splits`: cross-validation for models whose labels span time (triple barrier):
  training samples that overlap the test span are purged, and an embargo follows each test span
  (López de Prado, "Advances in Financial Machine Learning", ch. 7 and 12).
- `pbo_cscv`: probability of backtest overfitting by combinatorially symmetric cross-validation
  (Bailey, Borwein, López de Prado, Zhu 2015): how often the in-sample winner is below the median out of sample.
- `deflated_sharpe`: probabilistic Sharpe ratio against the best Sharpe expected from N trials by chance
  (Bailey and López de Prado 2014).

Everything here is plain numpy / pandas on daily returns or label spans; nothing reads the exchange.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from dataclasses import dataclass
from statistics import NormalDist
from typing import Any

import numpy as np
import pandas as pd

_N = NormalDist()
EULER_GAMMA = 0.5772156649015329

# Stage-1 acceptance on top of the existing OOS verdict. Fixed before looking at any result.
MAX_PBO = 0.30
MIN_DSR = 0.95  # probability that the true Sharpe beats the best-of-N-by-chance Sharpe
MIN_WF_POSITIVE = 0.60  # share of walk-forward test windows with a profit
COST_STRESS = 1.5  # costs multiplied by this must still leave a profit
_ZERO = pd.Timedelta(0)


# ---------------------------------------------------------------- walk-forward


@dataclass(frozen=True)
class Window:
    train_start: pd.Timestamp
    train_end: pd.Timestamp  # exclusive
    test_start: pd.Timestamp
    test_end: pd.Timestamp  # exclusive

    def as_dict(self) -> dict[str, str]:
        return {k: v.strftime("%Y-%m-%d") for k, v in self.__dict__.items()}


def walk_forward_windows(start: pd.Timestamp, end: pd.Timestamp, train: pd.DateOffset | pd.Timedelta,
                         test: pd.DateOffset | pd.Timedelta, step: pd.DateOffset | pd.Timedelta | None = None,
                         anchored: bool = False, embargo: pd.Timedelta = _ZERO) -> list[Window]:
    """Rolling (or anchored: training always from `start`) windows; the test span follows the train span after
    `embargo`. The last window is dropped if its test span would pass `end`."""
    step = step or test
    out: list[Window] = []
    t0 = start
    while True:
        tr_s = start if anchored else t0
        tr_e = t0 + train
        te_s = tr_e + embargo
        te_e = te_s + test
        if te_e > end:
            break
        out.append(Window(tr_s, tr_e, te_s, te_e))
        t0 = t0 + step
    return out


def walk_forward_report(daily_returns: pd.Series, windows: list[Window]) -> dict[str, Any]:
    """Score a daily return series on each test window (rule strategies: nothing is fitted on the train span)."""
    rows = []
    for w in windows:
        r = daily_returns[(daily_returns.index >= w.test_start) & (daily_returns.index < w.test_end)]
        ret = float((1 + r).prod() - 1) if len(r) else 0.0
        sd = float(r.std()) if len(r) > 1 else 0.0
        rows.append({**w.as_dict(), "return_pct": ret,
                     "sharpe": float(r.mean() / sd * math.sqrt(365)) if sd > 0 else None})
    traded = [x for x in rows if x["return_pct"] != 0.0]
    pos = sum(1 for x in traded if x["return_pct"] > 0)
    return {
        "windows": rows,
        "n_windows": len(rows),
        "n_traded": len(traded),
        "positive_share": pos / len(traded) if traded else None,
        "median_return": float(np.median([x["return_pct"] for x in rows])) if rows else None,
        "worst_return": min((x["return_pct"] for x in rows), default=None),
    }


# ---------------------------------------------------------------- purged CV


def _utc_ns(x: pd.Series | pd.DatetimeIndex) -> np.ndarray:
    idx = pd.DatetimeIndex(x)
    if idx.tz is not None:
        idx = idx.tz_convert(None)
    return idx.to_numpy()


def _overlaps(t0: np.ndarray, t1: np.ndarray, a: pd.Timestamp, b: pd.Timestamp) -> np.ndarray:
    """Label spans [t0, t1] that touch [a, b]."""
    return (t0 <= b) & (t1 >= a)


def purged_kfold(t0: pd.Series | pd.DatetimeIndex, t1: pd.Series | pd.DatetimeIndex, n_splits: int = 5,
                 embargo: float = 0.01) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """K contiguous test folds in time order. A training sample is dropped if its label span [t0, t1] overlaps
    the test span, or if it starts inside the embargo (a fraction of all samples) right after the test span.
    `t0` must be sorted."""
    t0v = _utc_ns(t0)
    t1v = _utc_ns(t1)
    n = len(t0v)
    if n_splits < 2 or n < n_splits:
        raise ValueError("need at least 2 folds and one sample per fold")
    emb = int(math.ceil(n * embargo))
    bounds = np.array_split(np.arange(n), n_splits)
    for test in bounds:
        a, b = t0v[test[0]], t1v[test].max()
        bad = _overlaps(t0v, t1v, a, b)
        last = test[-1]
        bad[last + 1:min(n, last + 1 + emb)] = True
        bad[test] = True
        yield np.flatnonzero(~bad), test


def cpcv_splits(t0: pd.Series | pd.DatetimeIndex, t1: pd.Series | pd.DatetimeIndex, n_groups: int = 6,
                k_test: int = 2, embargo: float = 0.01) -> Iterator[tuple[np.ndarray, np.ndarray, tuple[int, ...]]]:
    """Combinatorial purged CV: every choice of `k_test` of `n_groups` contiguous groups is a test set; the rest,
    purged and embargoed against each test group, trains. Gives C(n_groups, k_test) splits and
    k_test * C / n_groups full backtest paths instead of one."""
    t0v = _utc_ns(t0)
    t1v = _utc_ns(t1)
    n = len(t0v)
    emb = int(math.ceil(n * embargo))
    groups = np.array_split(np.arange(n), n_groups)
    for combo in itertools.combinations(range(n_groups), k_test):
        bad = np.zeros(n, dtype=bool)
        test = np.concatenate([groups[g] for g in combo])
        for g in combo:
            idx = groups[g]
            bad |= _overlaps(t0v, t1v, t0v[idx[0]], t1v[idx].max())
            bad[idx[-1] + 1:min(n, idx[-1] + 1 + emb)] = True
        bad[test] = True
        yield np.flatnonzero(~bad), test, combo


def cpcv_n_paths(n_groups: int, k_test: int) -> int:
    return k_test * math.comb(n_groups, k_test) // n_groups


# ---------------------------------------------------------------- PBO


def pbo_cscv(returns: pd.DataFrame | np.ndarray, n_blocks: int = 16) -> dict[str, Any]:
    """Probability of backtest overfitting for "pick the best in-sample" over the columns of `returns`
    (rows = periods, e.g. days; columns = strategies / parameter sets / models, all on the same periods).

    The rows are cut into `n_blocks` blocks; for each half/half choice of blocks the column with the best
    in-sample Sharpe is located in the out-of-sample ranking. PBO = share of choices where it lands at or
    below the OOS median."""
    m = np.asarray(returns, dtype=float)
    m = np.nan_to_num(m)
    t, n = m.shape
    if n < 2:
        raise ValueError("PBO needs at least two candidates")
    n_blocks -= n_blocks % 2
    if t < n_blocks * 2:
        raise ValueError("too few periods for the number of blocks")
    blocks = np.array_split(np.arange(t), n_blocks)
    cnt = np.array([len(b) for b in blocks], dtype=float)
    s1 = np.stack([m[b].sum(axis=0) for b in blocks])  # blocks x n
    s2 = np.stack([(m[b] ** 2).sum(axis=0) for b in blocks])

    def sharpe(sel: np.ndarray) -> np.ndarray:
        k = cnt[sel].sum()
        mu = s1[sel].sum(axis=0) / k
        var = s2[sel].sum(axis=0) / k - mu ** 2
        sd = np.sqrt(np.maximum(var, 0.0))
        return np.where(sd > 0, mu / np.where(sd > 0, sd, 1.0), 0.0)

    logits = []
    degradation = []
    all_idx = np.arange(n_blocks)
    for combo in itertools.combinations(range(n_blocks), n_blocks // 2):
        is_sel = np.array(combo)
        oos_sel = np.setdiff1d(all_idx, is_sel)
        sr_is, sr_oos = sharpe(is_sel), sharpe(oos_sel)
        best = int(np.argmax(sr_is))
        rank = (sr_oos < sr_oos[best]).sum() + 0.5 * ((sr_oos == sr_oos[best]).sum() - 1) + 1  # 1..n
        w = rank / (n + 1)
        logits.append(math.log(w / (1 - w)))
        degradation.append((float(sr_is[best]), float(sr_oos[best])))
    lg = np.array(logits)
    d = np.array(degradation)
    slope = float(np.polyfit(d[:, 0], d[:, 1], 1)[0]) if len(d) > 2 and d[:, 0].std() > 0 else None
    return {
        "pbo": float((lg <= 0).mean()),
        "n_candidates": n,
        "n_combinations": len(lg),
        "median_logit": float(np.median(lg)),
        "oos_loss_share": float((d[:, 1] < 0).mean()),  # best-in-sample lost money out of sample
        "degradation_slope": slope,  # OOS Sharpe per unit of IS Sharpe; ~1 = no decay, <=0 = pure noise
    }


# ---------------------------------------------------------------- Deflated Sharpe


def expected_max_sharpe(n_trials: int, sharpe_var: float) -> float:
    """Best Sharpe (per period) expected among `n_trials` zero-skill strategies whose Sharpes vary by
    `sharpe_var`."""
    if n_trials < 2 or sharpe_var <= 0:
        return 0.0
    a = _N.inv_cdf(1 - 1 / n_trials)
    b = _N.inv_cdf(1 - 1 / (n_trials * math.e))
    return math.sqrt(sharpe_var) * ((1 - EULER_GAMMA) * a + EULER_GAMMA * b)


def probabilistic_sharpe(returns: np.ndarray | pd.Series, benchmark: float = 0.0) -> float | None:
    """P(true per-period Sharpe > benchmark) given the sample length, skew and kurtosis of the returns."""
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    n = len(r)
    if n < 3:
        return None
    sd = r.std(ddof=1)
    if sd == 0:
        return None
    sr = r.mean() / sd
    z = (r - r.mean()) / r.std(ddof=0)
    skew = float((z ** 3).mean())
    kurt = float((z ** 4).mean())
    den = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if den <= 0:
        return None
    return float(_N.cdf((sr - benchmark) * math.sqrt(n - 1) / math.sqrt(den)))


def deflated_sharpe(returns: np.ndarray | pd.Series, n_trials: int, trial_sharpes: list[float] | None = None
                    ) -> dict[str, Any]:
    """Deflated Sharpe ratio: PSR against the max Sharpe expected from `n_trials` tries by luck. `trial_sharpes`
    are the per-period Sharpes of all tried variants (their variance sets the bar); without them the bar uses
    the textbook variance 1/T of a zero-skill Sharpe estimate."""
    r = np.asarray(returns, dtype=float)
    r = r[~np.isnan(r)]
    n = len(r)
    if trial_sharpes and len(trial_sharpes) > 1:
        var = float(np.var(trial_sharpes, ddof=1))
    else:
        var = 1.0 / max(n, 1)
    sr0 = expected_max_sharpe(n_trials, var)
    sd = r.std(ddof=1) if n > 1 else 0.0
    return {
        "dsr": probabilistic_sharpe(r, sr0),
        "psr": probabilistic_sharpe(r, 0.0),
        "sharpe_annual": float(r.mean() / sd * math.sqrt(365)) if sd > 0 else None,
        "bar_sharpe_annual": sr0 * math.sqrt(365),
        "n_trials": n_trials,
    }


# ---------------------------------------------------------------- verdict


def robust_verdict(base_verdict: str, v: dict[str, Any]) -> tuple[str, list[str]]:
    """Stage-1 verdict: the existing OOS verdict, downgraded when an overfitting check fails.
    PASS needs all checks; a failed check turns PASS into WATCH; REJECT stays REJECT."""
    why: list[str] = []
    dsr = (v.get("deflated") or {}).get("dsr")
    if dsr is None or dsr < MIN_DSR:
        why.append(f"Deflated Sharpe {dsr:.2f} < {MIN_DSR}" if dsr is not None else "Deflated Sharpe: нет данных")
    wf = (v.get("walk_forward") or {}).get("positive_share")
    if wf is None or wf < MIN_WF_POSITIVE:
        why.append(f"walk-forward: в плюсе {wf:.0%} окон < {MIN_WF_POSITIVE:.0%}" if wf is not None
                   else "walk-forward: нет сделок в окнах")
    pbo = (v.get("pbo") or {}).get("pbo")
    if pbo is not None and pbo > MAX_PBO:
        why.append(f"PBO {pbo:.0%} > {MAX_PBO:.0%}")
    stress = v.get("cost_stress_net_pnl")
    if stress is not None and stress <= 0:
        why.append(f"при издержках ×{COST_STRESS} убыток")
    if base_verdict == "REJECT":
        return "REJECT", why
    if why:
        return "WATCH", why
    return base_verdict, ["прошла проверки на переобучение"]

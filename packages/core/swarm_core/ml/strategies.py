"""ML strategies for the Lab (stage 4 of docs/ml-rl-plan.md), FreqAI-style.

The model itself is the strategy: on every closed 1h bar it estimates, for a long and for a short, the chance
that a 2 x ATR14 target is hit before a 1 x ATR14 stop within 24 bars (the triple-barrier labels of stage 2,
same execution and costs as the Lab). It enters the side whose chance is at least `THRESHOLD`; the stop, the
target and a 24-bar time stop are those of the label, so the backtest trades exactly what the model learned.

Self-adaptive retraining as in FreqAI: the model is refit every `RETRAIN_DAYS` on the last `TRAIN_DAYS` of
the symbol's history; a training row is used only once its label is known (label end + 1 day embargo before
the refit). The `_di` variant adds FreqAI's dissimilarity index: a bar whose features are far from everything
the model was trained on (nearest training row farther than `DI_MAX` x the average distance between training
rows) is not traded.

All rules and parameters were fixed before the first run on the data, and both variants count as trials in
the Deflated Sharpe. These strategies need LightGBM (`ml` extra); they are run by `python -m swarm_core.ml
strategies`, not by the nightly lab job, and are not offered for live trading until one passes.
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np
import pandas as pd
import talib

from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars
from swarm_core.ml import features as F
from swarm_core.ml.labels import Barriers, atr_labels

TRAIN_DAYS = 365
RETRAIN_DAYS = 30
EMBARGO = pd.Timedelta(days=1)
MIN_TRAIN_ROWS = 24 * 180
THRESHOLD = 0.40  # TP 2 ATR / SL 1 ATR: break-even near 1/3 before costs; the model must be clearly above it
DI_MAX = 1.0
DI_SAMPLE = 1500
BARRIERS = Barriers(tp_atr=2.0, sl_atr=1.0, horizon=24)
PARAMS = dict(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100, subsample=0.8,
              subsample_freq=1, colsample_bytree=0.7, reg_lambda=5.0, verbose=-1)


def feature_columns(cols: list[str]) -> list[str]:
    """As the live ML filter: no taker-buy share (absent in Bybit candles) and no funding."""
    return [c for c in cols if "buy_share" not in c and not c.startswith("funding")]


def dissimilarity(train: np.ndarray, test: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """FreqAI DI: distance to the nearest training row / mean distance between training rows (standardized)."""
    mu, sd = np.nanmean(train, 0), np.nanstd(train, 0)
    sd[sd == 0] = 1.0
    a = np.nan_to_num((train - mu) / sd)
    b = np.nan_to_num((test - mu) / sd)
    if len(a) > DI_SAMPLE:
        a = a[rng.choice(len(a), DI_SAMPLE, replace=False)]
    aa = (a * a).sum(1)
    d_train = np.sqrt(np.maximum(aa[:, None] + aa[None, :] - 2 * a @ a.T, 0))
    avg = d_train[np.triu_indices(len(a), 1)].mean()
    bb = (b * b).sum(1)
    d = np.sqrt(np.maximum(bb[:, None] + aa[None, :] - 2 * b @ a.T, 0))
    return d.min(1) / avg


class MLStrategy(LabStrategy):
    code = "ml_lgb_tb"
    name = "LightGBM triple-barrier (1h, rolling retrain)"
    source = "swarm_core/ml/strategies.py (ideas: FreqAI, de Prado 'Advances in Financial ML')"
    license = "own code"
    timeframe = "1h"
    sides = "both"
    warmup = 24 * 30
    exits = ExitRules(time_stop_bars=BARRIERS.horizon)
    summary = ("LightGBM на признаках 1h/4h/1d оценивает шанс «2 ATR цели раньше 1 ATR стопа за 24 часа» для лонга и "
               "шорта; вход, если шанс ≥ 40%. Переобучение каждые 30 дней на последних 365 днях.")
    use_di: ClassVar[bool] = False
    fixed_timeframe: ClassVar[bool] = True

    def scores(self, data: Data) -> pd.DataFrame:
        """p_long, p_short (NaN before the first model) and di for every 1h bar."""
        import lightgbm as lgb

        df = self.frame(data)
        base = data.get(data.base_tf)
        feats = F.build(base, data.base_tf, "1h").reindex(df.index)
        cols = feature_columns(list(feats.columns))
        X = feats[cols].to_numpy(float)
        lab = atr_labels(df, "1h", BARRIERS)
        out = pd.DataFrame({"p_long": np.nan, "p_short": np.nan, "di": np.nan}, index=df.index)
        idx = df.index
        rng = np.random.default_rng(11)
        first = idx[0] + pd.Timedelta(days=180)
        t = first.normalize()
        while t <= idx[-1]:
            t_end = t + pd.Timedelta(days=RETRAIN_DAYS)
            test = np.flatnonzero((idx >= t) & (idx < t_end))
            if len(test):
                win = (idx >= t - pd.Timedelta(days=TRAIN_DAYS)) & (idx < t)
                for side in ("long", "short"):
                    known = win & (lab[f"t1_{side}"] <= t - EMBARGO).to_numpy()
                    tr = np.flatnonzero(known)
                    if len(tr) < MIN_TRAIN_ROWS:
                        continue
                    y = (lab[f"y_{side}"].to_numpy()[tr] == 1).astype(int)
                    m = lgb.LGBMClassifier(**PARAMS, random_state=7)
                    m.fit(pd.DataFrame(X[tr], columns=cols), y)
                    out.iloc[test, out.columns.get_loc(f"p_{side}")] = m.predict_proba(
                        pd.DataFrame(X[test], columns=cols))[:, 1]
                    if self.use_di and side == "long":
                        out.iloc[test, out.columns.get_loc("di")] = dissimilarity(X[tr], X[test], rng)
            t = t_end
        return out

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        n = len(df)
        sc = self.scores(data)
        c = df["close"].to_numpy(float)
        a = talib.ATR(df["high"].to_numpy(float), df["low"].to_numpy(float), c, 14)
        pl, ps = sc["p_long"].to_numpy(), sc["p_short"].to_numpy()
        ok = np.ones(n, bool) if not self.use_di else (sc["di"].to_numpy() <= DI_MAX)
        orders = []
        for i in range(n - 1):
            if not (a[i] > 0) or not ok[i]:
                continue
            long_ok = pl[i] >= THRESHOLD and not (ps[i] > pl[i])
            short_ok = ps[i] >= THRESHOLD and not (pl[i] >= ps[i])
            if not (long_ok or short_ok):
                continue
            s = 1 if long_ok else -1
            orders.append(Order(i=i, side=s, sl=c[i] - s * BARRIERS.sl_atr * a[i],
                                tp=c[i] + s * BARRIERS.tp_atr * a[i], tag="ml"))
        return Plan(orders=orders, exit_long=no_bars(n), exit_short=no_bars(n), flat=no_bars(n),
                    extra={"scores": sc})


class MLStrategyDI(MLStrategy):
    code = "ml_lgb_tb_di"
    name = "LightGBM triple-barrier + dissimilarity index"
    summary = MLStrategy.summary + " Не торгует, если рынок не похож на обучающие данные (индекс непохожести > 1)."
    use_di = True
    variant_of = "ml_lgb_tb"
    improvement = "пропуск баров, непохожих на обучающие данные (FreqAI DI)"


ML_STRATEGIES: list[type[LabStrategy]] = [MLStrategy, MLStrategyDI]


def run(symbols: list[str] | None = None, n_prior_trials: int = 60, out: Any = None) -> dict[str, Any]:
    """Backtest both strategies on the Lab data, with the Lab's verdict and the stage-1 checks."""
    import json
    from pathlib import Path

    from swarm_core.lab import data as D
    from swarm_core.lab import runner as R
    from swarm_core.lab import validation as V

    symbols = symbols or R.SYMBOLS
    frames = {s: D.load(s, "5m") for s in symbols}
    frames = {s: f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < R.END)] for s, f in frames.items()}
    results = [R.summarize(R.run_strategy(cls(), frames), symbols) for cls in ML_STRATEGIES]
    doc = R.document(results, [], symbols, None)
    # Deflated Sharpe against everything tried so far (58 rule strategies, 2 filter runs, these), not just 2
    n_trials = n_prior_trials + len(results)
    for row, r in zip(doc["strategies"], results, strict=True):
        t0, vals = r["_daily"]
        daily = pd.Series(vals, index=pd.date_range(pd.Timestamp(t0), periods=len(vals), freq="D"))
        val = row["validation"]
        val["deflated"] = V.deflated_sharpe(daily[daily.index >= R.OOS_START].to_numpy(), n_trials=n_trials)
        v, why = V.robust_verdict(row["verdict_basic"], val)
        row["verdict"] = v
        row["verdict_reasons"] = (row["verdict_reasons_basic"] + why) if row["verdict_basic"] == "REJECT" else why
        o = row["out_of_sample"]
        print(f"{row['code']:16} {v:6} OOS n={o['trades']:5} PF={o['profit_factor'] or 0:5.2f} "
              f"net={o['net_pnl']:+10.0f} DD={o['max_drawdown']:.1%} SR={o['sharpe'] or 0:+.2f} "
              f"DSR={val['deflated'].get('dsr') or 0:.2f} WF+={val['walk_forward'].get('positive_share') or 0:.0%} "
              f"PBO={(val.get('pbo') or {}).get('pbo')}", flush=True)
    doc["n_trials_total"] = n_trials
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return doc

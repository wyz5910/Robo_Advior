import numpy as np
from scipy.optimize import minimize

from market_data import TICKERS


TRADING_DAYS = 252
LOOKBACK = 252
MAX_WEIGHT = 0.40
TAU = 0.05
VIEW_CONFIDENCE = 0.5
MARKET_RISK_AVERSION = 2.5


def estimates(prices):
    returns = prices.pct_change(fill_method=None).dropna().tail(LOOKBACK)
    if len(returns) < LOOKBACK:
        raise ValueError("估計配置至少需要 253 個共同交易日。")
    historical = returns.mean().to_numpy() * TRADING_DAYS
    covariance = returns.cov().to_numpy() * TRADING_DAYS
    covariance = (covariance + covariance.T) / 2
    covariance += np.eye(len(TICKERS)) * 1e-8

    market_weights = np.full(len(TICKERS), 1 / len(TICKERS))
    prior = MARKET_RISK_AVERSION * covariance @ market_weights

    views = np.clip(historical * 0.5, -0.30, 0.30)
    tau_cov = TAU * covariance
    omega = np.diag(np.diag(tau_cov) * (1 - VIEW_CONFIDENCE) / VIEW_CONFIDENCE)
    posterior = prior + tau_cov @ np.linalg.solve(tau_cov + omega, views - prior)
    correlation = returns.corr().to_numpy()
    return {
        "historical": historical,
        "covariance": covariance,
        "correlation": correlation,
        "prior": prior,
        "views": views,
        "posterior": posterior,
    }


def optimise(expected, covariance, risk_aversion, max_weight=MAX_WEIGHT):
    means = np.asarray(expected, dtype=float)
    cov = np.asarray(covariance, dtype=float)
    count = len(TICKERS)
    if len(means) != count or cov.shape != (count, count):
        raise ValueError("資產期望報酬或共變數維度不正確。")
    if not np.isfinite(risk_aversion) or risk_aversion <= 0:
        raise ValueError("風險參數必須大於零。")
    if not 0 < max_weight <= 1 or max_weight * count < 1 - 1e-9:
        raise ValueError("單一資產上限無效，無法配置滿倉。")

    bounds = [(0.0, max_weight)] * count
    budget = {"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)}
    result = minimize(
        lambda w: float(0.5 * risk_aversion * (w @ cov @ w) - w @ means),
        np.full(count, 1.0 / count),
        method="SLSQP",
        bounds=bounds,
        constraints=[budget],
        options={"maxiter": 1000, "ftol": 1e-10},
    )
    if not result.success:
        raise ValueError("無法計算符合限制的投資組合：" + result.message)

    weights = np.clip(result.x, 0.0, max_weight)
    total = float(weights.sum())
    if total <= 0:
        raise ValueError("投資組合權重總和為零。")
    weights = weights / total
    if abs(float(weights.sum()) - 1.0) > 1e-6 or float(weights.max()) > max_weight + 1e-6:
        raise ValueError("投資組合不符合配置限制。")
    return weights


def portfolio_result(model, stats, risk_aversion, max_weight=MAX_WEIGHT):
    expected = stats["posterior"] if model == "BL" else stats["historical"]
    cov = np.asarray(stats["covariance"], dtype=float)
    weights = optimise(expected, cov, risk_aversion, max_weight)
    hist_means = np.asarray(stats["historical"], dtype=float)
    exp_means = np.asarray(expected, dtype=float)
    return {
        "weights": dict(zip(TICKERS, map(float, weights))),
        "estimate_return": float(weights @ exp_means),
        "historical_return": float(weights @ hist_means),
        "volatility": float(np.sqrt(max(float(weights @ cov @ weights), 0.0))),
    }


def efficient_frontier(stats, max_weight=MAX_WEIGHT):
    means = np.asarray(stats["historical"], dtype=float)
    cov = np.asarray(stats["covariance"], dtype=float)
    count = len(TICKERS)
    if max_weight * count < 1 - 1e-9:
        raise ValueError("單一 ETF 上限太低，無法全部投入。")

    bounds = [(0.0, max_weight)] * count
    mvp = minimum_variance_portfolio(stats, max_weight)
    lowest = float(mvp["return"])

    best = np.zeros(count)
    remaining = 1.0
    for i in np.argsort(-means):
        amount = min(max_weight, remaining)
        best[i] = amount
        remaining -= amount
    highest = float(best @ means)
    if highest < lowest:
        lowest, highest = highest, lowest

    init_w = np.full(count, 1.0 / count)
    frontier = []
    for target in np.linspace(lowest, highest, 26):
        result = minimize(
            lambda w: float(w @ cov @ w),
            init_w,
            method="SLSQP",
            bounds=bounds,
            constraints=[
                {"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)},
                {"type": "eq", "fun": lambda w, t=target: float(w @ means - t)},
            ],
            options={"maxiter": 1000, "ftol": 1e-10},
        )
        if result.success and abs(float(result.x @ means) - target) < 1e-5:
            frontier.append({"x": float(np.sqrt(max(float(result.fun), 0.0))), "y": float(target)})
    return frontier


def minimum_variance_portfolio(stats, max_weight=MAX_WEIGHT):
    covariance = np.asarray(stats["covariance"], dtype=float)
    count = len(TICKERS)
    if max_weight * count < 1 - 1e-9:
        raise ValueError("單一 ETF 上限太低，無法全部投入。")
    result = minimize(
        lambda w: float(w @ covariance @ w),
        np.full(count, 1.0 / count),
        method="SLSQP",
        bounds=[(0.0, max_weight)] * count,
        constraints=[{"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0)}],
        options={"maxiter": 1000, "ftol": 1e-10},
    )
    if not result.success:
        raise ValueError("無法計算最低變異數組合。")
    weights = np.clip(result.x, 0.0, max_weight)
    weights = weights / float(weights.sum())
    return {
        "weights": dict(zip(TICKERS, map(float, weights))),
        "return": float(weights @ np.asarray(stats["historical"], dtype=float)),
        "volatility": float(np.sqrt(max(float(result.fun), 0.0))),
    }

"""Portfolio analytics for the Robo-Advisor.

Uses Black-Litterman posterior returns with per-asset weight caps,
Monte Carlo simulation points, and walk-forward backtesting.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

tickets = ["0050.TW", "0056.TW", "00662.TW", "00679B.TWO", "00878.TW", "00635U.TW"]
days = 252
risk = 0.015  # annual risk-free rate
RISK_AVERSION = 2.5
TAU = 0.05
RANDOM_SEED = 42

CAP_OPTIONS = (0.25, 0.30, 0.40, 0.50)
PROFILE_NAMES = {"conservative": "保守型", "moderate": "穩健型", "aggressive": "成長型"}
CONFIDENCE = {"conservative": 0.35, "moderate": 0.55, "aggressive": 0.75}

BASE_DIR = Path(__file__).resolve().parent
PRICE_FILE = BASE_DIR / "data" / "prices.csv"


def _load_returns():
    if not PRICE_FILE.exists():
        raise RuntimeError("找不到行情資料，請先執行 update_data.py")

    prices = pd.read_csv(PRICE_FILE, index_col=0, parse_dates=True)
    prices = prices.reindex(columns=tickets).apply(pd.to_numeric, errors="coerce").sort_index()
    if prices.index.has_duplicates or prices.index.isna().any():
        raise RuntimeError("行情日期有重複或格式錯誤")
    if (prices <= 0).any().any():
        raise RuntimeError("行情價格必須大於零")

    missing_assets = [ticker for ticker in tickets if prices[ticker].dropna().empty]
    if missing_assets:
        raise RuntimeError(f"以下資產沒有有效行情資料：{', '.join(missing_assets)}")

    log_returns = np.log(prices / prices.shift(1))
    returns = log_returns.replace([np.inf, -np.inf], np.nan).dropna(how="any")
    if returns.empty:
        raise RuntimeError("清理後沒有可用的報酬率資料")
    if not np.isfinite(returns.to_numpy()).all():
        raise RuntimeError("報酬率資料包含無效數值")

    return returns.sort_index()


def _regularize_covariance(covariance):
    covariance = np.asarray(covariance, dtype=float)
    covariance = (covariance + covariance.T) / 2
    min_eigenvalue = float(np.min(np.linalg.eigvalsh(covariance)))
    if min_eigenvalue <= 1e-10:
        covariance = covariance + np.eye(covariance.shape[0]) * (1e-8 - min_eigenvalue)
    return covariance


def _black_litterman(prior_returns, covariance, p_matrix, q_vector, confidence):
    tau_covariance = TAU * covariance
    view_covariance = p_matrix @ tau_covariance @ p_matrix.T
    omega = np.diag(np.diag(view_covariance) / float(confidence))

    precision_prior = np.linalg.pinv(tau_covariance)
    precision_views = np.linalg.pinv(omega)
    posterior_precision = precision_prior + p_matrix.T @ precision_views @ p_matrix
    posterior_covariance = np.linalg.pinv(posterior_precision)
    posterior_returns = posterior_covariance @ (
        precision_prior @ prior_returns + p_matrix.T @ precision_views @ q_vector
    )
    return np.asarray(posterior_returns, dtype=float)


def _portfolio_metrics(weights, expected_returns, covariance):
    portfolio_return = float(weights @ expected_returns)
    variance = float(weights @ covariance @ weights)
    volatility = float(np.sqrt(max(variance, 0.0)))
    sharpe = (portfolio_return - risk) / volatility if volatility > 1e-12 else 0.0
    return portfolio_return, volatility, float(sharpe)


def _view_definitions():
    index = {ticker: position for position, ticker in enumerate(tickets)}
    p_matrix = np.zeros((3, len(tickets)))
    p_matrix[0, index["0050.TW"]] = 1
    p_matrix[0, index["0056.TW"]] = -1
    p_matrix[1, index["00662.TW"]] = 1
    p_matrix[1, index["00679B.TWO"]] = -1
    p_matrix[2, index["0056.TW"]] = 1
    q_vector = np.array([0.02, 0.015, 0.04], dtype=float)
    views = [
        {"description": "0050.TW 相對 0056.TW 的超額報酬", "value": 0.02, "type": "相對觀點"},
        {"description": "00662.TW 相對 00679B.TWO 的超額報酬", "value": 0.015, "type": "相對觀點"},
        {"description": "0056.TW 的絕對年化報酬", "value": 0.04, "type": "絕對觀點"},
    ]
    return p_matrix, q_vector, views


def _capped_allocation(expected_returns, covariance, profile, max_weight):
    expected_returns = np.asarray(expected_returns, dtype=float)
    covariance = _regularize_covariance(covariance)
    n = len(expected_returns)
    if profile not in PROFILE_NAMES or max_weight > 1.0 or n * max_weight < 1:
        raise ValueError("配置條件不正確")

    bounds = [(0.0, max_weight)] * n
    start = np.full(n, 1.0 / n)
    budget = {"type": "eq", "fun": lambda w: float(w.sum() - 1)}
    options = {"maxiter": 1000, "ftol": 1e-10}
    variance = lambda w: float(w @ covariance @ w)

    low = minimize(variance, start, method="SLSQP", bounds=bounds, constraints=[budget], options=options)
    if not low.success:
        raise RuntimeError("無法在分散限制下計算最低波動配置")

    if profile == "conservative":
        result = low
    elif profile == "moderate":
        def negative_sharpe(w):
            r, v, _ = _portfolio_metrics(w, expected_returns, covariance)
            return -(r - risk) / max(v, 1e-12)
        result = minimize(negative_sharpe, start, method="SLSQP", bounds=bounds, constraints=[budget], options=options)
    else:
        remaining = 1.0
        max_weights = np.zeros(n)
        for i in np.argsort(-expected_returns):
            amount = min(max_weight, remaining)
            max_weights[i] = amount
            remaining -= amount
            if remaining <= 1e-12:
                break
        low_return = float(low.x @ expected_returns)
        highest_return = float(max_weights @ expected_returns)
        target = low_return + 0.75 * (highest_return - low_return)
        if abs(highest_return - low_return) < 1e-10:
            result = low
        else:
            initial = low.x * 0.25 + max_weights * 0.75
            constraints = [budget, {"type": "eq", "fun": lambda w: float(w @ expected_returns - target)}]
            result = minimize(variance, initial, method="SLSQP", bounds=bounds, constraints=constraints, options=options)

    if not result.success:
        raise RuntimeError("無法在分散限制下計算投資組合")

    w = np.asarray(result.x, dtype=float)
    if abs(w.sum() - 1) > 1e-6 or np.min(w) < -1e-7 or np.max(w) > max_weight + 1e-7:
        raise RuntimeError("投資組合未滿足分散條件")
    return w


def _portfolio_for_window(log_returns, profile, max_weight):
    if len(log_returns) < 30:
        raise ValueError("可用行情不足")
    cov = _regularize_covariance(log_returns.cov().to_numpy() * days)
    prior = risk + RISK_AVERSION * cov @ np.full(len(tickets), 1 / len(tickets))
    p, q, _ = _view_definitions()
    posterior = _black_litterman(prior, cov, p, q, CONFIDENCE[profile])
    weights = _capped_allocation(posterior, cov, profile, max_weight)
    expected, vol, sharpe = _portfolio_metrics(weights, posterior, cov)
    return {
        "name": PROFILE_NAMES[profile],
        "weights": dict(zip(tickets, map(float, weights))),
        "return": expected,
        "vol": vol,
        "sharpe": sharpe,
    }


def _monte_carlo_chart(historical_returns, covariance, cap=1.0, samples=1500):
    rng = np.random.default_rng(RANDOM_SEED)
    weights = rng.dirichlet(np.ones(len(tickets)), size=samples)
    sim_returns = weights @ historical_returns
    sim_vars = np.einsum("ij,jk,ik->i", weights, covariance, weights)
    sim_vols = np.sqrt(np.maximum(sim_vars, 0))

    points = [
        {"x": float(vol), "y": float(ret)}
        for vol, ret in zip(sim_vols, sim_returns)
    ]

    cov = _regularize_covariance(covariance)
    prior = risk + RISK_AVERSION * cov @ np.full(len(tickets), 1 / len(tickets))
    p, q, _ = _view_definitions()

    w_mvp = _capped_allocation(historical_returns, cov, "conservative", cap)
    r_mvp, v_mvp, _ = _portfolio_metrics(w_mvp, historical_returns, cov)

    w_max_sharpe = _capped_allocation(historical_returns, cov, "moderate", cap)
    r_ms, v_ms, _ = _portfolio_metrics(w_max_sharpe, historical_returns, cov)

    w_agg = _capped_allocation(historical_returns, cov, "aggressive", cap)
    r_agg, v_agg, _ = _portfolio_metrics(w_agg, historical_returns, cov)

    post_mod = _black_litterman(prior, cov, p, q, CONFIDENCE["moderate"])
    w_bl_mod = _capped_allocation(post_mod, cov, "moderate", cap)
    r_blm, v_blm, _ = _portfolio_metrics(w_bl_mod, historical_returns, cov)

    return {
        "simulated": points,
        "mvp": {"x": v_mvp, "y": r_mvp},
        "max_sharpe": {"x": v_ms, "y": r_ms},
        "aggressive": {"x": v_agg, "y": r_agg},
        "bl_moderate": {"x": v_blm, "y": r_blm},
    }


def mpt(default_cap=0.40):
    returns = _load_returns()
    historical_returns = returns.mean().to_numpy() * days
    covariance = _regularize_covariance(returns.cov().to_numpy() * days)
    prior_returns = risk + RISK_AVERSION * covariance @ np.full(len(tickets), 1 / len(tickets))
    p_matrix, q_vector, views = _view_definitions()

    posterior_returns = {
        profile: _black_litterman(prior_returns, covariance, p_matrix, q_vector, confidence)
        for profile, confidence in CONFIDENCE.items()
    }
    portfolios = {
        profile: _portfolio_for_window(returns, profile, default_cap)
        for profile in ("conservative", "moderate", "aggressive")
    }

    model_comparison = []
    for profile in ("conservative", "moderate", "aggressive"):
        mvo_w = _capped_allocation(historical_returns, covariance, profile, 1.0)
        mvo_r, mvo_v, mvo_s = _portfolio_metrics(mvo_w, historical_returns, covariance)

        bl_w = _capped_allocation(posterior_returns[profile], covariance, profile, 1.0)
        bl_r, bl_v, bl_s = _portfolio_metrics(bl_w, posterior_returns[profile], covariance)

        model_comparison.append({
            "name": PROFILE_NAMES[profile],
            "mvo": {"return": mvo_r, "vol": mvo_v, "sharpe": mvo_s},
            "bl": {"return": bl_r, "vol": bl_v, "sharpe": bl_s},
        })

    return {
        "portfolios": portfolios,
        "model_comparison": model_comparison,
        "prior_returns": {ticker: float(value) for ticker, value in zip(tickets, prior_returns)},
        "posterior_returns": {
            profile: {ticker: float(value) for ticker, value in zip(tickets, posterior)}
            for profile, posterior in posterior_returns.items()
        },
        "confidence_levels": CONFIDENCE,
        "views": views,
        "chart": _monte_carlo_chart(historical_returns, covariance, cap=1.0),
        "data_as_of": returns.index.max().strftime("%Y-%m-%d"),
        "random_seed": RANDOM_SEED,
    }


def personalized_portfolio(profile, max_weight):
    return _portfolio_for_window(_load_returns(), profile, max_weight)


def backtest_walk_forward(profile, max_weight, frequency_months=3, lookback=252):
    if frequency_months not in (3, 6, 12):
        raise ValueError("再平衡頻率不正確")
    log_returns = _load_returns().sort_index()
    if len(log_returns) <= lookback + 1:
        return None

    values = None
    points = []
    rebalances = 0
    next_date = None

    for i in range(lookback, len(log_returns)):
        current = log_returns.index[i]
        if values is None:
            historical = log_returns.iloc[i - lookback:i]
            p = _portfolio_for_window(historical, profile, max_weight)
            values = np.array([p["weights"][ticker] for ticker in tickets])
            baseline_date = log_returns.index[i - 1]
            points.append({"date": baseline_date.strftime("%Y-%m-%d"), "value": 1.0})
            rebalances = 1
            next_date = baseline_date + pd.DateOffset(months=frequency_months)

        simple = np.expm1(log_returns.iloc[i].to_numpy())
        values = values * (1.0 + simple)
        points.append({"date": current.strftime("%Y-%m-%d"), "value": float(values.sum())})

        if current >= next_date and i < len(log_returns) - 1:
            historical = log_returns.iloc[max(0, i - lookback + 1):i + 1]
            p = _portfolio_for_window(historical, profile, max_weight)
            weights = np.array([p["weights"][ticker] for ticker in tickets])
            values = float(values.sum()) * weights
            rebalances += 1
            next_date = current + pd.DateOffset(months=frequency_months)

    equity = np.array([p["value"] for p in points])
    running_max = np.maximum.accumulate(equity)
    drawdowns = (equity / running_max - 1.0).tolist()
    elapsed = (pd.Timestamp(points[-1]["date"]) - pd.Timestamp(points[0]["date"])).days
    annual = float(equity[-1] ** (365.25 / elapsed) - 1) if elapsed else None

    return {
        "start": points[0]["date"],
        "end": points[-1]["date"],
        "total_return": float(equity[-1] - 1),
        "annual_return": annual,
        "max_drawdown": float(np.min(drawdowns)),
        "rebalances": rebalances,
        "frequency_months": frequency_months,
        "points": points,
        "drawdowns": drawdowns,
    }

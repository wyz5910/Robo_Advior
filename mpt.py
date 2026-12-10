"""Portfolio analytics for the Robo-Advisor.

The module keeps the original long-only MVO portfolios and adds a complete
Black–Litterman workflow: market-equilibrium prior, investor views,
confidence-adjusted posterior returns, and a side-by-side model comparison.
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

BASE_DIR = Path(__file__).resolve().parent
PRICE_FILE = BASE_DIR / "data" / "prices.csv"


def _load_returns():
    if not PRICE_FILE.exists():
        raise RuntimeError("找不到行情資料，請先執行 update_data.py")

    prices = pd.read_csv(PRICE_FILE, index_col=0, parse_dates=True)
    prices = prices.reindex(columns=tickets).apply(pd.to_numeric, errors="coerce")

    missing_assets = [ticker for ticker in tickets if prices[ticker].dropna().empty]
    if missing_assets:
        raise RuntimeError(f"以下資產沒有有效行情資料：{', '.join(missing_assets)}")

    log_returns = np.log(prices / prices.shift(1))
    returns = log_returns.replace([np.inf, -np.inf], np.nan).dropna(how="any")
    if returns.empty:
        raise RuntimeError("清理後沒有可用的報酬率資料")
    if not np.isfinite(returns.to_numpy()).all():
        raise RuntimeError("報酬率資料包含無效數值")

    return returns


def _regularize_covariance(covariance):
    """Make covariance numerically safe for inversion and optimisation."""
    covariance = np.asarray(covariance, dtype=float)
    covariance = (covariance + covariance.T) / 2
    min_eigenvalue = float(np.min(np.linalg.eigvalsh(covariance)))
    if min_eigenvalue <= 1e-10:
        covariance = covariance + np.eye(covariance.shape[0]) * (1e-8 - min_eigenvalue)
    return covariance


def _black_litterman(prior_returns, covariance, p_matrix, q_vector, confidence):
    """Return BL posterior expected returns for one confidence level."""
    tau_covariance = TAU * covariance
    view_covariance = p_matrix @ tau_covariance @ p_matrix.T
    # Higher confidence means smaller observation error and a stronger view.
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


def _optimise_portfolios(expected_returns, covariance):
    """Build conservative, moderate and aggressive long-only portfolios."""
    expected_returns = np.asarray(expected_returns, dtype=float)
    covariance = _regularize_covariance(covariance)
    asset_count = len(expected_returns)
    initial_weights = np.full(asset_count, 1 / asset_count)
    bounds = [(0.0, 1.0)] * asset_count
    budget_constraint = {"type": "eq", "fun": lambda weights: weights.sum() - 1.0}

    def variance(weights):
        return float(weights @ covariance @ weights)

    def negative_sharpe(weights):
        portfolio_return, volatility, _ = _portfolio_metrics(
            weights, expected_returns, covariance
        )
        if volatility <= 1e-12:
            return 1e6
        return -(portfolio_return - risk) / volatility

    min_variance_result = minimize(
        variance,
        initial_weights,
        method="SLSQP",
        bounds=bounds,
        constraints=budget_constraint,
        options={"maxiter": 1000, "ftol": 1e-12},
    )
    if not min_variance_result.success:
        raise RuntimeError(f"最低變異數最佳化失敗：{min_variance_result.message}")

    max_sharpe_result = minimize(
        negative_sharpe,
        initial_weights,
        method="SLSQP",
        bounds=bounds,
        constraints=budget_constraint,
        options={"maxiter": 1000, "ftol": 1e-12},
    )
    if not max_sharpe_result.success:
        raise RuntimeError(f"最大夏普最佳化失敗：{max_sharpe_result.message}")

    min_variance_weights = min_variance_result.x
    min_variance_return, _, _ = _portfolio_metrics(
        min_variance_weights, expected_returns, covariance
    )
    target_return = min_variance_return + 0.75 * (
        float(np.max(expected_returns)) - min_variance_return
    )
    target_constraints = [
        budget_constraint,
        {"type": "eq", "fun": lambda weights: weights @ expected_returns - target_return},
    ]
    aggressive_result = minimize(
        variance,
        initial_weights,
        method="SLSQP",
        bounds=bounds,
        constraints=target_constraints,
        options={"maxiter": 1000, "ftol": 1e-12},
    )
    if not aggressive_result.success:
        aggressive_weights = np.eye(asset_count)[int(np.argmax(expected_returns))]
    else:
        aggressive_weights = aggressive_result.x

    raw_portfolios = {
        "conservative": ("保守型", min_variance_weights),
        "moderate": ("穩健型", max_sharpe_result.x),
        "aggressive": ("成長型", aggressive_weights),
    }
    portfolios = {}
    for profile, (name, weights) in raw_portfolios.items():
        portfolio_return, volatility, sharpe = _portfolio_metrics(
            weights, expected_returns, covariance
        )
        portfolios[profile] = {
            "name": name,
            "weights": {ticker: float(weight) for ticker, weight in zip(tickets, weights)},
            "return": portfolio_return,
            "vol": volatility,
            "sharpe": sharpe,
        }
    return portfolios


def _view_definitions():
    """Return transparent views used by the BL model."""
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


def mpt():
    returns = _load_returns()
    historical_returns = returns.mean().to_numpy() * days
    covariance = _regularize_covariance(returns.cov().to_numpy() * days)
    market_weights = np.full(len(tickets), 1 / len(tickets))

    # Equal-weight market proxy is used because the downloaded data does not
    # include reliable market-cap data for every ETF in the universe.
    prior_returns = risk + RISK_AVERSION * covariance @ market_weights
    p_matrix, q_vector, views = _view_definitions()
    confidence_levels = {"conservative": 0.35, "moderate": 0.55, "aggressive": 0.75}
    posterior_returns = {
        profile: _black_litterman(
            prior_returns, covariance, p_matrix, q_vector, confidence
        )
        for profile, confidence in confidence_levels.items()
    }

    mvo_portfolios = _optimise_portfolios(historical_returns, covariance)
    bl_portfolios = {
        profile: _optimise_portfolios(posterior, covariance)[profile]
        for profile, posterior in posterior_returns.items()
    }

    rng = np.random.default_rng(42)
    random_weights = rng.dirichlet(np.ones(len(tickets)), size=4000)
    simulated_returns = random_weights @ historical_returns
    simulated_variances = np.einsum("ij,jk,ik->i", random_weights, covariance, random_weights)
    simulated_volatility = np.sqrt(np.maximum(simulated_variances, 0))
    # 圖上的 BL 配置與其他組合都使用歷史報酬，方便比較。
    bl_moderate_weights = np.array([
        bl_portfolios["moderate"]["weights"][ticker] for ticker in tickets
    ])
    bl_historical_return, bl_historical_volatility, _ = _portfolio_metrics(
        bl_moderate_weights, historical_returns, covariance
    )

    chart_data = {
        "simulated": [
            {"x": float(volatility), "y": float(portfolio_return)}
            for volatility, portfolio_return in zip(simulated_volatility, simulated_returns)
        ],
        "mvp": {"x": mvo_portfolios["conservative"]["vol"], "y": mvo_portfolios["conservative"]["return"]},
        "max_sharpe": {"x": mvo_portfolios["moderate"]["vol"], "y": mvo_portfolios["moderate"]["return"]},
        "aggressive": {"x": mvo_portfolios["aggressive"]["vol"], "y": mvo_portfolios["aggressive"]["return"]},
        "bl_moderate": {"x": bl_historical_volatility, "y": bl_historical_return},
    }

    model_comparison = []
    for profile in ("conservative", "moderate", "aggressive"):
        model_comparison.append(
            {
                "profile": profile,
                "name": bl_portfolios[profile]["name"],
                "mvo": mvo_portfolios[profile],
                "bl": bl_portfolios[profile],
            }
        )

    return {
        "portfolios": bl_portfolios,
        "mvo_portfolios": mvo_portfolios,
        "bl_portfolios": bl_portfolios,
        "model_comparison": model_comparison,
        "prior_returns": {ticker: float(value) for ticker, value in zip(tickets, prior_returns)},
        "posterior_returns": {
            profile: {ticker: float(value) for ticker, value in zip(tickets, posterior)}
            for profile, posterior in posterior_returns.items()
        },
        "confidence_levels": confidence_levels,
        "views": views,
        "chart": chart_data,
        "data_as_of": returns.index.max().strftime("%Y-%m-%d"),
    }

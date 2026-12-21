"""Shared, validated model settings. All monetary inputs are in TWD."""
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ROBO_DATA_DIR", str(BASE_DIR / "data")))
PRICE_FILE = DATA_DIR / "prices.csv"
TRADING_DAYS = 252
LOOKBACK = 252
MIN_PRICE_ROWS = LOOKBACK + 1
MAX_DATA_AGE_DAYS = 7
TAIPEI = timezone(timedelta(hours=8))

ASSETS = {
    "0050.TW": {"name": "元大台灣50", "group": "equity"},
    "0056.TW": {"name": "元大高股息", "group": "equity"},
    "00662.TW": {"name": "富邦NASDAQ", "group": "equity"},
    "00679B.TWO": {"name": "元大美債20年", "group": "bond"},
    "00878.TW": {"name": "國泰永續高股息", "group": "equity"},
    "00635U.TW": {"name": "元大S&P黃金期貨", "group": "gold"},
}
TICKERS = list(ASSETS)
EQUITY_INDICES = [i for i, ticker in enumerate(TICKERS) if ASSETS[ticker]["group"] == "equity"]
CAP_OPTIONS = (0.25, 0.30, 0.40, 0.50)
PROFILES = {
    "conservative": {"name": "保守型", "cash": 0.60, "equity_cap": 0.20, "aversion": 20.0},
    "moderate": {"name": "穩健型", "cash": 0.20, "equity_cap": 0.55, "aversion": 8.0},
    "aggressive": {"name": "成長型", "cash": 0.05, "equity_cap": 0.80, "aversion": 3.0},
}


def today_taipei():
    return datetime.now(TAIPEI).date()


MODEL_CONFIG = {
    "risk_free_rate": 0.015, "market_risk_aversion": 2.5,
    "covariance_shrinkage": 0.15, "tau": 0.05,
    "commission_rate": 0.001425, "slippage_rate": 0.0005,
    "sell_tax_rate": 0.001, "minimum_commission": 20.0, "views": [],
    "max_trade_cost_ratio": 0.01,
}
MODEL_VERSION = "personalized-4.0"


def load_config():
    """Edit model assumptions here; code hash records any change."""
    import copy
    return copy.deepcopy(MODEL_CONFIG)


"""One validation path for downloaded and on-disk adjusted closing prices."""
import hashlib
import io
from dataclasses import dataclass

import numpy as np
import pandas as pd



class DataUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Snapshot:
    prices: pd.DataFrame
    returns: pd.DataFrame
    version: str
    as_of: str
    execution_prices: dict | None = None


def validate_prices(prices, *, today=None, require_fresh=True):
    today = today or today_taipei()
    if not isinstance(prices, pd.DataFrame) or prices.empty:
        raise DataUnavailable("行情來源沒有回傳資料")
    quote_columns = {"Close_" + ticker for ticker in TICKERS}
    if (not set(TICKERS).issubset(prices.columns) or set(prices.columns) - set(TICKERS) - quote_columns
            or prices.columns.has_duplicates):
        raise DataUnavailable("行情必須完整包含設定的六檔 ETF")
    quotes = prices.filter(items=["Close_" + ticker for ticker in TICKERS]).copy()
    if not quotes.empty:
        if set(quotes.columns) != quote_columns:
            raise DataUnavailable("收盤參考價格必須包含完整六檔 ETF")
        try:
            values = quotes.apply(pd.to_numeric, errors="raise").to_numpy(dtype=float)
        except (ValueError, TypeError) as exc:
            raise DataUnavailable("收盤參考價格格式不正確") from exc
        if not np.isfinite(values).all() or (values <= 0).any():
            raise DataUnavailable("收盤參考價格必須大於零且沒有缺值")
    prices = prices.reindex(columns=TICKERS).copy()
    try:
        index = pd.DatetimeIndex(pd.to_datetime(prices.index, format="ISO8601", errors="raise"))
        if index.tz is not None:
            index = index.tz_localize(None)
        if index.isna().any() or (index != index.normalize()).any() or index.has_duplicates:
            raise ValueError("invalid date")
        prices.index = index
        prices = prices.apply(pd.to_numeric, errors="raise").sort_index()
    except (ValueError, TypeError) as exc:
        raise DataUnavailable("行情日期或價格格式不正確") from exc
    if not np.isfinite(prices.to_numpy(dtype=float)).all() or (prices <= 0).any().any():
        raise DataUnavailable("行情價格必須是有限且大於零的數字，不可有缺值")
    if len(prices) < MIN_PRICE_ROWS:
        raise DataUnavailable(f"行情不足 {MIN_PRICE_ROWS} 筆共同交易日")
    if (prices.index.day_of_week >= 5).any():
        raise DataUnavailable("行情包含週末日期，請確認來源")
    age = (today - prices.index[-1].date()).days
    if age < 0:
        raise DataUnavailable("行情日期晚於台北今日日期")
    if require_fresh and age > MAX_DATA_AGE_DAYS:
        raise DataUnavailable(f"行情截至 {prices.index[-1]:%Y-%m-%d}，已超過 {MAX_DATA_AGE_DAYS} 個日曆天；暫停配置，請管理者更新資料")
    # Reject long gaps instead of silently treating multi-week returns as one day.
    if prices.index.to_series().diff().dt.days.dropna().max() > 20:
        raise DataUnavailable("共同行情中斷超過 20 天，請確認是否有資產下載失敗")
    returns = prices.pct_change(fill_method=None).iloc[1:]
    if not np.isfinite(returns.to_numpy()).all():
        raise DataUnavailable("報酬率包含無效數值")
    if (returns.abs() > 0.50).any().any():
        raise DataUnavailable("單日漲跌超過 50%，請先確認拆分、配息與資料品質")
    if not quotes.empty:
        quotes.index = pd.DatetimeIndex(pd.to_datetime(quotes.index)).tz_localize(None).normalize()
        latest = quotes.loc[prices.index[-1]]
        prices.attrs["execution_prices"] = {t: float(latest["Close_" + t]) for t in TICKERS}
        prices.attrs["execution_frame"] = quotes.reindex(prices.index)
    return prices


def load_snapshot(*, require_fresh=True, today=None):
    try:
        payload = PRICE_FILE.read_bytes()
        prices = pd.read_csv(io.BytesIO(payload), index_col=0)
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise DataUnavailable("無法讀取行情，請管理者執行 update_data.py") from exc
    prices = validate_prices(prices, today=today, require_fresh=require_fresh)
    return Snapshot(prices, prices.pct_change(fill_method=None).iloc[1:],
                    hashlib.sha256(payload).hexdigest(), prices.index[-1].strftime("%Y-%m-%d"),
                    prices.attrs.get("execution_prices"))
"""Constrained allocation and walk-forward simulation, using simple returns."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize

# Compatibility with the original import name.
tickets = TICKERS


def regularize_covariance(covariance, shrinkage):
    covariance = np.asarray(covariance, dtype=float)
    covariance = (covariance + covariance.T) / 2
    covariance = (1 - shrinkage) * covariance + shrinkage * np.diag(np.diag(covariance))
    smallest = float(np.linalg.eigvalsh(covariance).min())
    covariance += np.eye(len(covariance)) * max(1e-10 - smallest, 0)
    return covariance


def black_litterman(prior, covariance, config):
    """Views describe total annual simple returns; confidence is per view."""
    if not config["views"]:
        return prior.copy()
    p = np.array([[view["weights"].get(ticker, 0.0) for ticker in TICKERS]
                  for view in config["views"]], dtype=float)
    q = np.array([view["return"] for view in config["views"]])
    confidence = np.array([view["confidence"] for view in config["views"]])
    tau_cov = config["tau"] * covariance
    diagonal = np.diag(p @ tau_cov @ p.T) * (1 - confidence) / confidence
    omega = np.diag(np.maximum(diagonal, 1e-12))
    return prior + tau_cov @ p.T @ np.linalg.solve(p @ tau_cov @ p.T + omega, q - p @ prior)


def estimates(returns, config):
    if len(returns) < LOOKBACK:
        raise ValueError("估計配置至少需要 252 筆日報酬")
    window = returns.iloc[-LOOKBACK:]
    covariance = regularize_covariance(window.cov().to_numpy() * TRADING_DAYS,
                                      config["covariance_shrinkage"])
    historical = window.mean().to_numpy() * TRADING_DAYS
    prior = config["risk_free_rate"] + config["market_risk_aversion"] * covariance @ np.full(len(TICKERS), 1 / len(TICKERS))
    return historical, covariance, prior, black_litterman(prior, covariance, config)


def allocate(expected, covariance, profile, cap, config):
    if (not isinstance(profile, dict) and profile not in PROFILES) or cap not in CAP_OPTIONS:
        raise ValueError("配置設定不正確")
    policy = profile if isinstance(profile, dict) else PROFILES[profile]
    invested = 1 - policy["cash"]
    if invested <= 1e-12:
        return np.r_[np.zeros(len(TICKERS)), 1.0]
    # A feasible deterministic starting point: spread the equity sleeve, then bond and gold.
    start = np.zeros(len(TICKERS))
    start[EQUITY_INDICES] = policy["equity_cap"] / len(EQUITY_INDICES)
    remaining = invested - start.sum()
    start[3] = min(cap, remaining)
    start[5] = remaining - start[3]
    bounds = [(0, cap)] * len(TICKERS)
    constraints = [
        {"type": "eq", "fun": lambda w: w.sum() - invested},
        {"type": "ineq", "fun": lambda w: policy["equity_cap"] - w[EQUITY_INDICES].sum()},
    ]
    def objective(w):
        variance = float(w @ covariance @ w)
        if not isinstance(profile, dict) and profile == "conservative":
            return variance
        # A tiny strict convexity term gives a stable tie-break for equal assets.
        return policy["aversion"] * variance / 2 - float(w @ expected) + 1e-8 * float(w @ w)
    result = minimize(objective, start, method="SLSQP", bounds=bounds,
                      constraints=constraints, options={"maxiter": 500, "ftol": 1e-11})
    weights = np.asarray(result.x, dtype=float)
    if (not result.success or not np.isfinite(weights).all()
            or abs(weights.sum() - invested) > 1e-7 or weights.min() < -1e-8
            or weights.max() > cap + 1e-7 or weights[EQUITY_INDICES].sum() > policy["equity_cap"] + 1e-7):
        raise RuntimeError("無法求得符合限制的配置，暫停建議")
    weights = np.maximum(weights, 0.0)
    weights *= invested / weights.sum()
    if "volatility_target" in policy:
        volatility = float(np.sqrt(max(weights @ covariance @ weights, 0)))
        multiplier = min(1.0, policy["volatility_target"] / max(volatility, 1e-12))
        weights *= multiplier
    return np.r_[weights, 1.0 - float(weights.sum())]


def metrics(weights, expected, covariance, config):
    annual = float(weights[:-1] @ expected + weights[-1] * config["risk_free_rate"])
    volatility = float(np.sqrt(max(weights[:-1] @ covariance @ weights[:-1], 0)))
    return {"return": annual, "vol": volatility,
            "sharpe": (annual - config["risk_free_rate"]) / volatility if volatility > 1e-12 else None}


def portfolio_for_window(returns, profile, cap, config):
    historical, covariance, prior, posterior = estimates(returns, config)
    weights = allocate(posterior, covariance, profile, cap, config)
    mvo_weights = allocate(historical, covariance, profile, cap, config)
    return {
        "name": (profile if isinstance(profile, dict) else PROFILES[profile])["name"], "weights": dict(zip(TICKERS + ["CASH"], map(float, weights))),
        **metrics(weights, posterior, covariance, config),
        "equity_weight": float(weights[EQUITY_INDICES].sum()),
        "prior_returns": dict(zip(TICKERS, map(float, prior))),
        "posterior_returns": dict(zip(TICKERS, map(float, posterior))),
        "comparison": {"mvo": metrics(mvo_weights, historical, covariance, config),
                       "bl": metrics(weights, posterior, covariance, config)},
        "estimation_start": returns.iloc[-LOOKBACK:].index[0].strftime("%Y-%m-%d"),
        "chart": monte_carlo_chart(historical, covariance, weights, profile, cap, config),
    }


def monte_carlo_chart(historical, covariance, chosen, profile, cap, config):
    policy = profile if isinstance(profile, dict) else PROFILES[profile]
    rng = np.random.default_rng(42)
    candidates = rng.dirichlet(np.ones(len(TICKERS)), size=12000) * (1 - chosen[-1])
    candidates = candidates[(candidates.max(axis=1) <= cap) &
                            (candidates[:, EQUITY_INDICES].sum(axis=1) <= policy["equity_cap"])][:600]
    points = [{"x": float(np.sqrt(w @ covariance @ w)),
               "y": float(w @ historical + chosen[-1] * config["risk_free_rate"])} for w in candidates]
    selected = metrics(chosen, historical, covariance, config)
    return {"simulated": points, "selected": {"x": selected["vol"], "y": selected["return"]}}


def trade_cost(current, target, config, *, minimum=False):
    """Costs on traded ETF value, excluding CASH. Rates are assumptions."""
    differences = np.asarray(target)[:len(TICKERS)] - np.asarray(current)[:len(TICKERS)]
    amounts = np.abs(differences)
    commissions = amounts * config["commission_rate"]
    if minimum:
        commissions = np.where(amounts > 0.005, np.maximum(commissions, config["minimum_commission"]), 0)
    return float(commissions.sum() + amounts.sum() * config["slippage_rate"] +
                 np.maximum(-differences, 0).sum() * config["sell_tax_rate"])


def rebalance_plan(holdings, new_cash, weights, config):
    weights = np.asarray(weights, dtype=float)
    current = np.array([holdings.get(ticker, 0.0) for ticker in TICKERS + ["CASH"]])
    available = float(current.sum() + new_cash)
    if available <= 0:
        return None
    # Subtract costs before assigning the target, preserving the cash budget.
    net = available
    for _ in range(100):
        cost = trade_cost(current, net * weights, config, minimum=True)
        updated = available - cost
        if updated <= 0:
            return {"unaffordable": True}
        if abs(updated - net) < 0.000001:
            net = updated
            break
        net = updated
    targets = net * weights
    cost = trade_cost(current, targets, config, minimum=True)
    if abs(float(targets.sum()) + cost - available) > 0.01:
        return {"unaffordable": True}
    rows = [{"ticker": ticker, "current": float(current[i]), "target": float(targets[i]),
             "difference": float(targets[i] - current[i])} for i, ticker in enumerate(TICKERS + ["CASH"])]
    return {"rows": rows, "total": available, "net": net, "cost": cost, "unaffordable": False}


def purchase_plan(holdings, new_cash, weights, quotes, reserved, config):
    """Whole-share, buy-only illustration; prices are never adjusted-return prices."""
    import math
    from decimal import Decimal, ROUND_CEILING
    def cents(value):
        return float(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_CEILING))
    total = float(sum(holdings.values()) + new_cash)
    cash = float(holdings.get("CASH", 0) + new_cash)
    if not quotes or set(quotes) != set(TICKERS) or any(not math.isfinite(v) or v <= 0 for v in quotes.values()):
        return {"ready": False, "reason": "缺少未調整的收盤參考價，請在下方輸入六檔參考價格；不以調整後行情試算股數。"}
    cash_floor = min(total, max(reserved, total * weights["CASH"]))
    budget = max(0.0, cash - cash_floor)
    rows, skipped = [], []
    cost_total = spent_total = 0.0
    for ticker in sorted(TICKERS, key=lambda t: (-max(total * weights[t] - holdings.get(t, 0), 0), t)):
        price = float(quotes[ticker])
        target = max(total * weights[ticker] - holdings.get(ticker, 0), 0)
        effective = price * (1 + config["slippage_rate"])
        ceiling = min(target, max(total * 0.40 - holdings.get(ticker, 0), 0))
        shares = math.floor(min(ceiling, max(budget - config["minimum_commission"], 0)) / effective)
        def amounts(quantity):
            trade = cents(quantity * price)
            fee = cents(max(trade * config["commission_rate"], config["minimum_commission"])) if quantity else 0.0
            slip = cents(trade * config["slippage_rate"]) if quantity else 0.0
            return trade, fee, slip
        trade, fee, slip = amounts(shares)
        if trade + fee + slip > budget + 1e-8:
            shares = max(0, math.floor((budget - fee - .02) / effective))
            trade, fee, slip = amounts(shares)
        if shares and (fee + slip) / trade > config["max_trade_cost_ratio"]:
            skipped.append(ticker + "：金額小、估計費用超過交易額 1%，先累積資金")
            shares = 0
            trade, fee, slip = amounts(0)
        if shares:
            spent = trade + fee + slip
            if spent > budget + 1e-8:
                raise RuntimeError("股數試算超過現金預算")
            budget -= spent
            spent_total += spent
            cost_total += fee + slip
            rows.append({"ticker": ticker, "price": price, "shares": shares, "lots": shares // 1000,
                         "odd_shares": shares % 1000, "trade": trade, "fee": fee, "slippage": slip,
                         "total": spent})
        elif target > .01 and not any(message.startswith(ticker + "：") for message in skipped):
            skipped.append(ticker + "：目標金額或可用現金不足以支付一股與費用，保留現金")
    warnings = []
    if cash < cash_floor:
        warnings.append("既有現金不足以保留目標用途；此表不自動賣出持倉，請先核對資金來源與調整金額。")
    if any(holdings.get(t, 0) > total * .4 + .01 for t in TICKERS):
        warnings.append("既有單檔持倉超過 40%；新增買入表不代表原持倉已符合限制。")
    if total > 0 and not rows and cash >= cash_floor and all(holdings.get(t, 0) >= total * weights[t] - .01 for t in TICKERS):
        warnings.append("目前 ETF 金額已達目標，這次可維持持倉，不需要新增買入。")
    return {"ready": True, "rows": rows, "skipped": skipped, "warnings": warnings,
            "cash_before": cash, "cash_after": cash - spent_total, "cost": cost_total,
            "spent": spent_total, "cash_floor": cash_floor, "total": total}


def _summary(points):
    equity = np.array([point["value"] for point in points])
    elapsed = (pd.Timestamp(points[-1]["date"]) - pd.Timestamp(points[0]["date"])).days
    return {"total_return": float(equity[-1] - 1),
            "annual_return": float(equity[-1] ** (365.25 / elapsed) - 1) if elapsed else None,
            "max_drawdown": float((equity / np.maximum.accumulate(equity) - 1).min())}


def backtest_walk_forward(returns, profile, cap, frequency_months, config):
    if frequency_months not in (3, 6, 12):
        raise ValueError("再平衡頻率不正確")
    # Require at least 60 out-of-sample returns to avoid reporting a tiny backtest.
    if len(returns) < LOOKBACK + 60:
        return None
    cash_return = (1 + config["risk_free_rate"]) ** (1 / TRADING_DAYS) - 1
    values = np.r_[np.zeros(len(TICKERS)), 1.0]
    baseline = values.copy()
    start = returns.index[LOOKBACK - 1]
    points = [{"date": start.strftime("%Y-%m-%d"), "value": 1.0, "benchmark": 1.0}]
    next_date = start
    rebalances = 0
    cumulative_cost = 0.0
    for i in range(LOOKBACK, len(returns)):
        current = returns.index[i]
        if current >= next_date:
            # The order uses data through the PREVIOUS day; today's return is unseen.
            _, covariance, _, posterior = estimates(returns.iloc[i - LOOKBACK:i], config)
            weights = allocate(posterior, covariance, profile, cap, config)
            total = float(values.sum())
            target = total * weights
            cost = trade_cost(values, target, config)
            cumulative_cost += cost
            values = (total - cost) * weights
            base_total = float(baseline.sum())
            baseline_weights = np.r_[np.full(len(TICKERS), (1 - weights[-1]) / len(TICKERS)), weights[-1]]
            base_cost = trade_cost(baseline, base_total * baseline_weights, config)
            baseline = (base_total - base_cost) * baseline_weights
            rebalances += 1
            # Keep the calendar anchored; delayed sessions don't shift all future dates.
            next_date = start + pd.DateOffset(months=frequency_months * rebalances)
        daily = np.r_[returns.iloc[i].to_numpy(), cash_return]
        values *= 1 + daily
        baseline *= 1 + daily
        points.append({"date": current.strftime("%Y-%m-%d"), "value": float(values.sum()),
                       "benchmark": float(baseline.sum())})
    benchmark_points = [{"date": point["date"], "value": point["benchmark"]} for point in points]
    return {"start": points[0]["date"], "end": points[-1]["date"], **_summary(points),
            "benchmark": _summary(benchmark_points), "rebalances": rebalances,
            "cost_fraction": cumulative_cost, "frequency_months": frequency_months, "points": points}


def analyze_snapshot(snapshot, profile, cap, frequency, config):
    if isinstance(profile, dict) and profile["cash"] >= 1 - 1e-12:
        return cash_analysis(snapshot, "本次資金優先安排現金、預備金與還款，不需要估計 ETF 報酬。")
    return {"portfolio": portfolio_for_window(snapshot.returns, profile, cap, config),
            "backtest": backtest_walk_forward(snapshot.returns, profile, cap, frequency, config),
            "data_as_of": snapshot.as_of, "data_version": snapshot.version, "market_available": True}


def cash_analysis(snapshot=None, reason="行情尚未就緒，本次提供現金與資金用途建議，更新行情後可重新評估。"):
    return {"portfolio": {"name": "現金與儲蓄優先", "weights": dict.fromkeys(TICKERS, 0.0) | {"CASH": 1.0},
                           "return": None, "vol": 0.0, "equity_weight": 0.0, "estimation_start": None},
            "backtest": None, "data_as_of": snapshot.as_of if snapshot else None,
            "data_version": snapshot.version if snapshot else None,
            "market_available": False, "reason": reason}


def report_images(analysis, dimensions):
    """Deterministic SVG images embedded in the report; no image files needed."""
    import base64
    from html import escape
    palette = ["#6F3040", "#C48678", "#758B78", "#8C7851", "#849294", "#B6A097", "#D9D4C8"]
    def embed(svg):
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    def start(width, height):
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#FAF8F5"/><g font-family="Microsoft JhengHei,Arial,sans-serif" fill="#3F3437">'
    images = {}
    if analysis:
        svg = start(760, 310)
        angle = -90.0
        for i, (ticker, weight) in enumerate(analysis["portfolio"]["weights"].items()):
            if weight > 1e-9:
                theta = np.deg2rad(angle)
                end_theta = np.deg2rad(angle + weight * 360)
                x1, y1 = 165 + 110 * np.cos(theta), 153 + 110 * np.sin(theta)
                x2, y2 = 165 + 110 * np.cos(end_theta), 153 + 110 * np.sin(end_theta)
                if weight >= 1 - 1e-9:
                    svg += f'<path d="M165,43 A110,110 0 1,1 165,263 A110,110 0 1,1 165,43 Z" fill="{palette[i]}"/>'
                else:
                    svg += f'<path d="M165,153 L{x1:.4f},{y1:.4f} A110,110 0 {int(weight > .5)},1 {x2:.4f},{y2:.4f} Z" fill="{palette[i]}"/>'
            angle += weight * 360
            label = ASSETS[ticker]["name"] if ticker in ASSETS else "現金 / 存款"
            svg += f'<rect x="340" y="{28+i*36}" width="12" height="12" rx="3" fill="{palette[i]}"/><text x="365" y="{40+i*36}" font-size="14">{escape(label)} · {weight*100:.2f}%</text>'
        svg += '<circle cx="165" cy="153" r="66" fill="#FAF8F5"/><text x="165" y="150" text-anchor="middle" font-size="17">個人化配置</text><text x="165" y="175" text-anchor="middle" font-size="23" fill="#6F3040">100%</text></g></svg>'
        images["allocation"] = embed(svg)
        if analysis["backtest"]:
            points = analysis["backtest"]["points"]
            values = [p[key] * 100 for p in points for key in ("value", "benchmark")]
            low, high = min(values), max(values)
            pad = max((high-low)*.08, 1)
            low -= pad
            high += pad
            x = lambda i: 65 + i / max(len(points)-1, 1) * 660
            y = lambda value: 263 - (value-low) / max(high-low, 1) * 220
            svg = start(760, 315)
            for i in range(5):
                value = low + (high-low) * i/4
                svg += f'<line x1="65" x2="725" y1="{y(value):.2f}" y2="{y(value):.2f}" stroke="#E5DDDA"/><text x="55" y="{y(value)+4:.2f}" text-anchor="end" font-size="11">{value:.0f}</text>'
            for key, color in (("value", "#6F3040"), ("benchmark", "#849294")):
                path = " ".join(f'{x(i):.3f},{y(p[key]*100):.3f}' for i,p in enumerate(points))
                svg += f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2.2"/>'
            svg += f'<text x="65" y="292" font-size="11">{points[0]["date"]}</text><text x="725" y="292" text-anchor="end" font-size="11">{points[-1]["date"]}</text><text x="65" y="22" font-size="12">資產指數 · 初始 100</text><text x="450" y="22" font-size="12">酒紅：你的配置　灰：等權基準</text></g></svg>'
            images["backtest"] = embed(svg)
    svg = start(480, 315)
    center = np.array([240., 155.])
    vectors = np.array([[0,-1],[.8660254,.5],[-.8660254,.5]]) * 112
    for ratio in (.2,.4,.6,.8,1):
        vertices = " ".join(f'{p[0]:.3f},{p[1]:.3f}' for p in center+vectors*ratio)
        svg += f'<polygon points="{vertices}" fill="none" stroke="#E5DDDA"/>'
    vertices = " ".join(f'{p[0]:.3f},{p[1]:.3f}' for p in center+vectors*(np.array(dimensions)[:,None]/100))
    svg += f'<polygon points="{vertices}" fill="#C48678" fill-opacity=".25" stroke="#6F3040" stroke-width="2"/>'
    for label, position in zip(("傳統風險", "行為反應", "財務條件"), center+vectors*1.28):
        svg += f'<text x="{position[0]:.3f}" y="{position[1]:.3f}" text-anchor="middle" font-size="14">{label}</text>'
    images["radar"] = embed(svg + '</g></svg>')
    return images

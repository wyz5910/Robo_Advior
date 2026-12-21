import numpy as np
import pandas as pd

from market_data import TICKERS
from portfolio import LOOKBACK, TRADING_DAYS, estimates, portfolio_result


FEE_RATE = 0.001
INITIAL_VALUE = 100000.0


def rebalance(units, cash, prices, target, date, model, records):
    old_values = units * prices
    before = float(old_values.sum() + cash)
    weights = np.array([target[ticker] for ticker in TICKERS])

    low, high = 0.0, before
    for _ in range(60):
        after = (low + high) / 2
        fee = FEE_RATE * np.abs(after * weights - old_values).sum()
        if after + fee > before:
            high = after
        else:
            low = after
    after = low
    new_values = after * weights
    differences = new_values - old_values
    total_fee = float(FEE_RATE * np.abs(differences).sum())
    new_cash = float(after - new_values.sum())
    if new_cash < -1e-6 or abs(before - after - total_fee) > 1e-5:
        raise ValueError("再平衡資金或交易成本計算失敗。")


    remaining_cash = float(cash)
    order = sorted(range(len(TICKERS)), key=lambda i: differences[i])
    for i in order:
        ticker, price, difference = TICKERS[i], prices[i], differences[i]
        if abs(difference) > 1e-7:
            trade_fee = float(abs(difference) * FEE_RATE)
            remaining_cash -= float(difference) + trade_fee
            records.append({"date": date.strftime("%Y-%m-%d"), "model": model,
                            "ticker": ticker, "side": "買入" if difference > 0 else "賣出",
                            "price": float(price), "quantity": float(abs(difference) / price),
                            "amount": float(abs(difference)), "fee": trade_fee,
                            "target_weight": float(weights[i]),
                            "cash_after": max(remaining_cash, 0.0)})
    return new_values / prices, max(new_cash, 0), total_fee


def performance(points, total_fees, events):
    values = np.array([p["value"] for p in points])
    returns = values[1:] / values[:-1] - 1
    days = (pd.Timestamp(points[-1]["date"]) - pd.Timestamp(points[0]["date"])).days
    total = values[-1] / values[0] - 1
    annual = (values[-1] / values[0]) ** (365.25 / days) - 1 if days else 0
    volatility = float(np.std(returns, ddof=1) * np.sqrt(TRADING_DAYS)) if len(returns) > 1 else 0
    drawdowns = values / np.maximum.accumulate(values) - 1
    for point, dd in zip(points, drawdowns):
        point["drawdown"] = float(dd)
    return {"total_return": float(total), "annual_return": float(annual),
            "volatility": volatility, "max_drawdown": float(drawdowns.min()),
            "cost": float(total_fees), "events": events, "points": points}


def run_backtest(prices, risk_aversion, max_weight=0.40):
    if len(prices) < LOOKBACK + 3:
        raise ValueError("行情資料不足以進行回測。")
    strategies = {}
    for model in ["BL", "MVO", "等權重買入持有"]:
        strategies[model] = {"units": np.zeros(len(TICKERS)), "cash": INITIAL_VALUE,
                             "fees": 0.0, "events": 0, "records": [], "points": []}


    first_signal = LOOKBACK
    initial_date = prices.index[first_signal]
    for state in strategies.values():
        state["points"].append({"date": initial_date.strftime("%Y-%m-%d"), "value": INITIAL_VALUE})
    next_signal = initial_date
    pending = None

    for i in range(first_signal, len(prices)):
        date = prices.index[i]
        values = prices.iloc[i].to_numpy(dtype=float)
        if pending is not None:
            for model, target in pending.items():
                state = strategies[model]
                state["units"], state["cash"], fee = rebalance(
                    state["units"], state["cash"], values, target, date, model, state["records"])
                state["fees"] += fee
                state["events"] += 1
            pending = None

        if i > first_signal:
            for state in strategies.values():
                wealth = float(state["units"] @ values + state["cash"])
                state["points"].append({"date": date.strftime("%Y-%m-%d"), "value": wealth})

        if date >= next_signal and i < len(prices) - 1:
            stats = estimates(prices.iloc[i - LOOKBACK:i + 1])
            pending = {}
            for model in ["BL", "MVO"]:
                pending[model] = portfolio_result(model, stats, risk_aversion, max_weight)["weights"]
            if strategies["等權重買入持有"]["events"] == 0:
                pending["等權重買入持有"] = {ticker: 1 / len(TICKERS) for ticker in TICKERS}
            next_signal = date + pd.DateOffset(months=3)

    result, records = {}, []
    for model, state in strategies.items():
        result[model] = performance(state["points"], state["fees"], state["events"])
        result[model]["trading_amount"] = sum(t["amount"] for t in state["records"])
        result[model]["trade_count"] = len(state["records"])
        records.extend(state["records"])
    return {"start": initial_date.strftime("%Y-%m-%d"), "end": prices.index[-1].strftime("%Y-%m-%d"),
            "initial": INITIAL_VALUE, "fee_rate": FEE_RATE, "lookback": LOOKBACK,
            "strategies": result, "trades": records}

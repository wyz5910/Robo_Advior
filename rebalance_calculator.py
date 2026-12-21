"""買入股數試算與既有持倉賣出再平衡模組。"""

from __future__ import annotations

from dataclasses import dataclass
from math import floor
from typing import Mapping


DEFAULT_FEE_RATE = 0.001
DEFAULT_LOT_SIZE = 1000


@dataclass(frozen=True)
class RebalanceItem:
    ticker: str
    name: str
    asset_type: str
    price: float
    current_value: float
    target_value: float
    difference_value: float
    action: str  # "buy" | "sell_rebalance" | "hold"
    estimated_shares: float
    whole_lots: int
    odd_lot_shares: int
    estimated_fee: float


def build_rebalance_plan(
    tickers: list[str],
    assets: Mapping[str, str],
    asset_types: Mapping[str, str],
    latest_prices: Mapping[str, float],
    holdings: Mapping[str, float],
    target_weights: Mapping[str, float],
    investment_amount: float,
    fee_rate: float = DEFAULT_FEE_RATE,
    lot_size: int = DEFAULT_LOT_SIZE,
    deadband_amount: float = 1.0,
) -> dict:
    """依目標配置與現有持倉，計算買入股數試算與既有持倉賣出再平衡。"""
    total_holdings = sum(max(0.0, float(holdings.get(t, 0.0))) for t in tickers)
    has_existing_holdings = total_holdings > 0.0
    current_total = total_holdings + max(0.0, float(investment_amount))

    items: list[RebalanceItem] = []
    buy_items: list[RebalanceItem] = []
    sell_items: list[RebalanceItem] = []

    for ticker in tickers:
        price = float(latest_prices.get(ticker, 0.0))
        current_val = max(0.0, float(holdings.get(ticker, 0.0)))
        target_val = current_total * float(target_weights.get(ticker, 0.0))
        diff = target_val - current_val

        if diff > deadband_amount and price > 0:
            action = "buy"
            shares = diff / price
            whole_lots = floor(shares / lot_size)
            odd_shares = max(0, floor(shares) - whole_lots * lot_size)
            est_fee = diff * fee_rate
        elif diff < -deadband_amount and current_val > 0 and price > 0:
            action = "sell_rebalance"
            shares = abs(diff) / price
            whole_lots = floor(shares / lot_size)
            odd_shares = max(0, floor(shares) - whole_lots * lot_size)
            est_fee = abs(diff) * fee_rate
        else:
            action = "hold"
            shares = 0.0
            whole_lots = 0
            odd_shares = 0
            est_fee = 0.0

        item = RebalanceItem(
            ticker=ticker,
            name=assets.get(ticker, ticker),
            asset_type=asset_types.get(ticker, "ETF"),
            price=price,
            current_value=current_val,
            target_value=target_val,
            difference_value=diff,
            action=action,
            estimated_shares=shares,
            whole_lots=whole_lots,
            odd_lot_shares=odd_shares,
            estimated_fee=est_fee,
        )
        items.append(item)
        if action == "buy":
            buy_items.append(item)
        elif action == "sell_rebalance":
            sell_items.append(item)

    total_buy_amount = sum(x.difference_value for x in buy_items)
    total_sell_amount = sum(abs(x.difference_value) for x in sell_items)
    total_estimated_fee = sum(x.estimated_fee for x in items)

    if not has_existing_holdings:
        mode = "buy_only"
        banner = "目前無既有持倉，以下為買入股數試算"
    elif sell_items:
        mode = "mixed_rebalance"
        banner = "既有持倉賣出再平衡與買入股數試算"
    else:
        mode = "buy_topup"
        banner = "既有持倉加碼／買入股數試算"

    serialized = [item.__dict__ for item in items]
    return {
        "mode": mode,
        "banner": banner,
        "has_existing_holdings": has_existing_holdings,
        "total_holdings": total_holdings,
        "current_total": current_total,
        "total_buy_amount": total_buy_amount,
        "total_sell_amount": total_sell_amount,
        "total_estimated_fee": total_estimated_fee,
        "rows": serialized,
        "items": serialized,
        "buy_items": [item.__dict__ for item in buy_items],
        "sell_items": [item.__dict__ for item in sell_items],
    }

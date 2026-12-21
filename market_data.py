"""讀取固定行情，集中放置資產清單。"""
from pathlib import Path
import hashlib

import numpy as np
import pandas as pd


ASSETS = {
    "0050.TW": "元大台灣50",
    "0056.TW": "元大高股息",
    "00662.TW": "富邦NASDAQ",
    "00679B.TWO": "元大美債20年",
    "00878.TW": "國泰永續高股息",
    "00635U.TW": "元大S&P黃金",
}
TICKERS = list(ASSETS)
PRICE_FILE = Path(__file__).resolve().parent / "data" / "prices.csv"


def load_prices():
    if not PRICE_FILE.exists():
        raise ValueError("找不到行情資料 data/prices.csv，請先建立資料。")
    prices = pd.read_csv(PRICE_FILE, index_col=0, parse_dates=True)
    if prices.index.isna().any() or prices.index.has_duplicates:
        raise ValueError("行情日期無效或重複。")
    missing = [ticker for ticker in TICKERS if ticker not in prices.columns]
    if missing:
        raise ValueError("行情缺少資產：" + ", ".join(missing))
    prices = prices[TICKERS].apply(pd.to_numeric, errors="coerce").sort_index()
    prices = prices.dropna(how="any")
    if len(prices) < 260:
        raise ValueError("共同有效行情不足，至少需要 260 個交易日。")
    if not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        raise ValueError("行情中有無效或非正數的價格。")
    return prices


def data_info(prices):
    return {
        "start": prices.index[0].strftime("%Y-%m-%d"),
        "end": prices.index[-1].strftime("%Y-%m-%d"),
        "count": len(prices),
        "sha256": hashlib.sha256(PRICE_FILE.read_bytes()).hexdigest(),
        "five_years": prices.index[-1] >= prices.index[0] + pd.DateOffset(years=5),
    }

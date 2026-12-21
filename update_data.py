"""手動或排程更新固定的調整後收盤價；平常瀏覽網站不會自動下載。"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

from market_data import TICKERS


def main():
    parser = argparse.ArgumentParser(description="下載 ETF 調整後收盤價")
    parser.add_argument("--start", default="2019-01-01", help="開始日期，包含當天")
    parser.add_argument("--end", default="2026-01-01", help="結束日期，不包含當天")
    parser.add_argument("--output", default="data/prices_new.csv", help="輸出位置")
    parser.add_argument("--force", action="store_true", help="若輸出檔已存在則直接覆蓋")
    args = parser.parse_args()

    downloaded = yf.download(
        TICKERS,
        start=args.start,
        end=args.end,
        interval="1d",
        auto_adjust=False,
        progress=False,
        threads=False,
        timeout=30,
    )
    if downloaded is None or downloaded.empty:
        raise ValueError("yfinance 回傳空資料，可能是限流或網路逾時。")

    if isinstance(downloaded.columns, pd.MultiIndex):
        if "Adj Close" in downloaded.columns.get_level_values(0):
            adj = downloaded["Adj Close"]
        elif "Close" in downloaded.columns.get_level_values(0):
            adj = downloaded["Close"]
        else:
            raise ValueError("找不到 Adj Close 或 Close 欄位。")
    else:
        adj = downloaded

    prices = adj.reindex(columns=TICKERS).dropna(how="all").ffill().dropna(how="any")
    if prices.empty or not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        missing = [t for t in TICKERS if t not in adj.columns or adj[t].dropna().empty]
        raise ValueError(f"行情資料不足或包含無效價格；缺漏標的：{missing}")

    target = Path(args.output)
    if target.exists() and not args.force:
        raise FileExistsError(f"輸出檔已存在：{target}；請換一個檔名，避免覆蓋固定資料。")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    prices.to_csv(tmp, encoding="utf-8-sig")
    tmp.replace(target)
    print(f"已儲存：{target}")
    print(f"共同日期：{prices.index[0].date()} 至 {prices.index[-1].date()}，{len(prices)} 筆")


if __name__ == "__main__":
    main()

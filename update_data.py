from pathlib import Path
import numpy as np
import yfinance as yf
from mpt import tickets
from datetime import date, timedelta


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PRICE_FILE = DATA_DIR / "prices.csv"
today = date.today()
start = today - timedelta(days=365 * 5)
end = today + timedelta(days=1)


def update_prices():
    DATA_DIR.mkdir(exist_ok=True)

    downloaded = yf.download(
        tickets,
        start=start,
        end=end,
        interval="1d",
        auto_adjust=False,
        progress=False,
        threads=False,
        timeout=20,
    )

    if downloaded.empty:
        raise RuntimeError("行情來源沒有回傳資料")

    if "Adj Close" not in downloaded:
        raise RuntimeError("行情資料缺少 Adj Close 欄位")

    prices = downloaded["Adj Close"].reindex(columns=tickets)

    missing_assets = [
        ticker for ticker in tickets
        if prices[ticker].dropna().empty
    ]

    if missing_assets:
        raise RuntimeError(
            f"以下資產沒有有效行情資料：{', '.join(missing_assets)}"
        )

    prices = prices.dropna(how="any")

    if prices.empty:
        raise RuntimeError("清理後沒有可用的價格資料")

    if not np.isfinite(prices.to_numpy()).all():
        raise RuntimeError("價格資料包含無效數值")

    prices.to_csv(PRICE_FILE, encoding="utf-8-sig")
    print(f"行情資料已儲存至：{PRICE_FILE}")


if __name__ == "__main__":
    update_prices()

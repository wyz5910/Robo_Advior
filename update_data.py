"""Refresh complete adjusted prices, then atomically replace the last good file."""
import argparse
from datetime import timedelta
import hashlib
import io
import logging
import os
from pathlib import Path
import tempfile
import time

import pandas as pd
import yfinance as yf

from mpt import DATA_DIR, PRICE_FILE, TICKERS, today_taipei, DataUnavailable, validate_prices, load_snapshot

logger = logging.getLogger(__name__)


def extract_adjusted(downloaded, today):
    if downloaded.empty or not isinstance(downloaded.columns, pd.MultiIndex):
        raise DataUnavailable("行情來源未回傳完整多資產資料")
    if "Adj Close" not in downloaded.columns.get_level_values(0):
        raise DataUnavailable("行情來源缺少 Adj Close，不能用未調整收盤價替代")
    prices = downloaded["Adj Close"].reindex(columns=TICKERS)
    prices.index = pd.DatetimeIndex(pd.to_datetime(prices.index)).tz_localize(None).normalize()
    prices = prices.loc[prices.index.date < today].sort_index()
    if prices.empty or prices.index.has_duplicates:
        raise DataUnavailable("下載資料沒有已完成交易日，或有重複日期")
    if any(prices[ticker].dropna().empty for ticker in TICKERS):
        raise DataUnavailable("有 ETF 下載失敗，保留舊行情")
    last_dates = [prices[ticker].last_valid_index() for ticker in TICKERS]
    if len(set(last_dates)) != 1:
        raise DataUnavailable("六檔 ETF 最新交易日不一致，保留舊行情")
    complete = prices.dropna(how="any")
    if len(complete) / len(prices) < 0.95:
        raise DataUnavailable("缺漏交易日超過 5%，保留舊行情")
    partial = prices.dropna(how="all")
    missing = partial.isna()
    exclusions = []
    if missing.any().any():
        # A split may suspend one ETF while the other five trade. Only accept
        # omissions corroborated by that SAME asset's corporate action.
        if "Stock Splits" not in downloaded.columns.get_level_values(0):
            raise DataUnavailable("有交易日只缺部分 ETF，且沒有企業行動佐證；保留舊行情")
        splits = downloaded["Stock Splits"].reindex(index=partial.index, columns=TICKERS).fillna(0)
        if (missing & (splits == 0)).any().any():
            raise DataUnavailable("有交易日只缺部分 ETF，且沒有企業行動佐證；保留舊行情")
        for timestamp in partial.index[missing.any(axis=1)]:
            exclusions.append({"date": timestamp.strftime("%Y-%m-%d"),
                               "assets": list(missing.columns[missing.loc[timestamp]]),
                               "reason": "missing price on source-reported split date"})
    validated = validate_prices(complete, today=today)
    if "Close" in downloaded.columns.get_level_values(0):
        closes = downloaded["Close"].reindex(columns=TICKERS).copy()
        closes.index = pd.DatetimeIndex(pd.to_datetime(closes.index)).tz_localize(None).normalize()
        closes = closes.reindex(validated.index)
        closes.columns = ["Close_" + t for t in TICKERS]
        combined = pd.concat([validated, closes], axis=1)
        validate_prices(combined, today=today)
        validated = combined
    validated.attrs["excluded_split_sessions"] = exclusions
    return validated


def atomic_write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".prices-", delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def update_prices(*, downloader=None, attempts=3, sleeper=time.sleep, today=None):
    today = today or today_taipei()
    if downloader is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(DATA_DIR / ".yf-cache"))
    downloader = downloader or yf.download
    last_error = None
    for attempt in range(attempts):
        try:
            downloaded = downloader(TICKERS, start=(today - timedelta(days=365 * 5 + 7)).isoformat(),
                                    end=today.isoformat(), interval="1d", auto_adjust=False,
                                    actions=True, repair=True, progress=False, threads=False, timeout=30)
            prices = extract_adjusted(downloaded, today)
            if PRICE_FILE.exists():
                try:
                    previous = pd.read_csv(PRICE_FILE, index_col=0)
                    previous = validate_prices(previous, today=today, require_fresh=False)
                except (DataUnavailable, ValueError, OSError, pd.errors.ParserError):
                    logger.warning("Existing data is invalid; replacing it with validated download")
                    previous = None
                if previous is not None and prices.index[-1] < previous.index[-1]:
                    raise DataUnavailable("新資料比舊資料更早，拒絕回退")
                if previous is not None and len(prices) < len(previous) * 0.9:
                    raise DataUnavailable("下載歷史長度異常縮短，保留舊行情")
            payload = prices.to_csv(index_label="Date", float_format="%.8f", lineterminator="\n").encode("utf-8")
            validate_prices(pd.read_csv(io.BytesIO(payload), index_col=0), today=today)
            if not PRICE_FILE.exists() or PRICE_FILE.read_bytes() != payload:
                atomic_write(PRICE_FILE, payload)
            logger.info("Updated %s rows through %s", len(prices), prices.index[-1].strftime("%Y-%m-%d"))
            for exclusion in prices.attrs.get("excluded_split_sessions", []):
                logger.info("Excluded source-reported split session: %s", exclusion)
            return {"rows": len(prices), "data_as_of": prices.index[-1].strftime("%Y-%m-%d"),
                    "sha256": hashlib.sha256(payload).hexdigest()}

        except Exception as exc:
            last_error = exc
            logger.warning("Update attempt %s/%s failed: %s", attempt + 1, attempts, exc)
            if attempt + 1 < attempts:
                sleeper(2 ** attempt)
    raise RuntimeError("行情更新失敗；有效舊檔不會被下載錯誤覆寫") from last_error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Validate current file without network")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if args.check:
        snapshot = load_snapshot()
        logger.info("Data ready: %s (%s rows)", snapshot.as_of, len(snapshot.prices))
    else:
        update_prices()


if __name__ == "__main__":
    main()

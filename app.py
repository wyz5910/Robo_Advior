"""網頁入口：收集問卷，串接個人化配置與回測。"""
import csv
import io
import json
from math import isfinite

from flask import Flask, Response, abort, render_template, request
from werkzeug.datastructures import MultiDict

from backtest import INITIAL_VALUE, run_backtest
from market_data import ASSETS, TICKERS, data_info, load_prices
from portfolio import efficient_frontier, estimates, minimum_variance_portfolio, portfolio_result
from ques import evaluate_questionnaire
from rebalance_calculator import build_rebalance_plan


PROJECT_VERSION = "1.0.0"

ASSET_TYPES = {
    "0050.TW": "台股市值型 ETF",
    "0056.TW": "台股高股息 ETF",
    "00662.TW": "美國科技市值型 ETF",
    "00679B.TWO": "美國長期公債 ETF",
    "00878.TW": "台股永續高股息 ETF",
    "00635U.TW": "黃金期貨型 ETF",
}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024


def get_inputs():
    profile = evaluate_questionnaire(request)
    raw_cap = request.form.get("max_weight", "0.40")
    try:
        max_weight = float(raw_cap)
    except ValueError:
        abort(400, description="單一 ETF 上限格式不正確。")
    if max_weight not in (0.40,):
        abort(400, description="單一 ETF 上限不正確。")

    holdings = {}
    for ticker in TICKERS:
        raw = request.form.get("holding_" + ticker, "0").strip()
        try:
            amount = float(raw or "0") if profile["has_holdings"] == "yes" else 0.0
        except ValueError:
            abort(400, description="持有市值必須是數字。")
        if not isfinite(amount) or amount < 0 or amount > 1_000_000_000_000:
            abort(400, description="持有市值必須是合理的非負數。")
        holdings[ticker] = amount
    return profile, max_weight, holdings


def calculate(profile, max_weight, holdings):
    prices = load_prices()
    info = data_info(prices)
    # 使用和回測相同的一年估計窗口；當天資料用於估計，不聲稱可以當天成交。
    stats = estimates(prices.tail(253))
    stats_json = dict(stats)
    if "correlation" in stats_json and hasattr(stats_json["correlation"], "tolist"):
        stats_json["correlation"] = stats_json["correlation"].tolist()

    portfolios = {
        model: portfolio_result(model, stats, profile["risk_aversion"], max_weight)
        for model in ("BL", "MVO")
    }
    mvp = minimum_variance_portfolio(stats, max_weight)
    frontier = efficient_frontier(stats, max_weight)
    backtest = run_backtest(prices, profile["risk_aversion"], max_weight)
    latest_prices = {ticker: float(prices[ticker].iloc[-1]) for ticker in TICKERS}

    rebalance_plan = build_rebalance_plan(
        tickers=TICKERS,
        assets=ASSETS,
        asset_types=ASSET_TYPES,
        latest_prices=latest_prices,
        holdings=holdings,
        target_weights=portfolios["BL"]["weights"],
        investment_amount=profile["investment_amount"],
    )

    rebalance = [
        {
            "ticker": item["ticker"],
            "name": item["name"],
            "current": item["current_value"],
            "target": item["target_value"],
            "difference": item["difference_value"],
        }
        for item in rebalance_plan["rows"]
    ]

    # 這是依市值計算的目標差額，尚未扣除實際交易成本或整股限制。
    return {
        "profile": profile,
        "max_weight": max_weight,
        "holdings": holdings,
        "current_total": rebalance_plan["current_total"],
        "rebalance": rebalance,
        "rebalance_plan": rebalance_plan,
        "data": info,
        "assets": ASSETS,
        "asset_types": ASSET_TYPES,
        "latest_prices": latest_prices,
        "tickers": TICKERS,
        "stats": stats_json,
        "portfolios": portfolios,
        "mvp": mvp,
        "frontier": frontier,
        "backtest": backtest,
        "initial_value": INITIAL_VALUE,
    }


@app.route("/")
def index():
    return render_template("index.html", tickers=TICKERS)


@app.route("/analyze", methods=["POST"])
def analyze():
    profile, max_weight, holdings = get_inputs()
    try:
        result = calculate(profile, max_weight, holdings)
    except ValueError as exc:
        abort(503, description=str(exc))
    # 原始資料僅放在本次頁面以供下載時重算；不寫入伺服器或 Git。
    form_values = [
        (key, value)
        for key in request.form
        if key not in ("data_sha256", "project_version")
        for value in request.form.getlist(key)
    ]
    return render_template("report.html", r=result, form_values=form_values)


@app.route("/trades", methods=["POST"])
def trades():
    profile, max_weight, holdings = get_inputs()
    try:
        prices = load_prices()
        expected_hash = request.form.get("data_sha256", "")
        if expected_hash != data_info(prices)["sha256"]:
            abort(409, description="行情資料已變更，請重新產生報告後再下載交易紀錄。")
        if request.form.get("project_version", "") != PROJECT_VERSION:
            abort(409, description="程式版本已變更，請重新產生報告後再下載交易紀錄。")
        result = run_backtest(prices, profile["risk_aversion"], max_weight)
    except ValueError as exc:
        abort(503, description=str(exc))
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "日期", "模型", "代碼", "方向", "模擬調整後價格",
        "數量", "成交金額", "手續費", "目標比例", "交易後現金",
    ])
    for trade in result["trades"]:
        writer.writerow([
            trade["date"], trade["model"], trade["ticker"], trade["side"],
            f'{trade["price"]:.6f}', f'{trade["quantity"]:.6f}',
            f'{trade["amount"]:.2f}', f'{trade["fee"]:.2f}',
            f'{trade["target_weight"]:.8f}', f'{trade["cash_after"]:.2f}',
        ])
    return Response(
        "\ufeff" + output.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=trades.csv"},
    )


@app.route("/restore", methods=["POST"])
def restore():
    """以使用者保存在本機的設定檔，重新執行相同的問卷。"""
    saved = request.files.get("settings")
    if saved is None:
        abort(400, description="請選擇設定檔。")
    try:
        data = json.load(saved.stream)
        answers = data["answers"]
        if not isinstance(answers, list) or len(answers) > 100:
            raise ValueError("設定檔內容不正確。")
        pairs = []
        for item in answers:
            if (
                not isinstance(item, list)
                or len(item) != 2
                or not isinstance(item[0], str)
                or not isinstance(item[1], str)
            ):
                raise ValueError("設定檔答案格式不正確。")
            pairs.append(item)
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        abort(400, description="設定檔格式不正確。")
    if data.get("project_version") != PROJECT_VERSION:
        abort(409, description="設定檔的程式版本不同，無法保證重現。")
    try:
        if data.get("data_sha256") != data_info(load_prices())["sha256"]:
            abort(409, description="目前行情與設定檔不同，無法重現原結果。")
    except ValueError as exc:
        abort(503, description=str(exc))
    # 使用相同驗證與運算路徑；不把個人資料存到伺服器。
    request.form = MultiDict(pairs)
    profile, max_weight, holdings = get_inputs()
    if data.get("questionnaire_version") != profile["questionnaire_version"]:
        abort(409, description="問卷規則版本不同，無法重現原結果。")
    try:
        result = calculate(profile, max_weight, holdings)
    except ValueError as exc:
        abort(503, description=str(exc))
    return render_template("report.html", r=result, form_values=pairs)


if __name__ == "__main__":
    app.run(debug=False)

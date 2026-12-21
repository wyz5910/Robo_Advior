import base64
import hashlib
import json
from datetime import date
from math import isfinite

from flask import Flask, render_template, request, abort
from mpt import (
    PRICE_FILE,
    CAP_OPTIONS,
    tickets,
    mpt,
    personalized_portfolio,
    backtest_walk_forward,
)
from ques import evaluate_questionnaire

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

# 日曆天數，假日和休市也會計入。
MAX_DATA_AGE_DAYS = 7

portfolio_cache = {
    "mtime": None,
    "result": None,
}

analysis_cache = {}


def _encode_snapshot(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_snapshot(token: str) -> dict:
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        return json.loads(raw)
    except Exception:
        abort(400, description="重現參數無效或已損毀")


@app.route("/")
def index():
    return render_template("index.html", tickers=tickets)


@app.route("/analyze", methods=["POST"])
def analyze():
    return _render_analysis(request.form.to_dict())


@app.route("/reproduce", methods=["GET"])
def reproduce():
    token = request.args.get("payload", "")
    if not token:
        abort(400, description="缺少重現參數")
    data = _decode_snapshot(token)
    form_data = data.get("inputs")
    if not isinstance(form_data, dict):
        abort(400, description="重現參數格式不正確")
    return _render_analysis(form_data)


def _render_analysis(form_data: dict):
    class _MockRequest:
        form = form_data

    result = evaluate_questionnaire(_MockRequest())
    try:
        max_weight = float(form_data.get("max_weight", "0.40"))
        frequency = int(form_data.get("rebalance_months", "3"))
    except ValueError:
        abort(400, description="配置設定格式不正確")
    if max_weight not in CAP_OPTIONS or frequency not in (3, 6, 12):
        abort(400, description="配置設定不正確")

    holdings = {}
    for ticker in tickets:
        raw = str(form_data.get("holding_" + ticker, "")).strip()
        try:
            value = float(raw) if raw else 0.0
        except ValueError:
            abort(400, description="持有市值必須是數字")
        if not isfinite(value) or value < 0 or value > 1_000_000_000_000:
            abort(400, description="持有市值必須是合理的非負數")
        holdings[ticker] = value

    profile_to_portfolio = {
        "保守型": "conservative",
        "穩健型": "moderate",
        "成長型": "aggressive",
    }

    if not PRICE_FILE.exists():
        abort(503, description="尚未建立行情資料，請先執行 update_data.py")

    current_mtime = PRICE_FILE.stat().st_mtime

    if (
        portfolio_cache["result"] is None
        or portfolio_cache["mtime"] != current_mtime
    ):
        portfolio_cache["result"] = mpt()
        portfolio_cache["mtime"] = current_mtime
        analysis_cache.clear()

    portfolio_result = portfolio_cache["result"]

    chart_data = portfolio_result["chart"]
    data_as_of = portfolio_result["data_as_of"]
    data_age_days = (date.today() - date.fromisoformat(data_as_of)).days
    portfolio_key = profile_to_portfolio[result["investor_type"]]
    blocked = bool(result["allocation_blockers"])

    if blocked:
        selected_portfolio = None
        backtest = None
    else:
        cache_key = (current_mtime, portfolio_key, max_weight, frequency)
        if cache_key not in analysis_cache:
            analysis_cache[cache_key] = (
                personalized_portfolio(portfolio_key, max_weight),
                backtest_walk_forward(portfolio_key, max_weight, frequency),
            )
        selected_portfolio, backtest = analysis_cache[cache_key]

    rebalance_rows = []
    holdings_total = sum(holdings.values())
    new_cash = result["investment_amount"]
    total_value = holdings_total + new_cash
    if not blocked and total_value > 0:
        for ticker in tickets:
            target = selected_portfolio["weights"][ticker] * total_value
            difference = target - holdings[ticker]
            rebalance_rows.append({
                "ticker": ticker,
                "current": holdings[ticker],
                "target": target,
                "difference": difference,
            })

    portfolio_reasons = {
        "conservative": "模型以過去價格變動為參考，尋找波動較小的配置；保守型仍可能虧損。",
        "moderate": "模型同時考慮估計報酬與過去波動，尋找兩者相對平衡的配置。",
        "aggressive": "模型在分散限制內，以較高的估計報酬為目標，再考慮降低波動。",
    }

    random_seed = portfolio_result.get("random_seed", 42)
    snapshot_payload = {
        "version": "1.0",
        "data_as_of": data_as_of,
        "random_seed": random_seed,
        "inputs": form_data,
    }
    snapshot_token = _encode_snapshot(snapshot_payload)
    run_id = hashlib.sha256(snapshot_token.encode("utf-8")).hexdigest()[:12]
    reproduce_url = f"/reproduce?payload={snapshot_token}"

    return render_template(
        "report.html",
        score=result["score"],
        financial_warnings=result["financial_warnings"],
        allocation_blockers=result["allocation_blockers"],
        blocked=blocked,
        horizon_limited=result["horizon_limited"],
        max_weight=max_weight,
        rebalance_months=frequency,
        holdings_total=holdings_total,
        total_value=total_value,
        rebalance_rows=rebalance_rows,
        backtest=backtest,
        monthly_surplus=result["monthly_surplus"],
        monthly_need=result["monthly_need"],
        emergency_months=result["emergency_months"],
        emergency_gap=result["emergency_gap"],
        type=result["investor_type"],
        type_reason=result["type_reason"],
        dimensions=result["dimensions"],
        dimension_details=result["dimension_details"],
        behavior_details=result["behavior_details"],
        portfolio=selected_portfolio,
        portfolio_reason=portfolio_reasons[portfolio_key],
        concentrated=not blocked and max(selected_portfolio["weights"].values()) >= 0.5,
        investment_amount=result["investment_amount"],
        model_comparison=portfolio_result["model_comparison"],
        prior_returns=portfolio_result["prior_returns"],
        posterior_returns=portfolio_result["posterior_returns"],
        confidence_levels=portfolio_result["confidence_levels"],
        views=portfolio_result["views"],
        chart_data=chart_data,
        data_as_of=data_as_of,
        data_age_days=data_age_days,
        max_data_age_days=MAX_DATA_AGE_DAYS,
        random_seed=random_seed,
        run_id=run_id,
        reproduce_url=reproduce_url,
        snapshot_json=json.dumps(snapshot_payload, ensure_ascii=False, indent=2),
    )


if __name__ == "__main__":
    app.run(debug=False)

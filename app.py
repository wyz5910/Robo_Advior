from datetime import date

from flask import Flask, render_template, request, abort
from mpt import PRICE_FILE, mpt
from ques import evaluate_questionnaire

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

# 日曆天數，假日和休市也會計入。
MAX_DATA_AGE_DAYS = 7

portfolio_cache = {
    "mtime": None,
    "result": None,
}

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/analyze", methods=["POST"])
def analyze():
    result = evaluate_questionnaire(request)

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

    portfolio_result = portfolio_cache["result"]

    portfolios = portfolio_result["portfolios"]
    chart_data = portfolio_result["chart"]
    data_as_of = portfolio_result["data_as_of"]
    data_age_days = (date.today() - date.fromisoformat(data_as_of)).days
    portfolio_key = profile_to_portfolio[result["investor_type"]]
    selected_portfolio = portfolios[portfolio_key]

    portfolio_reasons = {
        "conservative": "模型以過去價格變動為參考，尋找波動較小的配置；保守型仍可能虧損。",
        "moderate": "模型同時考慮估計報酬與過去波動，尋找兩者相對平衡的配置。",
        "aggressive": "模型以較高的估計報酬為目標，再考慮降低波動；某些情況下配置可能集中於單一資產。",
    }

    return render_template(
        "report.html",
        score=result["score"],
        financial_warnings=result["financial_warnings"],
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
        concentrated=max(selected_portfolio["weights"].values()) >= 0.5,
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
    )


if __name__ == "__main__":
    app.run(debug=False)

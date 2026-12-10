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
        "conservative": "以歷史波動估計為基礎，尋找波動度最低的配置；仍可能產生虧損。",
        "moderate": "依模型預期報酬與歷史波動，尋找夏普比率最高的配置。",
        "aggressive": "以較高的模型報酬為目標尋找低波動配置；若最佳化失敗，則配置於預期報酬最高的資產。",
    }

    return render_template(
        "report.html",
        score=result["score"],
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

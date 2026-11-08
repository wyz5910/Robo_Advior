from flask import Flask, render_template, request, abort
from mpt import PRICE_FILE, mpt
from ques import evaluate_questionnaire

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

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
    portfolio_key = profile_to_portfolio[result["investor_type"]]
    selected_portfolio = portfolios[portfolio_key]

    return render_template(
        "report.html",
        score=result["score"],
        type=result["investor_type"],
        type_reason=result["type_reason"],
        dimensions=result["dimensions"],
        dimension_details=result["dimension_details"],
        behavior_details=result["behavior_details"],
        portfolio=selected_portfolio,
        chart_data=chart_data,
        data_as_of=data_as_of,
    )


if __name__ == "__main__":
    app.run(debug=False)

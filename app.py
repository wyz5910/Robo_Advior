from flask import Flask,render_template, request
from mpt import mpt
from ques import evaluate_questionnaire

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024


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

    portfolio_result = mpt()
    portfolios = portfolio_result["portfolios"]
    chart_data = portfolio_result["chart"]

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
    )


if __name__ == "__main__":
    app.run(debug=False)

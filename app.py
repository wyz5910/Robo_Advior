"""Web routes and reproducible report packages. Run: python app.py."""
from collections import OrderedDict
from datetime import timedelta
import hashlib
import importlib.metadata
import io
import json
import os
import secrets
from threading import RLock

import pandas as pd
from flask import Flask, render_template, request, session, g
from itsdangerous import URLSafeTimedSerializer, BadSignature
from werkzeug.exceptions import HTTPException

from mpt import (ASSETS, TICKERS, CAP_OPTIONS, BASE_DIR, DataUnavailable, Snapshot,
                 load_snapshot, validate_prices, analyze_snapshot, rebalance_plan,
                 load_config, report_images, MODEL_VERSION, today_taipei)
from ques import QUESTIONS, evaluate_questionnaire, number_from_form, QuestionnaireError

app = Flask(__name__)
production = os.environ.get("ROBO_ENV") == "production"
secret = os.environ.get("SECRET_KEY")
if production and (not secret or len(secret) < 32):
    raise RuntimeError("正式 HTTPS 環境請設定至少 32 字元的固定 SECRET_KEY")
app.config.update(SECRET_KEY=secret or secrets.token_hex(32), MAX_CONTENT_LENGTH=2*1024*1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=production, PERMANENT_SESSION_LIFETIME=timedelta(hours=2))
cache = OrderedDict()
cache_lock = RLock()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def environment_identity():
    sources = {name: hashlib.sha256((BASE_DIR / name).read_bytes()).hexdigest()
               for name in ("mpt.py", "ques.py", "app.py")}
    versions = {name: importlib.metadata.version(name) for name in ("numpy", "pandas", "scipy")}
    return {"model": MODEL_VERSION, "sources": sources, "libraries": versions,
            "config": load_config()}


def csrf_token():
    if "nonce" not in session:
        session["nonce"] = secrets.token_hex(16)
        session.permanent = True
    return URLSafeTimedSerializer(app.secret_key, salt="robo-csrf").dumps(session["nonce"])


def check_csrf():
    try:
        nonce = URLSafeTimedSerializer(app.secret_key, salt="robo-csrf").loads(request.form.get("csrf_token", ""), max_age=7200)
        return isinstance(nonce, str) and secrets.compare_digest(nonce, session.get("nonce", ""))
    except BadSignature:
        return False


@app.before_request
def nonce():
    g.nonce = secrets.token_urlsafe(18)


def questionnaire(error=None, status=200, values=None):
    choices = {field.replace("_choice", ""): options for field, _, options in QUESTIONS if field.startswith("be_choice_")}
    return render_template("index.html", tickers=TICKERS, assets=ASSETS, values=values or {},
                           behavior_choices=choices, error=error, csrf_token=csrf_token()), status


def read_inputs(values):
    if any(len(values.getlist(key)) != 1 for key in values):
        raise QuestionnaireError("請勿重複提交相同欄位")
    result = evaluate_questionnaire(values)
    cap = float(values.get("max_weight", "0.40"))
    frequency = int(values.get("rebalance_months", "3"))
    if cap not in CAP_OPTIONS or frequency not in (3, 6, 12):
        raise QuestionnaireError("配置上限或檢視頻率不正確")
    holdings = {ticker: number_from_form(values, "holding_"+ticker, optional=True) for ticker in TICKERS+["CASH"]}
    fields = [field for field,_,_ in QUESTIONS] + [f"be_{i}" for i in (1,2,3)] + [f"ca_{i}" for i in range(1,9)]
    inputs = {field: values.get(field, "").strip() for field in fields}
    inputs.update({"high_interest_debt": values.get("high_interest_debt"), "remarks": result["remarks"],
                   "max_weight": format(cap,".2f"), "rebalance_months": str(frequency)})
    inputs.update({"holding_"+ticker: repr(value) for ticker,value in holdings.items()})
    return result, cap, frequency, holdings, inputs


def calculate(snapshot, result, cap, frequency):
    identity = environment_identity()
    key = digest({"data": snapshot.version, "environment": identity, "policy": result["policy"],
                  "cap": cap, "frequency": frequency})
    with cache_lock:
        if key not in cache:
            cache[key] = analyze_snapshot(snapshot, result["policy"], cap, frequency, load_config())
            while len(cache) > 24:
                cache.popitem(last=False)
        cache.move_to_end(key)
        return cache[key], identity


def package_for(snapshot, analysis, result, inputs, identity):
    frame = snapshot.prices.to_csv(index_label="Date", float_format="%.8f", lineterminator="\n")
    data_hash = hashlib.sha256(frame.encode("utf-8")).hexdigest()
    body = {"format": "robo-report-v2", "environment": identity, "inputs": inputs,
            "data_as_of": snapshot.as_of, "prices_csv": frame, "data_sha256": data_hash,
            "policy": result["policy"],
            "expected_weights": {ticker: round(weight,10) for ticker,weight in analysis["portfolio"]["weights"].items()}}
    body["report_id"] = digest(body)
    return body


def render_report(result, cap, frequency, holdings, inputs, *, snapshot=None, archived=False, expected=None):
    blockers = list(result["allocation_blockers"])
    analysis = plan = package = None
    if not blockers:
        try:
            snapshot = snapshot or load_snapshot()
            analysis, identity = calculate(snapshot, result, cap, frequency)
            weights = [analysis["portfolio"]["weights"][ticker] for ticker in TICKERS+["CASH"]]
            if expected is not None and any(abs(analysis["portfolio"]["weights"][ticker] - expected[ticker]) > 1e-8 for ticker in TICKERS+["CASH"]):
                raise QuestionnaireError("重現結果與封存權重不一致，請確認運算環境")
            plan = rebalance_plan(holdings, result["investment_amount"], weights, load_config())
            package = package_for(snapshot, analysis, result, inputs, identity)
        except DataUnavailable as exc:
            blockers.append(str(exc))
        except QuestionnaireError:
            raise
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            app.logger.warning("Model unavailable: %s", exc)
            blockers.append("模型暫時無法完成計算，請確認資料或設定")
            analysis = None
    images = report_images(analysis, result["dimensions"])
    return render_template("report.html", result=result, policy=result["policy"], analysis=analysis,
                           plan=plan, blockers=blockers, images=images, package=package,
                           archived=archived, assets=ASSETS, config=load_config(), cap=cap,
                           frequency=frequency, csrf_token=csrf_token())


@app.get("/")
def index():
    return questionnaire()


@app.post("/analyze")
def analyze():
    if not check_csrf():
        return questionnaire("表單已過期，請重新送出", 400, request.form)
    try:
        if request.content_length and request.content_length > 64*1024:
            raise QuestionnaireError("問卷內容過大")
        return render_report(*read_inputs(request.form))
    except (QuestionnaireError, ValueError) as exc:
        return questionnaire(str(exc), 400, request.form)


@app.post("/reproduce")
def reproduce():
    if not check_csrf():
        return questionnaire("表單已過期，請重新送出", 400)
    try:
        upload = request.files.get("replay_file")
        if upload is None:
            raise QuestionnaireError("請選擇從本站下載的重現 JSON")
        package = json.loads(upload.read().decode("utf-8"))
        if not isinstance(package, dict) or package.get("format") != "robo-report-v2":
            raise QuestionnaireError("重現檔格式不正確")
        report_id = package.pop("report_id", None)
        if report_id != digest(package):
            raise QuestionnaireError("重現檔內容已改變或損壞")
        if package["environment"] != environment_identity():
            raise QuestionnaireError("程式或數值套件版本已改變，不能宣稱精確重現；請使用原版本環境")
        csv = package["prices_csv"]
        if not isinstance(csv, str) or hashlib.sha256(csv.encode("utf-8")).hexdigest() != package["data_sha256"]:
            raise QuestionnaireError("封存行情驗證失敗")
        prices = validate_prices(pd.read_csv(io.StringIO(csv), index_col=0), require_fresh=False)
        if prices.index[-1].strftime("%Y-%m-%d") != package["data_as_of"]:
            raise QuestionnaireError("封存行情日期不一致")
        if not isinstance(package["inputs"], dict) or not all(isinstance(v,str) for v in package["inputs"].values()):
            raise QuestionnaireError("封存問卷格式不正確")
        from werkzeug.datastructures import MultiDict
        result, cap, frequency, holdings, inputs = read_inputs(MultiDict(package["inputs"]))
        if digest(result["policy"]) != digest(package["policy"]):
            raise QuestionnaireError("個人化參數驗證失敗")
        expected = package["expected_weights"]
        if set(expected) != set(TICKERS+["CASH"]) or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not 0<=v<=1 for v in expected.values()):
            raise QuestionnaireError("封存配置格式不正確")
        snapshot = Snapshot(prices, prices.pct_change(fill_method=None).iloc[1:], package["data_sha256"], package["data_as_of"])
        return render_report(result, cap, frequency, holdings, inputs, snapshot=snapshot, archived=True, expected=expected)
    except (QuestionnaireError, ValueError, TypeError, KeyError, OSError, DataUnavailable) as exc:
        return questionnaire(str(exc) if isinstance(exc,(QuestionnaireError,DataUnavailable)) else "無法讀取重現檔，請確認完整 JSON 檔案", 400)


@app.get("/healthz")
def healthz():
    try:
        snapshot = load_snapshot()
        return {"status":"ready", "data_as_of":snapshot.as_of, "rows":len(snapshot.prices), "model":MODEL_VERSION}
    except DataUnavailable:
        return {"status":"unavailable", "message":"行情資料尚未就緒"}, 503


@app.after_request
def headers(response):
    response.headers.update({"Cache-Control":"no-store", "X-Content-Type-Options":"nosniff",
                             "Referrer-Policy":"no-referrer", "X-Frame-Options":"DENY"})
    response.headers["Content-Security-Policy"] = ("default-src 'self'; "
        f"script-src 'self' 'nonce-{g.nonce}' https://cdn.tailwindcss.com https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'self'")
    if production:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    return questionnaire("請求無法處理；檔案上限 2 MB，請回首頁重試", error.code)


@app.errorhandler(Exception)
def internal_error(error):
    app.logger.error("Unexpected application failure: %s", type(error).__name__)
    return questionnaire("服務暫時無法完成，請稍後再試", 500)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT","5000")), debug=False)

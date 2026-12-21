"""Web routes and reproducible report packages. Run: python app.py."""
from collections import OrderedDict
from datetime import date, timedelta
import hashlib
import importlib.metadata
import io
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from threading import RLock
import urllib.error
import urllib.request

if __name__ == "__main__":
    import argparse
    import importlib.util
    parser = argparse.ArgumentParser(description="理財機器人：本機網站或啟動診斷")
    parser.add_argument("--check", action="store_true", help="檢查套件、HTML、行情與完整報告")
    parser.add_argument("--port", type=int, default=None, help="本機連接埠，例如 5001")
    start_args = parser.parse_args()
    missing = [name for name in ("flask", "numpy", "pandas", "scipy")
               if importlib.util.find_spec(name) is None]
    if missing:
        print("缺少套件：" + ", ".join(missing))
        print("目前 Python：" + sys.executable)
        print('請先執行："' + sys.executable + '" -m pip install -r "' + str(Path(__file__).with_name("requirements.txt")) + '"')
        sys.exit(1)

import pandas as pd
from flask import Flask, render_template, request, session, g, Response
from itsdangerous import URLSafeTimedSerializer, BadSignature
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException

from mpt import (ASSETS, TICKERS, BASE_DIR, DataUnavailable, Snapshot,
                 load_snapshot, validate_prices, analyze_snapshot, rebalance_plan,
                 load_config, report_images, MODEL_VERSION, unavailable_analysis, purchase_plan,
                 estimates, allocate, today_taipei, run_monte_carlo)
from ques import QUESTIONS, FOLLOW_UPS, evaluate_questionnaire, number_from_form, QuestionnaireError

app = Flask(__name__)
production = os.environ.get("ROBO_ENV") == "production"
secret = os.environ.get("SECRET_KEY")
if production and (not secret or len(secret) < 32):
    raise RuntimeError("ROBO_ENV=production 必須設定至少 32 字元的固定 SECRET_KEY；本機 HTTP 請取消 ROBO_ENV")
app.config.update(SECRET_KEY=secret or secrets.token_hex(32), MAX_CONTENT_LENGTH=2 * 1024 * 1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=production, PERMANENT_SESSION_LIFETIME=timedelta(hours=2))
cache = OrderedDict()
cache_lock = RLock()

SCENARIOS = {"reserve": "預備金增加 3 萬元", "horizon": "用錢期限延長一級",
             "payments": "每月還款減少 5,000 元"}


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
        nonce = URLSafeTimedSerializer(app.secret_key, salt="robo-csrf").loads(
            request.form.get("csrf_token", ""), max_age=7200)
        return isinstance(nonce, str) and secrets.compare_digest(nonce, session.get("nonce", ""))
    except BadSignature:
        return False


@app.before_request
def nonce():
    g.nonce = secrets.token_urlsafe(18)


def sync_github_csv_to_temp():
    """若設定 GITHUB_PRICES_CSV_URL，先原子下載到暫存／快取 CSV，失敗則退回既有快取。"""
    url = os.environ.get("GITHUB_PRICES_CSV_URL", "").strip()
    if not url:
        return
    cache_path = Path(os.environ.get("PRICES_CACHE_PATH", str(BASE_DIR / ".cache" / "github_prices.csv")))
    ttl = max(0, int(os.environ.get("PRICES_TTL_SECONDS", "3600")))
    token = os.environ.get("GITHUB_TOKEN", "").strip() or None

    import time
    if cache_path.exists() and (time.time() - cache_path.stat().st_mtime) < ttl:
        return

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "robo-advisor-csv-loader"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            payload = resp.read()
        if not payload.strip():
            return
        fd, tmp_name = tempfile.mkstemp(prefix=".prices_", suffix=".csv", dir=cache_path.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
            os.replace(tmp_path, cache_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        app.logger.warning("GitHub CSV download skipped, fallback to local cache: %s", exc)


def get_snapshot(preferred=None):
    if preferred is not None:
        return preferred
    sync_github_csv_to_temp()
    return load_snapshot()


def questionnaire(error=None, status=200, values=None):
    choices = {field.replace("_choice", ""): options for field, _, options in QUESTIONS if field.startswith("be_choice_")}
    return render_template("index.html", tickers=TICKERS, assets=ASSETS, values=values or {},
                           behavior_choices=choices, follow_up_questions=FOLLOW_UPS,
                           error=error, csrf_token=csrf_token()), status


def report_upload(error=None, status=200):
    return render_template("report.html", upload_only=True, error=error, csrf_token=csrf_token()), status


def read_inputs(values):
    if any(len(values.getlist(key)) != 1 for key in values):
        raise QuestionnaireError("請勿重複提交相同欄位")
    cap, frequency = 0.40, 3
    holdings = {ticker: number_from_form(values, "holding_" + ticker, optional=True) for ticker in TICKERS}
    investment = number_from_form(values, "ca_4")
    result = evaluate_questionnaire(values, funding_amount=investment)
    fields = [field for field, _, _ in QUESTIONS] + [f"be_{i}" for i in (1, 2, 3)] + [f"ca_{i}" for i in range(1, 9)]
    inputs = {field: values.get(field, "").strip() for field in fields}
    inputs.update({"high_interest_debt": values.get("high_interest_debt"), "remarks": result["remarks"],
                   "max_weight": format(cap, ".2f"), "rebalance_months": str(frequency)})
    inputs.update({"holding_" + ticker: repr(value) for ticker, value in holdings.items()})
    sim = result["simulation"]
    inputs.update(goal_label=sim["goal_label"], goal_amount=repr(sim["goal_amount"]),
                  monthly_contribution=repr(sim["monthly_requested"]), simulation_years=str(sim["years"]))
    inputs.update(result["follow_ups"])
    inputs.update(result["confirmations"])
    inputs["fu_debt_amount"] = repr(result["high_interest_amount"])
    for ticker in TICKERS:
        field = "quote_" + ticker
        value = number_from_form(values, field, optional=True)
        if values.get(field, "").strip() and value <= 0:
            raise QuestionnaireError("參考股價必須大於零，沒有價格請留空。")
        inputs[field] = repr(value) if value else ""
    inputs["quote_as_of"] = values.get("quote_as_of", "").strip()[:40]
    if any(inputs["quote_" + t] for t in TICKERS):
        if not all(inputs["quote_" + t] for t in TICKERS):
            raise QuestionnaireError("請完整填寫八檔 ETF 的參考價格。")
        try:
            quote_date = date.fromisoformat(inputs["quote_as_of"])
        except ValueError as exc:
            raise QuestionnaireError("請填寫有效的參考價格日期。") from exc
        if quote_date > today_taipei():
            raise QuestionnaireError("參考價格日期不可晚於今天。")
    scenario_name = values.get("scenario_key", "")
    if scenario_name in SCENARIOS:
        inputs["scenario_key"] = scenario_name
        inputs["original_report_id"] = values.get("original_report_id", "")[:64]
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
    frame = snapshot.prices.to_csv(index_label="Date", float_format="%.17g", lineterminator="\n") if snapshot else None
    data_hash = hashlib.sha256(frame.encode("utf-8")).hexdigest() if frame else None
    body = {"format": "robo-report-eight-v6", "environment": identity, "inputs": inputs,
            "data_as_of": snapshot.as_of if snapshot else None, "prices_csv": frame, "data_sha256": data_hash,
            "unavailable": not analysis["market_available"], "recommendation_reason": analysis.get("reason"),
            "policy": result["policy"],
            "execution_prices": snapshot.execution_prices if snapshot else None,
            "expected_weights": {ticker: round(weight, 10) for ticker, weight in analysis["portfolio"]["weights"].items()}}
    body["report_id"] = digest(body)
    return body


def render_report(result, cap, frequency, holdings, inputs, *, snapshot=None, archived=False,
                  expected=None, fallback_reason=None, expected_purchases=None, expected_simulation=None):
    concerns = list(result["allocation_concerns"])
    identity = environment_identity()
    if fallback_reason is not None:
        analysis = unavailable_analysis(fallback_reason, snapshot)
    else:
        try:
            if archived and snapshot is None:
                raise DataUnavailable("封存報告沒有有效行情")
            snapshot = get_snapshot(snapshot)
            analysis, identity = calculate(snapshot, result, cap, frequency)
        except DataUnavailable as exc:
            snapshot = None
            analysis = unavailable_analysis(str(exc))
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            app.logger.warning("Model unavailable: %s", exc)
            analysis = unavailable_analysis("ETF 模型計算未完成，請更新資料並重新檢查；不以虛構配置取代。", snapshot)
    if expected is not None and (set(expected) != set(analysis["portfolio"]["weights"])
            or any(abs(w - expected[t]) > 1e-8 for t, w in analysis["portfolio"]["weights"].items())):
        raise QuestionnaireError("重現結果與封存權重不一致，請確認運算環境")
    if analysis["market_available"]:
        limits = analysis["portfolio"]["limits"]
        if limits["risk_target_unreachable"]:
            concerns.append(f"期望年化波動 {limits['requested_vol']:.2%} 低於限制下最低可達 {limits['minimum_vol']:.2%}；本次提供最低波動 ETF 配置，仍可能超過你的損失承受範圍。")
        weights = [analysis["portfolio"]["weights"][t] for t in TICKERS]
        plan = rebalance_plan(holdings, result["funding"]["investable"], weights, load_config())
    else:
        concerns.append(analysis["reason"])
        plan = None
    analysis = dict(analysis)
    simulation = None
    if analysis["market_available"]:
        sim = result["simulation"]
        initial = result["funding"]["investable"] + sum(holdings.values())
        simulation = run_monte_carlo(snapshot, analysis["portfolio"]["weights"], initial,
                                   sim["monthly_effective"], sim["years"], sim["goal_amount"], load_config())
    analysis["simulation"] = simulation
    if expected_simulation is not None and digest(simulation) != digest(expected_simulation):
        raise QuestionnaireError("重現情境模擬不一致，請確認原版本環境")
    images = report_images(analysis, result["dimensions"])
    user_quotes = {t: float(inputs.get("quote_" + t) or 0) for t in TICKERS}
    quotes = user_quotes if any(user_quotes.values()) else snapshot.execution_prices if snapshot else None
    if (any(user_quotes.values()) and snapshot and inputs.get("quote_as_of")
            and (date.fromisoformat(snapshot.as_of) - date.fromisoformat(inputs["quote_as_of"])).days > 7):
        quotes = None
    purchases = purchase_plan(holdings, result["investment_amount"], analysis["portfolio"]["weights"],
                              quotes, result["funding"]["reserved"], load_config()) if analysis["market_available"] else {
                                  "ready": False, "reason": "行情或模型未就緒，無法試算 ETF 買入。"}
    purchases["source"] = "使用者輸入" if any(user_quotes.values()) else "行情來源未調整收盤價"
    purchases["as_of"] = inputs.get("quote_as_of") if any(user_quotes.values()) else snapshot.as_of if snapshot else None
    if expected_purchases is not None and digest(purchases) != digest(expected_purchases):
        raise QuestionnaireError("重現股數與費用結果不一致，請確認運算環境")
    package = package_for(snapshot, analysis, result, inputs, identity)
    package.pop("report_id")
    package["expected_purchases"] = purchases
    package["expected_simulation"] = simulation
    package["report_id"] = digest(package)
    sensitivity = scenario_options(snapshot, result, holdings, inputs, cap)
    return render_template("report.html", result=result, policy=result["policy"], analysis=analysis,
                           plan=plan, concerns=concerns, images=images, package=package, inputs=inputs,
                           archived=archived, assets=ASSETS, config=load_config(), cap=cap,
                           frequency=frequency, csrf_token=csrf_token(), holdings=holdings,
                           purchases=purchases, sensitivity=sensitivity,
                           scenario_label=SCENARIOS.get(inputs.get("scenario_key")))


def scenario_inputs(inputs, choice):
    values = dict(inputs)
    if choice == "reserve":
        values["ca_3"] = repr(min(float(values["ca_3"]) + 30000, 1e12))
        values["confirm_funds"] = "separate"
    elif choice == "horizon":
        values["tr_3"] = str(min(int(values["tr_3"]) + 1, 4))
    elif choice == "payments":
        values["ca_6"] = repr(max(float(values["ca_6"]) - 5000, 0))
    else:
        raise QuestionnaireError("試算條件不正確")
    return values


def scenario_options(snapshot, result, holdings, inputs, cap):
    if snapshot is None:
        return []
    try:
        _, covariance, _, posterior = estimates(snapshot.returns, load_config())
    except (ValueError, RuntimeError, TypeError, KeyError):
        return []
    options = []
    for choice, label in SCENARIOS.items():
        try:
            candidate, _, _, _, _ = read_inputs(MultiDict(scenario_inputs(inputs, choice)))
            weights = allocate(posterior, covariance, candidate["policy"], cap, load_config())
            options.append({"key": choice, "label": label,
                            "vol": float((weights @ covariance @ weights) ** .5),
                            "equity": float(sum(weights[i] for i, t in enumerate(TICKERS) if ASSETS[t]["group"] == "equity")),
                            "investable": candidate["funding"]["investable"]})
        except (QuestionnaireError, ValueError, RuntimeError):
            options.append({"key": choice, "label": label, "error": "此情境需先確認輸入或資料"})
    return options


@app.get("/")
def index():
    return questionnaire()


@app.post("/analyze")
def analyze():
    if not check_csrf():
        return questionnaire("表單已過期，請重新送出", 400, request.form)
    try:
        if request.content_length and request.content_length > 64 * 1024:
            raise QuestionnaireError("問卷內容過大")
        return render_report(*read_inputs(request.form))
    except (QuestionnaireError, ValueError) as exc:
        return questionnaire(str(exc), 400, request.form)


@app.post("/reproduce")
def reproduce():
    if not check_csrf():
        return report_upload("表單已過期，請重新送出", 400)
    try:
        upload = request.files.get("replay_file")
        if upload is None:
            raise QuestionnaireError("請選擇從本站下載的重現 JSON")
        package = json.loads(upload.read().decode("utf-8"))
        if not isinstance(package, dict) or package.get("format") != "robo-report-eight-v6":
            raise QuestionnaireError("重現檔格式不正確")
        report_id = package.pop("report_id", None)
        if report_id != digest(package):
            raise QuestionnaireError("重現檔內容已改變或損壞")
        if package["environment"] != environment_identity():
            raise QuestionnaireError("程式或數值套件版本已改變，不能宣稱精確重現；請使用原版本環境")
        csv_text = package["prices_csv"]
        if csv_text is not None and (not isinstance(csv_text, str) or hashlib.sha256(csv_text.encode("utf-8")).hexdigest() != package["data_sha256"]):
            raise QuestionnaireError("封存行情驗證失敗")
        prices = validate_prices(pd.read_csv(io.StringIO(csv_text), index_col=0, converters={t: float for t in TICKERS}), require_fresh=False) if csv_text is not None else None
        if prices is not None and prices.index[-1].strftime("%Y-%m-%d") != package["data_as_of"]:
            raise QuestionnaireError("封存行情日期不一致")
        if not isinstance(package["unavailable"], bool) or (prices is None and not package["unavailable"]):
            raise QuestionnaireError("封存建議類型不正確")
        if not isinstance(package["inputs"], dict) or not all(isinstance(v, str) for v in package["inputs"].values()):
            raise QuestionnaireError("封存問卷格式不正確")
        result, cap, frequency, holdings, inputs = read_inputs(MultiDict(package["inputs"]))
        if digest(result["policy"]) != digest(package["policy"]):
            raise QuestionnaireError("個人化參數驗證失敗")
        expected = package["expected_weights"]
        if (set(expected) != (set() if package["unavailable"] else set(TICKERS))
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in expected.values())
                or (expected and abs(sum(expected.values()) - 1) > 1e-7)):
            raise QuestionnaireError("封存配置格式不正確")
        quotes = package.get("execution_prices")
        if quotes is not None and (not isinstance(quotes, dict) or set(quotes) != set(TICKERS)
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1e12 for v in quotes.values())):
            raise QuestionnaireError("封存收盤參考價格不正確")
        snapshot = Snapshot(prices, prices.pct_change(fill_method=None).iloc[1:], package["data_sha256"], package["data_as_of"], quotes) if prices is not None else None
        reason = package["recommendation_reason"] if package["unavailable"] else None
        if package["unavailable"] and (not isinstance(reason, str) or not reason):
            raise QuestionnaireError("封存建議說明不正確")
        if (not package["unavailable"] and not isinstance(package.get("expected_simulation"), dict)
                or package["unavailable"] and package.get("expected_simulation") is not None):
            raise QuestionnaireError("封存情境模擬格式不正確")
        if not isinstance(package.get("expected_purchases"), dict):
            raise QuestionnaireError("封存買入試算格式不正確")
        return render_report(result, cap, frequency, holdings, inputs, snapshot=snapshot, archived=True, expected=expected,
                             fallback_reason=reason, expected_purchases=package["expected_purchases"],
                             expected_simulation=package.get("expected_simulation"))
    except (QuestionnaireError, ValueError, TypeError, KeyError, OSError, DataUnavailable) as exc:
        return report_upload(str(exc) if isinstance(exc, (QuestionnaireError, DataUnavailable)) else "無法讀取重現檔，請確認完整 JSON 檔案", 400)


@app.get("/reports")
def reports():
    return report_upload()


@app.post("/scenario")
def scenario():
    if not check_csrf():
        return report_upload("表單已過期，請重新送出", 400)
    try:
        if request.content_length and request.content_length > 1_500_000:
            raise QuestionnaireError("試算資料過大")
        original = json.loads(request.form.get("report_package", ""))
        if (not isinstance(original, dict) or original.get("format") != "robo-report-eight-v6"
                or original.get("environment") != environment_identity()):
            raise QuestionnaireError("原報告版本已改變，請重新評估")
        body = dict(original)
        if body.pop("report_id", None) != digest(body):
            raise QuestionnaireError("原報告資料已改變")
        csv_text = original["prices_csv"]
        if not isinstance(csv_text, str) or hashlib.sha256(csv_text.encode()).hexdigest() != original["data_sha256"]:
            raise QuestionnaireError("此報告沒有可用的封存行情，請更新行情後重新評估")
        if not isinstance(original.get("inputs"), dict) or not all(isinstance(v, str) for v in original["inputs"].values()):
            raise QuestionnaireError("原報告問卷格式不正確")
        prices = validate_prices(pd.read_csv(io.StringIO(csv_text), index_col=0, converters={t: float for t in TICKERS}), require_fresh=False)
        if prices.index[-1].strftime("%Y-%m-%d") != original["data_as_of"]:
            raise QuestionnaireError("封存行情日期不一致")
        quotes = original.get("execution_prices")
        if quotes is not None and (not isinstance(quotes, dict) or set(quotes) != set(TICKERS)
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1e12 for v in quotes.values())):
            raise QuestionnaireError("封存收盤參考價格不正確")
        snapshot = Snapshot(prices, prices.pct_change(fill_method=None).iloc[1:], original["data_sha256"],
                            original["data_as_of"], quotes)
        choice = request.form.get("scenario", "")
        changed = scenario_inputs(original["inputs"], choice)
        changed["scenario_key"] = choice
        changed["original_report_id"] = original["report_id"]
        return render_report(*read_inputs(MultiDict(changed)), snapshot=snapshot, archived=True)
    except (QuestionnaireError, ValueError, KeyError, TypeError, DataUnavailable) as exc:
        return report_upload(str(exc) if isinstance(exc, (QuestionnaireError, DataUnavailable)) else "試算資料無法讀取", 400)


@app.post("/adjust")
def adjust():
    if not check_csrf():
        return report_upload("表單已過期，請重新送出", 400)
    try:
        if request.content_length and request.content_length > 64 * 1024:
            raise QuestionnaireError("內容過大")
        values = json.loads(request.form.get("assessment", ""))
        if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
            raise QuestionnaireError("問卷資料格式不正確")
        for ticker in TICKERS:
            field = "holding_" + ticker
            if len(request.form.getlist(field)) > 1:
                raise QuestionnaireError("請勿重複提交相同欄位")
            raw_val = request.form.get(field, "").strip()
            if raw_val != "":
                values[field] = raw_val
        if request.form.get("quote_mode") == "manual":
            for ticker in TICKERS:
                if len(request.form.getlist("quote_" + ticker)) != 1:
                    raise QuestionnaireError("請完整填寫八檔參考價格，且每欄只能送出一次")
                values["quote_" + ticker] = request.form.get("quote_" + ticker, "").strip()
            values["quote_as_of"] = request.form.get("quote_as_of", "").strip()
        parsed = read_inputs(MultiDict(values))
        app.logger.debug("adjust holdings: %s", parsed[3])
        return render_report(*parsed)
    except (QuestionnaireError, ValueError, TypeError) as exc:
        return report_upload(str(exc) if isinstance(exc, QuestionnaireError) else "無法更新帳戶資料，請重新評估", 400)


@app.post("/export/csv")
def export_csv():
    if not check_csrf():
        return report_upload("表單已過期，請重新送出", 400)
    try:
        if request.content_length and request.content_length > 1_500_000:
            raise QuestionnaireError("匯出資料過大")
        package = json.loads(request.form.get("report_package", ""))
        if not isinstance(package, dict) or package.get("format") != "robo-report-eight-v6":
            raise QuestionnaireError("報告格式不正確")
        body = dict(package)
        if body.pop("report_id", None) != digest(body) or package["environment"] != environment_identity():
            raise QuestionnaireError("報告已改變或版本不符，請重新評估")
        weights = package["expected_weights"]
        if set(weights) != set(TICKERS) or abs(sum(weights.values()) - 1) > 1e-7:
            raise QuestionnaireError("這份報告沒有可匯出的 ETF 配置")
        market_date = date.fromisoformat(package["data_as_of"]).isoformat()
        purchase_rows = package["expected_purchases"].get("rows", [])
        if not isinstance(purchase_rows, list):
            raise QuestionnaireError("買入資料格式不正確")
        for row in purchase_rows:
            if (not isinstance(row, dict) or row.get("ticker") not in TICKERS
                    or type(row.get("shares")) is not int or not 0 <= row["shares"] <= 1e15
                    or isinstance(row.get("total"), bool) or not isinstance(row.get("total"), (int, float))
                    or not 0 <= row["total"] <= 1e15):
                raise QuestionnaireError("買入股數或支出不正確")
        if len({row["ticker"] for row in purchase_rows}) != len(purchase_rows):
            raise QuestionnaireError("買入資料重複")
        import csv
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["報告編號", "行情日期", "ETF代碼", "名稱", "類別", "市場", "權重", "試算買入股數", "含費用支出"])
        rows = {row["ticker"]: row for row in purchase_rows}
        for t in TICKERS:
            if not isinstance(weights[t], (int, float)) or not 0 <= weights[t] <= 1:
                raise QuestionnaireError("配置權重不正確")
            row = rows.get(t, {})
            writer.writerow([package["report_id"], market_date, t, ASSETS[t]["name"], ASSETS[t]["group"], ASSETS[t]["market"],
                             format(weights[t], ".10f"), row.get("shares", ""), row.get("total", "")])
        return Response("\ufeff" + output.getvalue(), content_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="portfolio-' + package["report_id"][:12] + '.csv"'})
    except (ValueError, KeyError, TypeError) as exc:
        return report_upload(str(exc) if isinstance(exc, QuestionnaireError) else "無法匯出報告", 400)


@app.get("/healthz")
def healthz():
    try:
        snapshot = get_snapshot()
        return {"status": "ready", "data_as_of": snapshot.as_of, "rows": len(snapshot.prices), "model": MODEL_VERSION}
    except DataUnavailable:
        return {"status": "unavailable", "message": "行情資料尚未就緒"}, 503


@app.after_request
def headers(response):
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                             "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})
    response.headers["Content-Security-Policy"] = ("default-src 'self'; "
        f"script-src 'self' 'nonce-{g.nonce}'; "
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
    print("啟動的程式：" + str(BASE_DIR / "app.py"))
    print("Python：" + sys.executable)
    if start_args.check:
        client = app.test_client()
        home = client.get("/")
        print("問卷頁：" + str(home.status_code))
        if home.status_code != 200:
            sys.exit(1)
        health = client.get("/healthz")
        print("行情：" + json.dumps(health.get_json(), ensure_ascii=False))
        if health.status_code != 200:
            print('請先執行："' + sys.executable + '" "' + str(BASE_DIR / "update_data.py") + '"')
            sys.exit(1)
        form = {**{f"tr_{i}": "4" for i in range(1, 6)}, **{f"be_choice_{i}": "4" for i in (1, 2, 3)},
                "ca_1": "100000", "ca_2": "30000", "ca_3": "200000", "ca_4": "100000",
                "ca_5": "0", "ca_6": "0", "ca_7": "0", "ca_8": "0", "high_interest_debt": "no"}
        form["confirm_funds"] = "separate"
        import re
        form["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', home.get_data(as_text=True)).group(1)
        report = client.post("/analyze", data=form)
        rendered = report.get_data(as_text=True)
        payload = re.search(r'<script id="report-data"[^>]*>([\s\S]*?)</script>', rendered)
        package = json.loads(payload.group(1))["package"] if payload else None
        if report.status_code != 200 or package is None or package["unavailable"]:
            print("完整報告：失敗，請檢查模型與行情")
            sys.exit(1)
        replay = client.post("/reproduce", data={"csrf_token": form["csrf_token"],
                   "replay_file": (io.BytesIO(json.dumps(package, ensure_ascii=False).encode("utf-8")), "diagnostic.json")},
                   content_type="multipart/form-data")
        replay_payload = re.search(r'<script id="report-data"[^>]*>([\s\S]*?)</script>', replay.get_data(as_text=True))
        reproduced = json.loads(replay_payload.group(1))["package"] if replay_payload else None
        if replay.status_code != 200 or reproduced is None or reproduced["report_id"] != package["report_id"]:
            print("重現驗證：失敗")
            sys.exit(1)
        print("完整報告、圖表圖片、重現驗證：通過（使用診斷範例，未保存個人資料）")
        sys.exit(0)
    try:
        port = start_args.port if start_args.port is not None else int(os.environ.get("PORT", "5000"))
        if not 1024 <= port <= 65535:
            raise ValueError()
    except ValueError:
        print("連接埠需為 1024～65535，請使用 python app.py --port 5001")
        sys.exit(1)
    print(f"請用瀏覽器開啟 http://127.0.0.1:{port} （不要直接開 templates 裡的 HTML）")
    print("此視窗須保持開啟；若連接埠已占用，請改用 python app.py --port 5001")
    app.run(host="127.0.0.1", port=port, debug=False)

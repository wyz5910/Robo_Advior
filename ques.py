from math import isfinite
from flask import abort


# 讀取數字，例如收入、支出和投資金額
def number_from_form(request, name, label):
    raw_value = request.form.get(name, "").strip()

    if not raw_value:
        abort(400, description=f"請填寫{label}")

    try:
        value = float(raw_value)
    except ValueError:
        abort(400, description=f"{label}必須是數字")

    if not isfinite(value) or value < 0 or value > 1000000000000:
        abort(400, description=f"{label}必須是合理的非負數")

    return value


# 檢查使用者是否有選擇有效選項
def choice_from_form(request, name, label, choices):
    value = request.form.get(name, "").strip()

    if value not in choices:
        abort(400, description=f"請選擇{label}")

    return value


# 讀取使用者自己輸入的文字
def text_from_form(request, name, label):
    value = request.form.get(name, "").strip()

    if not value:
        abort(400, description=f"請填寫{label}")

    if len(value) > 1000:
        abort(400, description=f"{label}最多 1000 字")

    return value


def _horizon_score(years: float) -> float:
    """非線性期限指標：1年≈20、3年≈50、5年≈70、10年以上=100。"""
    if years <= 0:
        return 0.0
    if years < 1:
        return years * 20.0
    if years < 3:
        return 20.0 + (years - 1.0) * 15.0
    if years < 5:
        return 50.0 + (years - 3.0) * 10.0
    if years < 10:
        return 70.0 + (years - 5.0) * 6.0
    return 100.0


def _behavior_factor(loss_action: str, feeling: str, peer_action: str) -> float:
    """依行為與情緒作答計算折減係數，避免高風險意願被過度放大。"""
    factor = 1.0

    if loss_action == "sell_all":
        factor *= 0.80
    elif loss_action == "sell_some":
        factor *= 0.92
    elif loss_action == "unsure":
        factor *= 0.95

    if feeling == "affected":
        factor *= 0.85
    elif feeling == "anxious":
        factor *= 0.90
    elif feeling == "worried":
        factor *= 0.96

    if peer_action == "switch":
        factor *= 0.93
    elif peer_action == "unsure":
        factor *= 0.97

    return max(0.60, min(1.0, factor))


def evaluate_questionnaire(request):
    # 一、讀取四題風險問卷（每題 0、1、2、3 分，滿分 12 分換算 100 分）
    risk_answers = []
    for i in range(1, 5):
        answer = choice_from_form(
            request, f"risk_{i}", f"風險問卷第 {i} 題", ["0", "1", "2", "3"]
        )
        risk_answers.append(int(answer))

    risk_total = sum(risk_answers)
    tolerance_score = risk_total / 12.0 * 100.0

    # 二、投資目標與投資年限
    purpose = choice_from_form(
        request, "purpose", "投資目標",
        ["retirement", "house", "education", "growth", "other"]
    )

    purpose_note = ""
    if purpose == "other":
        purpose_note = text_from_form(request, "purpose_note", "其他投資目標")

    years = number_from_form(request, "years", "投資年限")
    if years <= 0 or years > 100:
        abort(400, description="投資年限必須大於 0，且不超過 100 年")

    # 三、行為與情緒
    loss_action = choice_from_form(
        request, "loss_action", "下跌時的反應",
        ["sell_all", "sell_some", "hold", "buy", "unsure"]
    )
    feeling = choice_from_form(
        request, "feeling", "面對市場波動的感受",
        ["calm", "worried", "anxious", "affected"]
    )
    peer_action = choice_from_form(
        request, "peer_action", "面對他人報酬的選擇",
        ["stay", "research", "switch", "unsure"]
    )

    loss_text = text_from_form(request, "loss_text", "下跌反應的原因")
    feeling_text = text_from_form(request, "feeling_text", "市場感受的說明")
    peer_text = text_from_form(request, "peer_text", "面對他人報酬的說明")

    # 四、基本財務資料
    income = number_from_form(request, "income", "每月稅後收入")
    expenses = number_from_form(request, "expenses", "每月必要生活支出")
    cash = number_from_form(request, "cash", "可立即動用的現金總額")
    planned = number_from_form(request, "planned_investment", "預計新增投入金額")

    income_stable = choice_from_form(
        request, "income_stable", "收入是否穩定", ["yes", "no"]
    )
    has_debt = choice_from_form(request, "has_debt", "是否有負債", ["yes", "no"])
    has_upcoming = choice_from_form(
        request, "has_upcoming", "是否有近期必要支出", ["yes", "no"]
    )
    has_holdings = choice_from_form(
        request, "has_holdings", "是否有現有投資持倉", ["yes", "no"]
    )

    followups = []

    # 五、收入不固定時，追問較低收入月份
    lower_income = None
    if income_stable == "no":
        lower_income = number_from_form(request, "lower_income", "較低收入月份的收入")
        followups.append("已詢問較低收入月份的收入")

    # 六、有負債時，追問每月還款與負債情況
    monthly_debt = 0.0
    debt_rate = None
    debt_note = ""
    if has_debt == "yes":
        monthly_debt = number_from_form(request, "monthly_debt", "每月還款金額")
        debt_rate = number_from_form(request, "debt_rate", "負債年利率")
        if debt_rate > 100:
            abort(400, description="負債年利率不能超過 100%")
        debt_note = text_from_form(request, "debt_note", "負債種類與到期情況")
        followups.append("已詢問負債與還款情況")

    # 七、有近期必要支出時，保留需從現金支出的金額
    upcoming = 0.0
    upcoming_note = ""
    upcoming_flexible = ""
    if has_upcoming == "yes":
        upcoming = number_from_form(request, "upcoming", "需從現金保留的近期支出")
        upcoming_note = text_from_form(request, "upcoming_note", "支出用途與時間")
        upcoming_flexible = choice_from_form(
            request, "upcoming_flexible", "支出日期能否延後", ["yes", "no"]
        )
        followups.append("已詢問近期支出的金額、時間與彈性")

    # 八、不能接受損失時，確認是否要求本金保障與差異說明
    guarantee = "no"
    if risk_answers[1] == 0:
        guarantee = choice_from_form(
            request, "guarantee", "是否要求本金保障", ["yes", "no"]
        )
        followups.append("已確認本金保障需求")

    contradiction_note = ""
    if risk_answers[1] == 0:
        if risk_answers[2] > 0 or risk_answers[3] > 0 or loss_action in ["hold", "buy"]:
            contradiction_note = text_from_form(
                request, "contradiction_note", "風險選項差異的說明"
            )
            followups.append("已請使用者說明風險選項的差異")

    if has_holdings == "yes":
        followups.append("使用者有現有持倉，需在後續頁面填寫明細")

    # 九、計算預備金、需保留資金與可新增投入金額
    monthly_need = expenses + monthly_debt
    monthly_surplus = income - monthly_need

    reserve_months = 3 if income_stable == "yes" else 6
    emergency_reserve = monthly_need * reserve_months
    required_cash = emergency_reserve + upcoming
    available_cash = max(cash - required_cash, 0.0)
    investment_amount = min(planned, available_cash)

    # 十、期限、現金保留與行為一致性折減後的綜合風險指標
    horizon_limit = _horizon_score(years)
    cash_limit = min(cash / required_cash, 1.0) * 100.0 if required_cash > 0 else 100.0
    behavior_factor = _behavior_factor(loss_action, feeling, peer_action)

    base_score = min(tolerance_score, horizon_limit, cash_limit)
    score = max(0.0, min(100.0, base_score * behavior_factor))

    if score < 40:
        investor_type = "保守型"
    elif score < 70:
        investor_type = "穩健型"
    else:
        investor_type = "成長型"

    risk_aversion = 15.0 - 13.0 * score / 100.0

    # 十一、整理報告提醒
    warnings = []
    if monthly_need == 0:
        warnings.append("必要支出與還款均為零，請確認輸入")
    if monthly_surplus <= 0:
        warnings.append("每月沒有正結餘，請確認後續資金來源")
    if lower_income is not None and lower_income < monthly_need:
        warnings.append("較低收入月份可能不足以支付必要支出")
    if has_debt == "yes" and debt_rate is not None and debt_rate >= 8:
        warnings.append(f"負債年利率 {debt_rate:.1f}% 偏高，建議優先評估提前清償")
    if has_upcoming == "yes" and upcoming_flexible == "no" and years < 5:
        warnings.append("短期不可延後支出與投資期限重疊，需留意到期前波動")
    if cash < required_cash:
        warnings.append("現金不足以涵蓋需要保留的資金")
    if investment_amount < planned:
        warnings.append("保留必要資金後，可新增投入低於預計金額")
    if horizon_limit < tolerance_score:
        warnings.append("投資年限限制了綜合風險指標")
    if cash_limit < tolerance_score:
        warnings.append("資金保留不足限制了綜合風險指標")
    if behavior_factor < 1.0:
        warnings.append(f"行為與情緒作答觸發折減係數 {behavior_factor:.2f}")

    # 十二、暫停新增投入配置的硬性條件
    allocation_blockers = []
    if guarantee == "yes":
        allocation_blockers.append("你要求本金保障，ETF 無法提供此保證")
    if investment_amount <= 0:
        allocation_blockers.append("目前沒有可新增投入的現金")
    if monthly_need == 0:
        allocation_blockers.append("請先確認每月必要支出")

    return {
        "questionnaire_version": "1.1",
        "risk_answers": risk_answers,
        "tolerance_score": tolerance_score,
        "horizon_limit": horizon_limit,
        "cash_limit": cash_limit,
        "behavior_factor": behavior_factor,
        "score": score,
        "investor_type": investor_type,
        "risk_aversion": risk_aversion,
        "purpose": purpose,
        "purpose_note": purpose_note,
        "years": years,
        "loss_action": loss_action,
        "loss_text": loss_text,
        "feeling": feeling,
        "feeling_text": feeling_text,
        "peer_action": peer_action,
        "peer_text": peer_text,
        "income": income,
        "income_stable": income_stable,
        "lower_income": lower_income,
        "expenses": expenses,
        "has_debt": has_debt,
        "monthly_debt": monthly_debt,
        "debt_rate": debt_rate,
        "debt_note": debt_note,
        "cash": cash,
        "planned_investment": planned,
        "has_upcoming": has_upcoming,
        "upcoming": upcoming,
        "upcoming_note": upcoming_note,
        "upcoming_flexible": upcoming_flexible,
        "has_holdings": has_holdings,
        "guarantee": guarantee,
        "contradiction_note": contradiction_note,
        "monthly_need": monthly_need,
        "monthly_surplus": monthly_surplus,
        "reserve_months": reserve_months,
        "emergency_reserve": emergency_reserve,
        "required_cash": required_cash,
        "cash_gap": max(required_cash - cash, 0.0),
        "available_cash": available_cash,
        "investment_amount": investment_amount,
        "followups": followups,
        "warnings": warnings,
        "allocation_blockers": allocation_blockers,
    }

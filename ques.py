from math import isfinite
import re
from flask import abort

def number_from_form(request,name):
    raw_value = request.form.get(name)
    if raw_value is None or not raw_value.strip():
        abort(400, description="請填寫所有財務條件")
    try:
        value = float(raw_value)
    except ValueError:
        abort(400, description="財務金額必須是數字")

    if not isfinite(value) or value < 0:
        abort(400, description=f"{name} 必須是有限的非負數")
    return value


def contains_unnegated_keyword(text, keyword):
    negations = (
        "不會", "不会", "不想", "不再", "不應", "不应", "避免", "不打算",
        "拒絕", "拒绝", "沒有", "没有", "不",
    )
    clauses = re.split(r"[，。！？；、,.!?;\n]|但是|然而|可是|不過|但", text)
    for clause in clauses:
        start = 0
        while True:
            position = clause.find(keyword, start)
            if position == -1:
                break
            prefix = clause[max(0, position - 8):position]
            if not any(negation in prefix for negation in negations):
                return True
            start = position + len(keyword)
    return False


def behavior_answer_score(answer, balanced_keywords, impulsive_keywords):
    text = (answer or "").strip().lower()
    balanced_matches = [
        word for word in balanced_keywords if contains_unnegated_keyword(text, word)
    ]
    impulsive_matches = [
        word for word in impulsive_keywords if contains_unnegated_keyword(text, word)
    ]
    balanced_hits = min(2, len(balanced_matches))
    impulsive_hits = min(2, len(impulsive_matches))
    score = 2.5 + 0.75 * balanced_hits - 0.75 * impulsive_hits
    return round(max(1, min(4, score)), 1), balanced_matches, impulsive_matches


def behavior_explanation(score):
    if score >= 70:
        return "你傾向以長期計畫和紀律面對波動，較不容易因短期消息頻繁改變策略。"
    if score >= 40:
        return "你大致能保持觀察，但遇到較大波動時，仍需要明確的投入與停利停損規則。"
    return "你對波動較敏感，建議先建立緊急預備金與分散配置，再逐步提高風險資產比例。"



def evaluate_questionnaire(request):
    allowed_answers = {
        "tr_1": {1, 2, 3,4, 5},
        "tr_2": {1, 2, 3, 4},
        "tr_3": {1, 2, 3, 4},
        "tr_4": {1, 2, 3, 4},
        "tr_5": {1, 2, 3, 4},
    }
    tr_values = []
    for field, allowed_values in allowed_answers.items():
        try:
            value = int(request.form.get(field, ""))
        except ValueError:
            abort(400, description="請完成所有風險評估選項")
        if value not in allowed_values:
            abort(400, description="風險評估選項格式不正確")
        tr_values.append(value)

    tr_score = sum(tr_values)
    traditional_score = round((tr_score-5) / (21-5) * 100)

    behavior_answers = [
        (request.form.get("be_1") or "").strip(),
        (request.form.get("be_2") or "").strip(),
        (request.form.get("be_3") or "").strip()
    ]
    if any(not answer for answer in behavior_answers):
        abort(400, description="請完成所有行為評估回答")
    if any(len(answer) > 1000 for answer in behavior_answers):
        abort(400, description="每段行為評估回答最多 1000 字")
    behavior_questions = [
        {
            "label": "市場下跌時的反應",
            "balanced": ["逢低加碼", "長期持有", "繼續持有", "定期定額", "觀望", "不恐慌", "冷靜", "按計畫", "依計畫", "分批"],
            "impulsive": ["恐慌賣", "全部賣出", "清倉", "割肉", "立刻賣出"],
        },
        {
            "label": "面對市場波動的感受",
            "balanced": ["冷靜", "理性", "觀察", "平常心", "有信心", "長期", "按計畫"],
            "impulsive": ["焦慮", "不安", "恐慌", "害怕", "失眠", "緊張", "後悔"],
        },
        {
            "label": "面對他人高報酬時的選擇",
            "balanced": ["不追高", "不會追高", "不跟風", "不會跟風", "不會改變策略", "維持原有策略", "堅持原有", "原有計畫", "分散", "不比較", "紀律", "定期定額"],
            "impulsive": ["追高", "改變原有策略", "全部投入", "借錢", "跟風", "羨慕", "馬上買"],
        },
    ]
    behavior_details = []
    raw_behavior_scores = []
    for answer, question in zip(behavior_answers, behavior_questions):
        raw_score, balanced_matches, impulsive_matches = behavior_answer_score(
            answer, question["balanced"], question["impulsive"]
        )
        raw_behavior_scores.append(raw_score)
        if not balanced_matches and not impulsive_matches:
            answer_explanation = "沒有辨識到相關關鍵字，這題先給中性分數。"
        elif raw_score >= 3.25:
            answer_explanation = "回答呈現較穩定、重視計畫的反應。"
        elif raw_score <= 1.75:
            answer_explanation = "回答顯示面對波動時，可能較容易受到情緒或短期消息影響。"
        else:
            answer_explanation = "回答中有穩定與情緒反應並存的訊號，建議搭配明確的投資規則。"
        behavior_details.append({
            "label": question["label"],
            "score": raw_score,
            "balanced_matches": balanced_matches,
            "impulsive_matches": impulsive_matches,
            "explanation": answer_explanation,
        })

    behavior_score = round(((sum(raw_behavior_scores) / len(raw_behavior_scores)) - 1) / 3 * 100)
    behavior_summary = behavior_explanation(behavior_score)

    income = number_from_form(request,"ca_1")
    expenses = number_from_form(request,"ca_2")
    emergency = number_from_form(request,"ca_3")
    investment = number_from_form(request,"ca_4")
    future_expenses = number_from_form(request,"ca_5")
    debt = number_from_form(request,"ca_6")
    total_debt = number_from_form(request,"ca_7")

    monthly_surplus = income - expenses - debt
    annual_surplus = max(monthly_surplus, 0) * 12
    monthly_need = expenses + debt


    income_score = 0
    if income > 0:
        surplus_rate = monthly_surplus / income
        if surplus_rate >= 0.3:
            income_score = 20
        elif surplus_rate >= 0.15:
            income_score = 15
        elif surplus_rate > 0:
            income_score = 10
        else:
            income_score = 0

    # 2. 緊急預備金充裕度（幾個月的生活開銷，佔 20 分）
    emergency_months = emergency / monthly_need if monthly_need > 0 else 0
    if emergency_months >= 6:
        emergency_score = 20
    elif emergency_months >= 3:
        emergency_score = 15
    elif emergency_months >= 1:
        emergency_score = 10
    else:
        emergency_score = 0

    # 3. 投資金額配置合理性（佔年結餘比例，佔 20 分）
    investment_score = 0
    if income > 0 and annual_surplus > 0:
        inv_ratio = investment / annual_surplus
        if inv_ratio == 0:
            investment_score = 0
        elif 0 < inv_ratio <= 1.0:
            investment_score = 20
        elif inv_ratio <= 1.5:
            investment_score = 12
        else:
            investment_score = 5  # 投資超過年結餘，可能過度槓桿

    # 4. 未來大額支出準備（佔安全資金比例，佔 20 分）
    future_score = 0
    if future_expenses <= 0:
        future_score = 20
    elif future_expenses <= emergency + annual_surplus:
        future_score = 20
    elif future_expenses <= (emergency + annual_surplus) * 2:
        future_score = 10
    else:
        future_score = 0

    # 5. 負債健康度（總負債佔年收入比例，佔 20 分）
    debt_score = 0
    if income > 0:
        debt_ratio = total_debt / (income * 12)
        if debt_ratio == 0:
            debt_score = 20
        elif debt_ratio <= 0.5:
            debt_score = 15
        elif debt_ratio <= 1.0:
            debt_score = 10
        else:
            debt_score = 0

    financial_score = income_score + emergency_score + investment_score + future_score + debt_score



    if traditional_score < 40:
        traditional_summary = "你的答案較重視本金穩定，面對市場波動時應優先保留安全緩衝。"
    elif traditional_score < 70:
        traditional_summary = "你能接受部分市場波動，適合在穩定與長期成長之間取得平衡。"
    else:
        traditional_summary = "你對市場波動的接受度較高，但仍應透過分散配置控制集中風險。"

    if financial_score < 40:
        financial_summary = "目前現金流、預備金或負債條件仍需要加強，建議先把財務底盤穩定下來。"
    elif financial_score < 80:
        financial_summary = "財務基礎已有一定程度，但投入速度仍應配合現金流與近期資金需求。"
    else:
        financial_summary = "目前財務條件相對完整，具備持續投資與承受短期波動的基礎。"


    capacity_score = financial_score

    tolerance_score = round(
        traditional_score * 0.7 + behavior_score * 0.3
    )

    score = round(
        capacity_score * 0.5 + tolerance_score * 0.5
    )

    risk_class = min(5, max(1, score // 20 + 1))

    # 記錄需要提醒使用者的財務狀況
    financial_warnings = []

    if monthly_surplus <= 0:
        financial_warnings.append("每月收支沒有結餘")

    if monthly_need <= 0:
        financial_warnings.append("每月必要支出為零，無法評估預備金是否足夠")
    elif emergency_months < 3:
        financial_warnings.append("緊急預備金不足三個月")

    if financial_score < 40:
        financial_warnings.append("財務條件評分低於 40 分")

    # 有上述狀況時，最高先列為第二級，也就是保守型
    if financial_warnings:
        risk_class = min(risk_class, 2)

    if risk_class <= 2:
        investor_type = "保守型"
    elif risk_class == 3:
        investor_type = "穩健型"
    else:
        investor_type = "成長型"

    if tolerance_score < capacity_score:
        type_reason = "你的風險意願分數低於財務條件分數。"
    elif capacity_score < tolerance_score:
        type_reason = "你的風險意願分數高於財務條件分數。"
    else:
        type_reason = "你的風險意願與財務承受能力大致相符。"
    
    if financial_warnings:
        type_reason += (
        " 因為" + "、".join(financial_warnings)
        + "，目前先以保守型作為配置參考。"
    )

    dimension_details = [
        {
            "label": "傳統風險",
            "score": traditional_score,
            "color": "#C48678",
            "explanation": traditional_summary,
        },
        {
            "label": "行為與情緒",
            "score": behavior_score,
            "color": "#9BAE91",
            "explanation": behavior_summary,
        },
        {
            "label": "財務條件",
            "score": financial_score,
            "color": "#8C7851",
            "explanation": financial_summary,
        },
    ]


    return {
        "score": score,
        "investment_amount": investment,
        "financial_warnings": financial_warnings,
        "monthly_surplus": monthly_surplus,
        "monthly_need": monthly_need,
        "emergency_months": emergency_months,
        "emergency_gap": max(monthly_need * 3 - emergency, 0),
        "investor_type": investor_type,
        "type_reason": type_reason,
        "dimensions": [traditional_score, behavior_score, financial_score],
        "dimension_details": dimension_details,
        "behavior_details": behavior_details,
        "risk_class": risk_class,
        "capacity_score": capacity_score,
        "tolerance_score": tolerance_score,
    }

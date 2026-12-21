"""Transparent suitability rules; free text never raises a risk category."""
from math import isfinite

QUESTIONS = [
    ("tr_1", "你的年齡區間？", [(5, "未滿 18 歲"), (4, "18–30 歲"), (3, "31–50 歲"), (2, "51–65 歲"), (1, "66 歲以上")]),
    ("tr_2", "你的主要收入狀況？", [(4, "收入穩定，資產充裕"), (3, "收入穩定，有部分儲蓄"), (2, "接案或佣金，收入波動"), (1, "無固定收入，靠積蓄或退休金")]),
    ("tr_3", "這筆資金多久後需要使用？", [(1, "一年內"), (2, "1–3 年"), (3, "3–5 年"), (4, "5 年以上")]),
    ("tr_4", "這筆投資的主要目標？", [(1, "本金保值，不能損失"), (2, "穩健收益"), (3, "長期資本成長"), (4, "追求高報酬，接受劇烈波動")]),
    ("tr_5", "你能接受一年內帳面損失的程度？", [(1, "不能接受損失"), (2, "約 5%–10%"), (3, "約 10%–25%"), (4, "25% 以上")]),
    ("be_choice_1", "組合一個月內跌 20%，你最可能怎麼做？", [(1, "全部賣出，難以承受"), (2, "減少投資，重新評估"), (3, "先確認財務需求，按原計畫持有"), (4, "確認風險與資金足夠後按計畫分批投入")]),
    ("be_choice_2", "市場劇烈波動時，對生活的影響？", [(1, "焦慮失眠，影響日常生活"), (2, "明顯不安，頻繁查看行情"), (3, "有些擔心，但能維持正常生活"), (4, "能冷靜接受波動")]),
    ("be_choice_3", "朋友獲利很多時，你最可能怎麼做？", [(1, "借款或全部投入追高"), (2, "提高投入，追隨熱門標的"), (3, "先研究與評估，維持分散"), (4, "遵守原有投入與再平衡計畫")]),
]
FINANCIAL_FIELDS = [
    ("ca_1", "每月實領收入", "含穩定退休金等收入。"),
    ("ca_2", "每月必要生活支出", "不含下方另填的每月債務還款，避免重複計算。"),
    ("ca_3", "獨立緊急預備金", "存款等可立即動用資金；不含本次投入、ETF 持倉和近期支出準備金。"),
    ("ca_4", "本次新增現金", "已經可動用的一次性資金，不是每月定期投入金額；不得來自借款。"),
    ("ca_5", "一年內預計大額支出", "買房、學費、醫療等；排除已列入每月支出的部分。"),
    ("ca_6", "每月債務還款", "本金與利息合計。"),
    ("ca_7", "總負債餘額", "房貸、信貸、卡債等合計。"),
    ("ca_8", "已另外保留的大額支出準備金", "只用於上述一年內大額支出；不得與預備金或新增現金重複。"),
]


class QuestionnaireError(ValueError):
    pass


def number_from_form(form, name, *, optional=False):
    raw = form.get(name, "").strip()
    if optional and not raw:
        return 0.0
    try:
        value = float(raw)
    except ValueError as exc:
        raise QuestionnaireError("請完整填寫金額，且金額必須是數字。") from exc
    if not isfinite(value) or not 0 <= value <= 1_000_000_000_000:
        raise QuestionnaireError("金額必須是 0 到 1 兆之間的有限數字。")
    return value


def evaluate_questionnaire(form):
    answers = {}
    for field, _, choices in QUESTIONS:
        try:
            value = int(form.get(field, ""))
        except ValueError as exc:
            raise QuestionnaireError("請完成所有風險與行為評估選項。") from exc
        if value not in {choice[0] for choice in choices}:
            raise QuestionnaireError("風險或行為選項不正確。")
        answers[field] = value
    money = {field: number_from_form(form, field) for field, _, _ in FINANCIAL_FIELDS}
    if form.get("high_interest_debt") not in ("yes", "no"):
        raise QuestionnaireError("請回答是否有高利負債。")
    remarks = form.get("remarks", "").strip()
    if len(remarks) > 1000:
        raise QuestionnaireError("補充說明最多 1000 字。")
    behavior_details = []
    for i, label in enumerate(["市場下跌時的反應", "面對波動的感受", "面對他人高報酬的選擇"], 1):
        text = form.get(f"be_{i}", "").strip()
        if len(text) > 1000:
            raise QuestionnaireError("每段行為說明最多 1000 字。")
        choices = next(q[2] for q in QUESTIONS if q[0] == f"be_choice_{i}")
        chosen = dict(choices)[answers[f"be_choice_{i}"]]
        behavior_details.append({"label": label, "explanation": chosen, "answer": text,
                                 "balanced_matches": [], "impulsive_matches": []})
    income, expenses, emergency, investment, future, payment, debt, reserved = [money[f"ca_{i}"] for i in range(1, 9)]
    need = expenses + payment
    surplus = income - need
    emergency_months = emergency / need if need > 0 else 0.0
    emergency_target = 6 if answers["tr_2"] <= 2 else 3
    emergency_gap = max(need * emergency_target - emergency, 0)
    future_gap = max(future - reserved, 0)
    surplus_rate = surplus / income if income else 0
    payment_rate = payment / income if income else (1 if payment else 0)
    debt_ratio = debt / (income * 12) if income else (100 if debt else 0)
    cashflow_score = 100 if surplus_rate >= 0.3 else 75 if surplus_rate >= 0.15 else 50 if surplus_rate > 0 else 0
    reserve_score = 100 if emergency_months >= 6 else 70 if emergency_months >= 3 else 30 if emergency_months >= 1 else 0
    debt_score = 100 if payment_rate <= 0.2 and debt_ratio <= 0.5 else 70 if payment_rate <= 0.35 and debt_ratio <= 1 else 40 if payment_rate <= 0.5 else 0
    capacity = min(cashflow_score, reserve_score, debt_score)
    traditional = round(sum(min(max(answers[f"tr_{i}"], 1), 4) - 1 for i in range(1, 6)) / 15 * 100)
    behavior = round(sum(answers[f"be_choice_{i}"] - 1 for i in range(1, 4)) / 9 * 100)
    weakest_behavior_score = min(answers[f"be_choice_{i}"] - 1 for i in (1,2,3)) / 3 * 100
    tolerance = round(min(traditional, behavior, weakest_behavior_score))
    score = min(capacity, tolerance)
    profile = "conservative" if score < 40 else "moderate" if score < 70 else "aggressive"
    blockers = []
    if answers["tr_1"] == 5:
        blockers.append("未滿 18 歲，請由法定代理人與合格專業人員評估")
    if answers["tr_3"] == 1:
        blockers.append("資金一年內需要使用")
    if answers["tr_4"] == 1 or answers["tr_5"] == 1:
        blockers.append("需要本金保值或無法承受本金損失")
    if need <= 0:
        blockers.append("必要支出為零，無法確認預備金是否足夠")
    if surplus <= 0:
        blockers.append("每月收支沒有正結餘，先確認生活資金來源")
    if emergency_gap > 0:
        blockers.append(f"緊急預備金不足 {emergency_target} 個月，尚差約 {emergency_gap:,.0f} 元")
    if future_gap > 0:
        blockers.append(f"一年內大額支出尚未另行準備足額資金，尚差約 {future_gap:,.0f} 元")
    if form["high_interest_debt"] == "yes":
        blockers.append("有年利率 8% 以上負債，先評估還款")
    warnings = []
    if payment_rate > 0.35:
        warnings.append("每月債務還款超過收入 35%")
    if debt_ratio > 1:
        warnings.append("總負債超過年收入，需另外評估資產與還款能力")
    if investment > max(surplus, 0) * 12:
        warnings.append("新增現金超過一年結餘，請確認來自既有可投資儲蓄，沒有重複計入預備金")
    if capacity < 40:
        warnings.append("財務承受能力分數低，建議先補強現金流與負債條件")
        profile = "conservative"
    limited = answers["tr_3"] == 2 or answers["tr_4"] == 2 or answers["tr_5"] == 2
    if limited or payment_rate > 0.35 or debt_ratio > 1:
        profile = "conservative"
    if (answers["tr_3"] == 3 or answers["tr_5"] == 3) and profile == "aggressive":
        profile = "moderate"
    policy = personalized_policy(answers, traditional, behavior, surplus_rate,
                                emergency_months, payment_rate, debt_ratio, profile)
    return {
        "score": score, "profile": profile, "investment_amount": investment,
        "allocation_blockers": blockers, "financial_warnings": warnings,
        "monthly_surplus": surplus, "monthly_need": need, "emergency_months": emergency_months,
        "emergency_gap": emergency_gap, "emergency_target": emergency_target, "future_gap": future_gap,
        "capacity_score": capacity, "tolerance_score": tolerance,
        "dimensions": [traditional, behavior, capacity], "remarks": remarks,
        "policy": policy, "answers": answers, "money": money, "behavior_details": behavior_details,
        "type_reason": "採風險意願與財務承受能力中較低者，再依投資期限、可接受損失與負債限制調整。",
        "dimension_details": [
            {"label": "風險偏好", "score": traditional, "explanation": "五題每題 0–3 分，加總除以 15，再乘 100。年齡不單獨決定類型。"},
            {"label": "行為反應", "score": behavior, "explanation": "三題每題 0–3 分，加總除以 9，再乘 100。文字補充不影響分數。"},
            {"label": "財務承受能力", "score": capacity, "explanation": "採現金流、預備金及負債三項分數的最低值。分數是規則評估，未經心理或投資適合度量表驗證。"},
        ],
    }


def personalized_policy(answers, traditional, behavior, surplus_rate, emergency_months,
                        payment_rate, debt_ratio, profile):
    """Continuous suitability parameters, with no dependence on random text matching."""
    def clip(value):
        return min(1.0, max(0.0, value))
    horizon = {1: 0.0, 2: 0.25, 3: 0.60, 4: 1.0}[answers["tr_3"]]
    loss = {1: 0.0, 2: 0.25, 3: 0.60, 4: 1.0}[answers["tr_5"]]
    goal = {1: 0.0, 2: 0.35, 3: 0.80, 4: 1.0}[answers["tr_4"]]
    weakest_behavior = min((answers[f"be_choice_{i}"] - 1) / 3 for i in (1,2,3))
    willingness = min(traditional / 100, behavior / 100, weakest_behavior, horizon, loss, goal)
    components = {
        "cashflow": clip(surplus_rate / 0.35),
        "emergency": clip(emergency_months / 9.0),
        "payments": clip(1.0 - payment_rate / 0.60),
        "debt": clip(1.0 / (1.0 + debt_ratio / 0.80)),
    }
    capacity = min(components.values())
    class_limit = {"conservative": 0.35, "moderate": 0.65, "aggressive": 1.0}[profile]
    personal = min(willingness, capacity, class_limit)
    return {"name": {"conservative": "保守型", "moderate": "穩健型", "aggressive": "成長型"}[profile],
            "personal_score": float(personal), "willingness": float(willingness),
            "capacity": float(capacity), "components": components,
            "cash": float(0.65 - 0.60 * personal),
            "equity_cap": float(0.20 + 0.60 * personal),
            "aversion": float(22.0 - 19.0 * personal),
            "volatility_target": float(0.035 + 0.13 * personal)}

"""Personalized recommendations with conditional, reproducible follow-up answers."""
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

FOLLOW_UPS = [
    {"field": "fu_short", "section": "traditional", "title": "追問：近期用錢時，這筆資金的使用日期能延後嗎？",
     "choices": [("fixed", "不能延後，必須準時使用"), ("flexible", "部分可以延後，但仍要留足近期資金")]},
    {"field": "fu_loss", "section": "traditional", "title": "追問：如果投入 10 萬元暫時剩下 9 萬元，你能如何安排？",
     "choices": [("protect", "會影響必要用途，這筆錢應優先保留本金"), ("limited", "不影響生活，但只能接受小幅波動"), ("accept", "已有生活資金，可以按長期計畫持有")]},
    {"field": "fu_behavior", "section": "behavior", "title": "追問：什麼安排能幫你避免在波動時衝動操作？",
     "choices": [("cautious", "先了解風險，只使用能承受損失的資金"), ("small", "只用小額分批投入，降低情緒影響"), ("plan", "訂好投入與檢視計畫，避免頻繁交易")]},
    {"field": "fu_support", "section": "financial", "title": "追問：目前月結餘不足，接下來的生活費主要如何支應？",
     "choices": [("savings", "使用現有儲蓄，先準備生活資金"), ("support", "有穩定退休金或家人支援，會重新核對收入"), ("uncertain", "尚未確定，先保留可動用資金")]},
    {"field": "fu_reserve", "section": "financial", "title": "追問：預備金還未達目標，你希望如何補足？",
     "choices": [("now", "先用本次資金補足，餘額再做配置"), ("gradual", "逐月補足，本次先保留不足額，避免投入後無法動用")]},
    {"field": "fu_debt", "section": "financial", "title": "追問：高利負債提前還款是否有費用或限制？",
     "choices": [("free", "沒有，優先預留還款金額"), ("penalty", "有費用，先查合約再決定"), ("unknown", "還不清楚，先向金融機構確認")]},
]


def follow_up_conditions(answers, money, high_interest_debt):
    need = money["ca_2"] + money["ca_6"]
    target = 6 if answers["tr_2"] <= 2 else 3
    return {
        "fu_short": answers["tr_3"] <= 2,
        "fu_loss": answers["tr_4"] == 1 or answers["tr_5"] <= 2 or (answers["tr_4"] >= 3 and answers["tr_5"] <= 2),
        "fu_behavior": min(answers[f"be_choice_{i}"] for i in (1, 2, 3)) <= 2,
        "fu_support": money["ca_1"] <= need,
        "fu_reserve": need > 0 and money["ca_3"] < need * target,
        "fu_debt": high_interest_debt == "yes",
    }


class QuestionnaireError(ValueError):
    pass


def input_checks(answers, money, high_debt):
    return {
        "confirm_funds": money["ca_4"] > 0 and (money["ca_3"] > 0 or money["ca_8"] > 0),
        "confirm_debt": money["ca_7"] == 0 and (money["ca_6"] > 0 or high_debt == "yes"),
        "confirm_income": money["ca_1"] == 0 and answers["tr_2"] >= 3,
    }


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


def evaluate_questionnaire(form, *, funding_amount=None):
    answers = {}
    for field, _, choices in QUESTIONS:
        try:
            value = int(form.get(field, ""))
        except ValueError as exc:
            raise QuestionnaireError("請完成所有風險與行為評估選項。") from exc
        if value not in {choice[0] for choice in choices}:
            raise QuestionnaireError("風險或行為選項不正確。")
        answers[field] = value
    money = {field: number_from_form(form, field) for field, _, _ in FINANCIAL_FIELDS if field != "ca_8"}
    money["ca_8"] = number_from_form(form, "ca_8") if money["ca_5"] > 0 else 0.0
    if form.get("high_interest_debt") not in ("yes", "no"):
        raise QuestionnaireError("請回答是否有高利負債。")
    checks = input_checks(answers, money, form["high_interest_debt"])
    confirmations = {}
    labels = {
        "confirm_funds": "請確認新增資金與預備金、支出準備金沒有重複計算；若有重複請先修正金額。",
        "confirm_debt": "你填了還款或高利負債，但總負債為 0。請補上餘額，或確認餘額尚不清楚。",
        "confirm_income": "你選擇收入穩定，但月收入為 0。請修正收入，或確認目前沒有可計入的收入。",
    }
    for field, active in checks.items():
        value = form.get(field, "").strip() if active else ""
        expected = "separate" if field == "confirm_funds" else "unknown" if field == "confirm_debt" else "zero"
        if active and value != expected:
            raise QuestionnaireError(labels[field])
        confirmations[field] = value
    conditions = follow_up_conditions(answers, money, form["high_interest_debt"])
    follow_ups = {}
    follow_up_details = []
    for question in FOLLOW_UPS:
        field = question["field"]
        raw = form.get(field, "").strip() if conditions[field] else ""
        if raw and raw not in dict(question["choices"]):
            raise QuestionnaireError("追問選項不正確，請重新選擇。")
        follow_ups[field] = raw
        if conditions[field]:
            follow_up_details.append({
                "question": question["title"],
                "answer": dict(question["choices"]).get(raw, "未填寫，採較保守的資金安排"),
            })
    debt_amount = number_from_form(form, "fu_debt_amount", optional=True) if conditions["fu_debt"] else 0.0
    if debt_amount > money["ca_7"]:
        raise QuestionnaireError("高利負債餘額不能大於總負債餘額。")
    if conditions["fu_debt"] and debt_amount <= 0:
        debt_amount = money["ca_7"]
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
        behavior_details.append({
            "label": label, "explanation": chosen, "answer": text,
            "balanced_matches": [], "impulsive_matches": [],
        })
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

    cashflow_score = 100 if surplus_rate >= 0.25 else 75 if surplus_rate >= 0.10 else 55 if surplus_rate > 0 else 20
    reserve_score = 100 if emergency_months >= 6 else 75 if emergency_months >= 3 else 50 if emergency_months >= 1 else 20
    debt_score = 100 if payment_rate <= 0.25 and debt_ratio <= 0.6 else 75 if payment_rate <= 0.40 and debt_ratio <= 1.2 else 45 if payment_rate <= 0.6 else 15
    capacity = round(0.4 * cashflow_score + 0.35 * reserve_score + 0.25 * debt_score)

    traditional = round(sum(min(max(answers[f"tr_{i}"], 1), 4) - 1 for i in range(1, 6)) / 15 * 100)
    behavior = round(sum(answers[f"be_choice_{i}"] - 1 for i in range(1, 4)) / 9 * 100)
    weakest_behavior_score = min(answers[f"be_choice_{i}"] - 1 for i in (1, 2, 3)) / 3 * 100
    tolerance = round(0.6 * min(traditional, behavior) + 0.4 * max(traditional, behavior, weakest_behavior_score))

    score = round(0.55 * tolerance + 0.45 * capacity)
    if answers["tr_4"] == 1 or answers["tr_5"] == 1:
        score = min(score, 35)
    profile = "conservative" if score < 42 else "moderate" if score < 70 else "aggressive"

    concerns = []
    if answers["tr_1"] == 5:
        concerns.append("未滿 18 歲：本次依資金用途、財務條件與風險承受度提供 ETF 配置參考；實際開戶與投資請由法定代理人協助，依金融機構規定辦理")
    if answers["tr_3"] == 1:
        concerns.append("資金一年內需要使用；全 ETF 配置可能在用錢時虧損，不能保證按期取回本金")
    if answers["tr_4"] == 1 or answers["tr_5"] == 1:
        concerns.append("需要本金保值或無法承受本金損失，但八檔 ETF 都可能虧損；配置僅供了解，不代表符合保本需求")
    if need <= 0:
        concerns.append("必要支出為零，需先核對是否漏填；仍提供 ETF 比例，勿把低支出當成高承受能力")
    if surplus <= 0:
        concerns.append("每月收支沒有正結餘，優先保留生活資金並確認收入來源")
    if emergency_gap > 0:
        concerns.append(f"緊急預備金不足 {emergency_target} 個月，尚差約 {emergency_gap:,.0f} 元；先從本次資金保留")
    if future_gap > 0:
        concerns.append(f"一年內大額支出尚差約 {future_gap:,.0f} 元；先保留這部分資金")
    if form["high_interest_debt"] == "yes":
        concerns.append("有年利率 8% 以上負債，預留還款資金，確認提前還款費用後再執行")

    warnings = []
    if payment_rate > 0.35:
        warnings.append("每月債務還款超過收入 35%")
    if debt_ratio > 1:
        warnings.append("總負債超過年收入，需另外評估資產與還款能力")
    if investment > max(surplus, 0) * 12:
        warnings.append("新增現金超過一年結餘，請確認來自既有可投資儲蓄，沒有重複計入預備金")
    if capacity < 35 and surplus <= 0:
        warnings.append("財務承受能力分數低且無正結餘，建議先補強現金流與負債條件")
        profile = "conservative"
    if payment_rate > 0.50 or debt_ratio > 2.0:
        profile = "conservative"
    if answers["tr_3"] == 1 and profile == "aggressive":
        profile = "moderate"

    policy = personalized_policy(answers, traditional, behavior, surplus_rate,

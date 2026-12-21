"""Shared, validated model settings. All monetary inputs are in TWD."""
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ROBO_DATA_DIR", str(BASE_DIR / "data")))
PRICE_FILE = DATA_DIR / "prices.csv"
TRADING_DAYS = 252
LOOKBACK = 252
MIN_PRICE_ROWS = LOOKBACK + 1
MAX_DATA_AGE_DAYS = 7
TAIPEI = timezone(timedelta(hours=8))

ASSETS = {
    "0050.TW": {"name":"元大台灣50", "group":"equity", "market":"taiwan", "style":"台灣大型股"},
    "0056.TW": {"name":"元大高股息", "group":"equity", "market":"taiwan", "style":"台灣高股息"},
    "00662.TW": {"name":"富邦NASDAQ", "group":"equity", "market":"us", "style":"美國科技成長"},
    "00878.TW": {"name":"國泰永續高股息", "group":"equity", "market":"taiwan", "style":"台灣高股息"},
    "00646.TW": {"name":"元大S&P500", "group":"equity", "market":"us", "style":"美國大型股"},
    "00697B.TWO": {"name":"元大美債7-10年", "group":"bond", "market":"us", "style":"美國中天期公債"},
    "00679B.TWO": {"name":"元大美債20年", "group":"bond", "market":"us", "style":"美國長天期公債"},
    "00635U.TW": {"name":"元大S&P黃金期貨", "group":"gold", "market":"gold", "style":"黃金期貨"},
}
TICKERS = list(ASSETS)
EQUITY_INDICES = [i for i,t in enumerate(TICKERS) if ASSETS[t]["group"]=="equity"]
BOND_INDICES = [i for i,t in enumerate(TICKERS) if ASSETS[t]["group"]=="bond"]
GOLD_INDICES = [i for i,t in enumerate(TICKERS) if ASSETS[t]["group"]=="gold"]
TAIWAN_INDICES = [i for i in EQUITY_INDICES if ASSETS[TICKERS[i]]["market"]=="taiwan"]
US_EQUITY_INDICES = [i for i in EQUITY_INDICES if ASSETS[TICKERS[i]]["market"]=="us"]
N_ASSETS = len(TICKERS)
CAP_OPTIONS = (0.30, 0.40, 0.50)
PROFILES = {
    "conservative": {"name": "保守型 ETF", "personal_score": 0.0, "equity_cap": .20, "aversion": 22., "volatility_target": .035},
    "moderate": {"name": "穩健型 ETF", "personal_score": .5, "equity_cap": .50, "aversion": 12.5, "volatility_target": .10},
    "aggressive": {"name": "成長型 ETF", "personal_score": 1., "equity_cap": .80, "aversion": 3., "volatility_target": .165},
}


def today_taipei():
    return datetime.now(TAIPEI).date()


MODEL_CONFIG = {
    "risk_free_rate": 0.015, "market_risk_aversion": 2.5,
    "covariance_shrinkage": 0.35, "tau": 0.05,
    "commission_rate": 0.001425, "slippage_rate": 0.0005,
    "sell_tax_rate": 0.001, "minimum_commission": 20.0, "views": [],
    "max_trade_cost_ratio": 0.01, "mean_shrinkage": 0.85,
    "recent_covariance_weight": 0.25, "diversification_penalty": 0.04,
    "turnover_penalty": 0.0025, "taiwan_equity_cap": 0.45,
    "us_equity_cap": 0.50, "gold_cap": 0.20,
    "simulation_paths": 10000, "simulation_seed": 42, "simulation_block_days": 21,
}
MODEL_VERSION = "eight-etf-6.0"


def load_config():
    """Edit model assumptions here; code hash records any change."""
    import copy
    return copy.deepcopy(MODEL_CONFIG)


"""One validation path for downloaded and on-disk adjusted closing prices."""
import hashlib
import io
from dataclasses import dataclass

import numpy as np
import pandas as pd



class DataUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class Snapshot:
    prices: pd.DataFrame
    returns: pd.DataFrame
    version: str
    as_of: str
    execution_prices: dict | None = None


def validate_prices(prices, *, today=None, require_fresh=True):
    today = today or today_taipei()
    if not isinstance(prices, pd.DataFrame) or prices.empty:
        raise DataUnavailable("行情來源沒有回傳資料")
    quote_columns = {"Close_" + ticker for ticker in TICKERS}
    if (not set(TICKERS).issubset(prices.columns) or set(prices.columns) - set(TICKERS) - quote_columns
            or prices.columns.has_duplicates):
        raise DataUnavailable("行情必須完整包含設定的八檔 ETF")
    quotes = prices.filter(items=["Close_" + ticker for ticker in TICKERS]).copy()
    if not quotes.empty:
        if set(quotes.columns) != quote_columns:
            raise DataUnavailable("收盤參考價格必須包含完整八檔 ETF")
        try:
            values = quotes.apply(pd.to_numeric, errors="raise").to_numpy(dtype=float)
        except (ValueError, TypeError) as exc:
            raise DataUnavailable("收盤參考價格格式不正確") from exc
        if not np.isfinite(values).all() or (values <= 0).any():
            raise DataUnavailable("收盤參考價格必須大於零且沒有缺值")
    prices = prices.reindex(columns=TICKERS).copy()
    try:
        index = pd.DatetimeIndex(pd.to_datetime(prices.index, format="ISO8601", errors="raise"))
        if index.tz is not None:
            index = index.tz_localize(None)
        if index.isna().any() or (index != index.normalize()).any() or index.has_duplicates:
            raise ValueError("invalid date")
        prices.index = index
        prices = prices.apply(pd.to_numeric, errors="raise").sort_index()
    except (ValueError, TypeError) as exc:
        raise DataUnavailable("行情日期或價格格式不正確") from exc
    if not np.isfinite(prices.to_numpy(dtype=float)).all() or (prices <= 0).any().any():
        raise DataUnavailable("行情價格必須是有限且大於零的數字，不可有缺值")
    if len(prices) < MIN_PRICE_ROWS:
        raise DataUnavailable(f"行情不足 {MIN_PRICE_ROWS} 筆共同交易日")
    if (prices.index.day_of_week >= 5).any():
        raise DataUnavailable("行情包含週末日期，請確認來源")
    age = (today - prices.index[-1].date()).days
    if age < 0:
        raise DataUnavailable("行情日期晚於台北今日日期")
    if require_fresh and age > MAX_DATA_AGE_DAYS:
        raise DataUnavailable(f"行情截至 {prices.index[-1]:%Y-%m-%d}，已超過 {MAX_DATA_AGE_DAYS} 個日曆天；暫停配置，請管理者更新資料")
    # Reject long gaps instead of silently treating multi-week returns as one day.
    if prices.index.to_series().diff().dt.days.dropna().max() > 20:
        raise DataUnavailable("共同行情中斷超過 20 天，請確認是否有資產下載失敗")
    returns = prices.pct_change(fill_method=None).iloc[1:]
    if not np.isfinite(returns.to_numpy()).all():
        raise DataUnavailable("報酬率包含無效數值")
    if (returns.abs() > 0.50).any().any():
        raise DataUnavailable("單日漲跌超過 50%，請先確認拆分、配息與資料品質")
    if not quotes.empty:
        quotes.index = pd.DatetimeIndex(pd.to_datetime(quotes.index)).tz_localize(None).normalize()
        latest = quotes.loc[prices.index[-1]]
        prices.attrs["execution_prices"] = {t: float(latest["Close_" + t]) for t in TICKERS}
        prices.attrs["execution_frame"] = quotes.reindex(prices.index)
    return prices


def load_snapshot(*, require_fresh=True, today=None):
    try:
        payload = PRICE_FILE.read_bytes()
        prices = pd.read_csv(io.BytesIO(payload), index_col=0, converters={t: float for t in TICKERS})
    except (OSError, ValueError, pd.errors.ParserError) as exc:
        raise DataUnavailable("無法讀取行情，請管理者執行 update_data.py") from exc
    prices = validate_prices(prices, today=today, require_fresh=require_fresh)
    return Snapshot(prices, prices.pct_change(fill_method=None).iloc[1:],
                    hashlib.sha256(payload).hexdigest(), prices.index[-1].strftime("%Y-%m-%d"),
                    prices.attrs.get("execution_prices"))
"""Constrained allocation and walk-forward simulation, using simple returns."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize, linprog

# Compatibility with the original import name.
tickets = TICKERS


def regularize_covariance(covariance, shrinkage):
    covariance = np.asarray(covariance, dtype=float)
    covariance = (covariance + covariance.T) / 2
    covariance = (1-shrinkage)*covariance + shrinkage*np.diag(np.diag(covariance))
    covariance += np.eye(len(covariance))*max(1e-10-float(np.linalg.eigvalsh(covariance).min()), 0)
    return covariance


def black_litterman(prior, covariance, config):
    # Optional explicit market views; questionnaire answers never create forecasts.
    if not config["views"]:
        return prior.copy()
    p = np.array([[v["weights"].get(t, 0.) for t in TICKERS] for v in config["views"]])
    q = np.array([v["return"] for v in config["views"]])
    c = np.array([v["confidence"] for v in config["views"]])
    if not np.all((c > 0) & (c < 1)):
        raise ValueError("市場觀點信心需介於 0 與 1")
    tc = config["tau"]*covariance
    omega = np.diag(np.maximum(np.diag(p@tc@p.T)*(1-c)/c, 1e-12))
    return prior + tc@p.T@np.linalg.solve(p@tc@p.T+omega, q-p@prior)


def estimates(returns, config):
    if len(returns) < LOOKBACK:
        raise ValueError("至少需要 252 筆日報酬")
    window = returns.reindex(columns=TICKERS).iloc[-LOOKBACK:]
    if not np.isfinite(window.to_numpy()).all():
        raise ValueError("報酬率必須完整且有限")
    mix = config["recent_covariance_weight"]
    raw = ((1-mix)*window.cov() + mix*window.iloc[-63:].cov()).to_numpy()*TRADING_DAYS
    covariance = regularize_covariance(raw, config["covariance_shrinkage"])
    historical = window.mean().to_numpy()*TRADING_DAYS
    # Winsorization only affects expected-return estimates, never realized backtest returns.
    bounded = window.clip(lower=window.quantile(.025), upper=window.quantile(.975), axis=1)
    signal = np.clip(bounded.mean().to_numpy()*TRADING_DAYS, -.10, .25)
    prior = config["risk_free_rate"] + config["market_risk_aversion"]*covariance@np.full(N_ASSETS, 1/N_ASSETS)
    blend = config["mean_shrinkage"]*prior + (1-config["mean_shrinkage"])*signal
    return historical, covariance, prior, black_litterman(blend, covariance, config)


def allocation_constraints(profile, cap, config):
    policy = profile if isinstance(profile,dict) else PROFILES[profile]
    if cap not in CAP_OPTIONS:
        raise ValueError("單檔上限不正確")
    equity_cap = float(policy["equity_cap"])
    groups = [(EQUITY_INDICES,equity_cap), (TAIWAN_INDICES,config["taiwan_equity_cap"]),
              (US_EQUITY_INDICES,config["us_equity_cap"]), (GOLD_INDICES,config["gold_cap"])]
    matrix = np.zeros((len(groups),N_ASSETS))
    for row,(indices,limit) in enumerate(groups):
        matrix[row,indices]=1.
    upper = np.array([limit for _,limit in groups])
    feasible = linprog(np.zeros(N_ASSETS), A_ub=matrix,b_ub=upper,
                       A_eq=np.ones((1,N_ASSETS)),b_eq=[1.],bounds=[(0.,cap)]*N_ASSETS,method="highs")
    if not feasible.success:
        raise ValueError("股票、市場與單檔限制無法同時成立；請管理者檢查設定，不自動放寬使用者限制")
    constraints = [{"type":"eq","fun":lambda w:w.sum()-1.,"jac":lambda w:np.ones(N_ASSETS)},
                   {"type":"ineq","fun":lambda w:upper-matrix@w,"jac":lambda w:-matrix}]
    return policy,matrix,upper,feasible.x,constraints


def solve_allocation(expected, covariance, profile, cap, config, previous=None):
    policy,matrix,upper,start,constraints=allocation_constraints(profile,cap,config)
    bounds=[(0.,cap)]*N_ASSETS
    def valid(result):
        w=result.x
        return (result.success and np.isfinite(w).all() and abs(w.sum()-1.)<1e-7
                and w.min()>=-1e-8 and w.max()<=cap+1e-7 and np.all(matrix@w<=upper+1e-7))
    minimum=minimize(lambda w:w@covariance@w,start,jac=lambda w:2*covariance@w,
                     method="SLSQP",bounds=bounds,constraints=constraints,options={"maxiter":500,"ftol":1e-12})
    if not valid(minimum):
        raise RuntimeError("無法求得符合個人與市場限制的最低風險配置")
    min_vol=float(np.sqrt(max(minimum.fun,0)))
    requested=float(policy["volatility_target"])
    target=max(requested,min_vol+1e-7)
    score=float(policy["personal_score"])
    equity=.20+.60*score
    reference=np.zeros(N_ASSETS)
    reference[TAIWAN_INDICES]=equity*.45/len(TAIWAN_INDICES)
    reference[US_EQUITY_INDICES]=equity*.55/len(US_EQUITY_INDICES)
    reference[GOLD_INDICES]=min(.20,(1-equity)*.25)/len(GOLD_INDICES)
    reference[BOND_INDICES]=(1-reference.sum())/len(BOND_INDICES)
    def objective(w):
        penalty=config["diversification_penalty"]*float((w-reference)@(w-reference))
        if previous is not None:
            penalty+=config["turnover_penalty"]*float(np.sqrt((w-previous)**2+1e-12).sum())
        return policy["aversion"]*float(w@covariance@w)/2-(.15+.85*score)*float(w@expected)+penalty
    if requested < min_vol+1e-7:
        w=minimum.x
    else:
        limited=constraints+[{"type":"ineq","fun":lambda w:target**2-w@covariance@w,
                              "jac":lambda w:-2*covariance@w}]
        optimum=minimize(objective,minimum.x,method="SLSQP",bounds=bounds,constraints=limited,
                         options={"maxiter":500,"ftol":1e-11})
        if not valid(optimum) or optimum.x@covariance@optimum.x>target**2+1e-8:
            raise RuntimeError("最佳化未符合個人、市場或波動限制")
        w=optimum.x
    w=np.maximum(w,0.);w/=w.sum()
    # A comparison may relax the personal STOCK preference, but never changes the recommendation.
    alternative=None
    if requested < min_vol-1e-7:
        unrestricted=upper.copy();unrestricted[0]=1.
        comparison_constraints=[constraints[0],{"type":"ineq","fun":lambda w:unrestricted-matrix@w}]
        comparison=minimize(lambda w:w@covariance@w,np.full(N_ASSETS,1/N_ASSETS),
                            jac=lambda w:2*covariance@w,method="SLSQP",bounds=bounds,
                            constraints=comparison_constraints,options={"maxiter":500,"ftol":1e-12})
        if (comparison.success and np.isfinite(comparison.x).all() and abs(comparison.x.sum()-1)<1e-7
                and comparison.x.min()>=-1e-8 and comparison.x.max()<=cap+1e-7
                and np.all(matrix@comparison.x<=unrestricted+1e-7) and comparison.fun<minimum.fun-1e-10):
            alternative={"weights":dict(zip(TICKERS,map(float,comparison.x))),
                         "vol":float(np.sqrt(max(comparison.fun,0))),
                         "equity":float(comparison.x[EQUITY_INDICES].sum()),
                         "exceeds_personal_stock_limit":bool(float(comparison.x[EQUITY_INDICES].sum())>upper[0]+1e-7)}
    limits={"minimum_vol":min_vol,"requested_vol":requested,"effective_vol_limit":target,
            "risk_target_unreachable":requested<min_vol-1e-7,"requested_equity_cap":float(upper[0]),
            "effective_equity_cap":float(upper[0]),"equity_cap_relaxed":False,
            "taiwan_equity_cap":config["taiwan_equity_cap"],"us_equity_cap":config["us_equity_cap"],
            "gold_cap":config["gold_cap"],"alternative":alternative}
    return w,limits


def allocate(expected, covariance, profile, cap, config, previous=None):
    return solve_allocation(expected, covariance, profile, cap, config, previous)[0]


def metrics(weights, expected, covariance, config):
    annual = float(weights@expected)
    vol = float(np.sqrt(max(weights@covariance@weights, 0)))
    return {"return": annual, "vol": vol,
            "sharpe": (annual-config["risk_free_rate"])/vol if vol>1e-12 else None}


def portfolio_for_window(returns, profile, cap, config):
    historical, covariance, prior, posterior = estimates(returns, config)
    weights, limits = solve_allocation(posterior, covariance, profile, cap, config)
    variance = float(weights@covariance@weights)
    risk = weights*(covariance@weights)/max(variance, 1e-12)
    return {"name": (profile if isinstance(profile, dict) else PROFILES[profile])["name"],
            "weights": dict(zip(TICKERS, map(float, weights))), **metrics(weights, posterior, covariance, config),
            "equity_weight": float(weights[EQUITY_INDICES].sum()), "bond_weight": float(weights[BOND_INDICES].sum()), "gold_weight": float(weights[GOLD_INDICES].sum()),
            "taiwan_equity_weight":float(weights[TAIWAN_INDICES].sum()),
            "us_equity_weight":float(weights[US_EQUITY_INDICES].sum()),
            "risk_contributions": dict(zip(TICKERS, map(float, risk))),
            "effective_assets": float(1/(weights@weights)), "limits": limits,
            "prior_returns": dict(zip(TICKERS, map(float, prior))),
            "posterior_returns": dict(zip(TICKERS, map(float, posterior))),
            "historical_returns": dict(zip(TICKERS, map(float, historical))),
            "estimation_start": returns.iloc[-LOOKBACK:].index[0].strftime("%Y-%m-%d")}


def trade_cost(current, target, config, *, minimum=False):
    differences = np.asarray(target)-np.asarray(current)
    amounts = np.abs(differences)
    fees = amounts*config["commission_rate"]
    if minimum:
        fees = np.where(amounts>.005, np.maximum(fees, config["minimum_commission"]), 0.)
    return float(fees.sum()+amounts.sum()*config["slippage_rate"]+np.maximum(-differences, 0).sum()*config["sell_tax_rate"])


def rebalance_plan(holdings, new_funding, weights, config):
    weights = np.asarray(weights, dtype=float)
    current = np.array([holdings.get(t, 0.) for t in TICKERS])
    total = float(current.sum()+new_funding)
    if total <= 0:
        return None
    net = total
    for _ in range(100):
        updated = total-trade_cost(current, net*weights, config, minimum=True)
        if updated <= 0:
            return {"unaffordable": True}
        if abs(updated-net)<1e-6:
            net = updated
            break
        net = updated
    targets = net*weights
    cost = trade_cost(current, targets, config, minimum=True)
    if abs(targets.sum()+cost-total)>.01:
        return {"unaffordable": True}
    return {"unaffordable": False, "total": total, "net": net, "cost": cost,
            "rows": [{"ticker": t, "current": float(current[i]), "target": float(targets[i]),
                      "difference": float(targets[i]-current[i])} for i,t in enumerate(TICKERS)]}


def purchase_plan(holdings, new_funding, weights, quotes, reserved, config):
    """Buy-only illustration. Reserved purposes are outside the ETF sleeve."""
    import math
    from decimal import Decimal, ROUND_CEILING
    def cents(value):
        return float(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_CEILING))
    if not quotes or set(quotes)!=set(TICKERS) or any(not math.isfinite(v) or v<=0 for v in quotes.values()):
        return {"ready": False, "reason": "缺少八檔未調整收盤參考價，請在下方填寫；調整後行情只用於計算報酬，不能拿來估算股數。"}
    budget = max(0., new_funding-reserved)
    total = float(sum(holdings.values())+budget)
    initial = budget
    rows, skipped, warnings = [], [], []
    spent_total = cost_total = 0.
    for ticker in sorted(TICKERS, key=lambda t: (-max(total*weights[t]-holdings.get(t,0),0),t)):
        price = float(quotes[ticker])
        target = max(total*weights[ticker]-holdings.get(ticker,0),0)
        effective = price*(1+config["slippage_rate"])
        ceiling = min(target, max(total*.4-holdings.get(ticker,0),0))
        shares = math.floor(min(ceiling,max(budget-config["minimum_commission"],0))/effective)
        def amounts(q):
            trade = cents(q*price)
            fee = cents(max(trade*config["commission_rate"],config["minimum_commission"])) if q else 0.
            slip = cents(trade*config["slippage_rate"]) if q else 0.
            return trade,fee,slip
        trade,fee,slip = amounts(shares)
        if trade+fee+slip > budget+1e-8:
            shares = max(0,math.floor((budget-fee-.02)/effective))
            trade,fee,slip = amounts(shares)
        if shares and (fee+slip)/trade>config["max_trade_cost_ratio"]:
            skipped.append(ticker+"：費用超過交易額 1%，待累積足夠資金再投入")
            shares = 0
            trade,fee,slip = amounts(0)
        if shares:
            spent = trade+fee+slip
            if spent>budget+1e-8:
                raise RuntimeError("股數試算超過投入預算")
            budget -= spent
            spent_total += spent
            cost_total += fee+slip
            rows.append({"ticker":ticker,"price":price,"shares":shares,"lots":shares//1000,
                         "odd_shares":shares%1000,"trade":trade,"fee":fee,"slippage":slip,"total":spent})
        elif target>.01 and not any(x.startswith(ticker+"：") for x in skipped):
            skipped.append(ticker+"：可用金額不足一股與費用，列入未投入餘額")
    if any(holdings.get(t,0)>total*.4+.01 for t in TICKERS):
        warnings.append("既有單檔持倉超過 40%；本表只新增買入，需另檢視賣出調整表。")
    return {"ready":True,"rows":rows,"skipped":skipped,"warnings":warnings,"budget":initial,
            "uninvested":max(0.,initial-spent_total),"cost":cost_total,"spent":spent_total,"total":total}


def _summary(points):
    equity = np.array([p["value"] for p in points])
    elapsed = (pd.Timestamp(points[-1]["date"])-pd.Timestamp(points[0]["date"])).days
    return {"total_return":float(equity[-1]-1),"annual_return":float(equity[-1]**(365.25/elapsed)-1) if elapsed else None,
            "max_drawdown":float((equity/np.maximum.accumulate(equity)-1).min())}


def backtest_walk_forward(returns, profile, cap, frequency_months, config):
    if frequency_months not in (3,6,12):
        raise ValueError("檢視頻率不正確")
    if len(returns)<LOOKBACK+60:
        return None
    values = np.zeros(N_ASSETS)
    baseline = np.zeros(N_ASSETS)
    start = returns.index[LOOKBACK-1]
    points = [{"date":start.strftime("%Y-%m-%d"),"value":1.,"benchmark":1.}]
    next_date = start
    rebalances = 0
    cumulative_cost = 0.
    for i in range(LOOKBACK,len(returns)):
        current = returns.index[i]
        if current>=next_date:
            _,covariance,_,posterior = estimates(returns.iloc[i-LOOKBACK:i],config)
            previous = values/values.sum() if values.sum()>0 else None
            weights = allocate(posterior,covariance,profile,cap,config,previous)
            def transact(current_values,w):
                total = float(current_values.sum()) if rebalances else 1.
                net = total
                for _ in range(100):
                    updated = total-trade_cost(current_values,net*w,config)
                    if abs(updated-net)<1e-12:
                        net=updated
                        break
                    net=updated
                if net<=0:
                    raise RuntimeError("回測成本耗盡資產")
                return net*w,total-net
            values,cost = transact(values,weights)
            baseline,_ = transact(baseline,np.full(N_ASSETS,1/N_ASSETS))
            cumulative_cost += cost
            rebalances += 1
            next_date = start+pd.DateOffset(months=frequency_months*rebalances)
        daily = returns.iloc[i].reindex(TICKERS).to_numpy()
        values *= 1+daily
        baseline *= 1+daily
        points.append({"date":current.strftime("%Y-%m-%d"),"value":float(values.sum()),"benchmark":float(baseline.sum())})
    bp = [{"date":p["date"],"value":p["benchmark"]} for p in points]
    return {"start":points[0]["date"],"end":points[-1]["date"],**_summary(points),"benchmark":_summary(bp),
            "rebalances":rebalances,"cost_fraction":cumulative_cost,"frequency_months":frequency_months,"points":points}


def analyze_snapshot(snapshot, profile, cap, frequency, config):
    return {"portfolio":portfolio_for_window(snapshot.returns,profile,cap,config),
            "backtest":backtest_walk_forward(snapshot.returns,profile,cap,frequency,config),
            "data_as_of":snapshot.as_of,"data_version":snapshot.version,"market_available":True}


def unavailable_analysis(reason, snapshot=None):
    return {"portfolio":{"weights":{}},"backtest":None,"market_available":False,"reason":reason,
            "data_as_of":snapshot.as_of if snapshot else None,"data_version":snapshot.version if snapshot else None}


def run_monte_carlo(snapshot, weights, initial, monthly, years, goal, config):
    """Seeded block bootstrap of realized portfolio returns with an estimated drift.

    Keep historical tail days and within-block dependence. This is a scenario
    model, not a calibrated probability forecast. Monthly contributions are
    after the month's return, costs include proportional fees only.
    """
    if (not isinstance(years,int) or not 1<=years<=30 or not all(np.isfinite(v) and v>=0 for v in (initial,monthly,goal))):
        raise ValueError("模擬年數或金額不正確")
    w=np.array([weights[t] for t in TICKERS],dtype=float)
    if abs(w.sum()-1)>1e-7 or (w<0).any():
        raise ValueError("模擬配置不正確")
    _,cov,_,posterior=estimates(snapshot.returns,config)
    window=snapshot.returns.reindex(columns=TICKERS).iloc[-LOOKBACK:].to_numpy()@w
    centered=window-window.mean()
    drift=float(w@posterior)/TRADING_DAYS
    paths=int(config["simulation_paths"])
    block=int(config["simulation_block_days"])
    rate=config["commission_rate"]+config["slippage_rate"]
    local=np.random.default_rng(config["simulation_seed"])
    final=np.full(paths,initial/(1+rate))
    stress=final.copy();larger=final.copy()
    fan=[{"month":0,"p5":float(final[0]),"p50":float(final[0]),"p95":float(final[0])}]
    for month in range(1,years*12+1):
        indices=(local.integers(0,len(centered),size=paths)[:,None]+np.arange(block))%len(centered)
        raw=centered[indices]+drift
        gross=np.prod(1+np.clip(raw,-.95,None),axis=1)
        final=final*gross+monthly/(1+rate)
        larger=larger*gross+(monthly+1000.)/(1+rate)
        stress=stress*np.prod(1+np.clip(raw-.03/TRADING_DAYS,-.95,None),axis=1)+monthly/(1+rate)
        if month%12==0:
            q=np.percentile(final,[5,50,95])
            fan.append({"month":month,"p5":float(q[0]),"p50":float(q[1]),"p95":float(q[2])})
    contributions=initial+monthly*years*12
    percentiles=dict(zip(("5","25","50","75","95"),map(float,np.percentile(final,[5,25,50,75,95]))))
    counts,edges=np.histogram(final,bins=24)
    goal_ready=goal>0
    return {"paths":paths,"seed":config["simulation_seed"],"method":"21 日區塊重抽樣，漂移採收縮後模型估計",
            "years":years,"initial_investment":initial,"monthly_contribution":monthly,
            "goal":goal,"contributions":contributions,"median_final":float(np.median(final)),
            "mean_final":float(final.mean()),"percentiles":percentiles,"fan":fan,
            "histogram":[{"low":float(edges[i]),"high":float(edges[i+1]),"count":int(c)} for i,c in enumerate(counts)],
            "probability_below_contributions":float(np.mean(final<contributions)),
            "goal_probability":float(np.mean(final>=goal)) if goal_ready else None,
            "goal_gap_at_median":max(0.,goal-float(np.median(final))) if goal_ready else None,
            "monthly_plus_1000_probability":float(np.mean(larger>=goal)) if goal_ready else None,
            "monthly_plus_1000_median":float(np.median(larger)),
            "stress_median":float(np.median(stress)),"stress_goal_probability":float(np.mean(stress>=goal)) if goal_ready else None,
            "annual_drift":float(w@posterior),"estimated_vol":float(np.sqrt(w@cov@w)),
            "assumptions":["10,000 條路徑描述模型下情境，不代表真實世界達標機率。",
                           "以最近 252 筆資料重抽樣，保留樣本內極端日，未涵蓋未見過的危機或參數不確定性。",
                           "以每日固定權重近似（隱含無成本維持比例）、配息再投入，每月月底投入；含比例費用，未計最低費用、整數股與再平衡成本。",
                           "年數用每月 21 個交易日近似，不考慮通膨、稅制變更或未來匯率獨立路徑。",
                           "壓力情境每年漂移降低 3 個百分點，其他條件相同。"]}


def report_images(analysis, dimensions):
    """Deterministic SVG images embedded in the report; no image files needed."""
    import base64
    from html import escape
    palette = ["#6F3040","#C48678","#758B78","#8C7851","#849294","#B6A097","#A16F87","#596F88"]
    def embed(svg):
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    def start(width, height):
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#FAF8F5"/><g font-family="Microsoft JhengHei,Arial,sans-serif" fill="#3F3437">'
    images = {}
    if analysis and analysis["market_available"]:
        svg = start(760, 355)
        angle = -90.0
        for i, (ticker, weight) in enumerate(analysis["portfolio"]["weights"].items()):
            if weight > 1e-9:
                theta = np.deg2rad(angle)
                end_theta = np.deg2rad(angle + weight * 360)
                x1, y1 = 165 + 110 * np.cos(theta), 153 + 110 * np.sin(theta)
                x2, y2 = 165 + 110 * np.cos(end_theta), 153 + 110 * np.sin(end_theta)
                if weight >= 1 - 1e-9:
                    svg += f'<path d="M165,43 A110,110 0 1,1 165,263 A110,110 0 1,1 165,43 Z" fill="{palette[i]}"/>'
                else:
                    svg += f'<path d="M165,153 L{x1:.4f},{y1:.4f} A110,110 0 {int(weight > .5)},1 {x2:.4f},{y2:.4f} Z" fill="{palette[i]}"/>'
            angle += weight * 360
            label = ASSETS[ticker]["name"] if ticker in ASSETS else ticker
            svg += f'<rect x="340" y="{28+i*36}" width="12" height="12" rx="3" fill="{palette[i]}"/><text x="365" y="{40+i*36}" font-size="14">{escape(label)} · {weight*100:.2f}%</text>'
        svg += '<circle cx="165" cy="153" r="66" fill="#FAF8F5"/><text x="165" y="150" text-anchor="middle" font-size="17">個人化配置</text><text x="165" y="175" text-anchor="middle" font-size="23" fill="#6F3040">100%</text></g></svg>'
        images["allocation"] = embed(svg)
        if analysis["backtest"]:
            points = analysis["backtest"]["points"]
            values = [p[key] * 100 for p in points for key in ("value", "benchmark")]
            low, high = min(values), max(values)
            pad = max((high-low)*.08, 1)
            low -= pad
            high += pad
            x = lambda i: 65 + i / max(len(points)-1, 1) * 660
            y = lambda value: 263 - (value-low) / max(high-low, 1) * 220
            svg = start(760, 315)
            for i in range(5):
                value = low + (high-low) * i/4
                svg += f'<line x1="65" x2="725" y1="{y(value):.2f}" y2="{y(value):.2f}" stroke="#E5DDDA"/><text x="55" y="{y(value)+4:.2f}" text-anchor="end" font-size="11">{value:.0f}</text>'
            for key, color in (("value", "#6F3040"), ("benchmark", "#849294")):
                path = " ".join(f'{x(i):.3f},{y(p[key]*100):.3f}' for i,p in enumerate(points))
                svg += f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2.2"/>'
            svg += f'<text x="65" y="292" font-size="11">{points[0]["date"]}</text><text x="725" y="292" text-anchor="end" font-size="11">{points[-1]["date"]}</text><text x="65" y="22" font-size="12">資產指數 · 初始 100</text><text x="450" y="22" font-size="12">酒紅：你的配置　灰：等權基準</text></g></svg>'
            images["backtest"] = embed(svg)
    if analysis and analysis.get("simulation"):
        sim=analysis["simulation"]
        histogram=sim["histogram"]
        maximum=max([x["count"] for x in histogram]+[1])
        svg=start(760,315)
        for i,row in enumerate(histogram):
            height=row["count"]/maximum*215
            svg+=f'<rect x="{60+i*27}" y="{265-height:.2f}" width="23" height="{height:.2f}" fill="#6F3040"><title>{row["low"]:.0f}–{row["high"]:.0f} 元：{row["count"]} 條</title></rect>'
        svg+=f'<text x="60" y="28" font-size="14">期末資產情境分布 · {sim["paths"]:,} 條路徑</text><text x="60" y="292" font-size="11">{histogram[0]["low"]:,.0f} 元</text><text x="705" y="292" text-anchor="end" font-size="11">{histogram[-1]["high"]:,.0f} 元</text></g></svg>'
        images["simulation_histogram"]=embed(svg)
        fan=sim["fan"]
        ceiling=max([x["p95"] for x in fan]+[1.])
        xf=lambda i:65+i/max(len(fan)-1,1)*660
        yf=lambda value:265-value/ceiling*220
        svg=start(760,315)
        for key,color in (("p5","#849294"),("p50","#6F3040"),("p95","#C48678")):
            points=" ".join(f'{xf(i):.2f},{yf(row[key]):.2f}' for i,row in enumerate(fan))
            svg+=f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2.5"/>'
        svg+=f'<text x="65" y="23" font-size="12">情境資產路徑 · 灰：5%　酒紅：中位數　玫瑰：95%</text><text x="65" y="292" font-size="11">現在</text><text x="725" y="292" text-anchor="end" font-size="11">{sim["years"]} 年後</text><text x="55" y="50" text-anchor="end" font-size="10">{ceiling/10000:.1f}萬</text><text x="55" y="265" text-anchor="end" font-size="10">0</text></g></svg>'
        images["simulation_fan"]=embed(svg)
    svg = start(480, 315)
    center = np.array([240., 155.])
    vectors = np.array([[0,-1],[.8660254,.5],[-.8660254,.5]]) * 112
    for ratio in (.2,.4,.6,.8,1):
        vertices = " ".join(f'{p[0]:.3f},{p[1]:.3f}' for p in center+vectors*ratio)
        svg += f'<polygon points="{vertices}" fill="none" stroke="#E5DDDA"/>'
    vertices = " ".join(f'{p[0]:.3f},{p[1]:.3f}' for p in center+vectors*(np.array(dimensions)[:,None]/100))
    svg += f'<polygon points="{vertices}" fill="#C48678" fill-opacity=".25" stroke="#6F3040" stroke-width="2"/>'
    for label, position in zip(("傳統風險", "行為反應", "財務條件"), center+vectors*1.28):
        svg += f'<text x="{position[0]:.3f}" y="{position[1]:.3f}" text-anchor="middle" font-size="14">{label}</text>'
    images["radar"] = embed(svg + '</g></svg>')
    return images

from pathlib import Path
import pandas as pd
import numpy as np
from scipy.optimize import minimize

tickets=['0050.TW','0056.TW','00662.TW','00679B.TWO','00878.TW','00635U.TW']
days=252
start='2020-08-01'
end='2026-10-01'
risk=0.015 #無風剪利率

BASE_DIR = Path(__file__).resolve().parent
PRICE_FILE = BASE_DIR / "data" / "prices.csv"

def mpt():
    if not PRICE_FILE.exists():
        raise RuntimeError(
        "找不到行情資料，請先執行 update_data.py"
    )

    df = pd.read_csv(
    PRICE_FILE,
    index_col=0,
    parse_dates=True,   )

    df = df.reindex(columns=tickets)
    df = df.apply(pd.to_numeric, errors="coerce")

    missing_assets = [
        ticker for ticker in tickets
        if df[ticker].dropna().empty
    ]

    if missing_assets:
        raise RuntimeError(
            f"以下資產沒有有效行情資料：{', '.join(missing_assets)}"
        )


    log_returns = np.log(df / df.shift(1))

    returns = (
        log_returns
        .replace([np.inf, -np.inf], np.nan)
        .dropna(how="any")
    )

    if returns.empty:
        raise RuntimeError("清理後沒有可用的報酬率資料")

    if not np.isfinite(returns.to_numpy()).all():
        raise RuntimeError("報酬率資料包含無效數值")


    ept_returns = returns.mean() * days
    cov_matrix = returns.cov() * days
    cov_value = cov_matrix.to_numpy()
    asset=len(tickets)

#限制放空
    weight_0=np.full(asset,1/asset)
    constraints={'type':'eq','fun':lambda w:w.sum()-1}
    bonds=[(0,1)]*asset


#mvp
    def porfolio_var(w):
        return float(w@cov_value@w)
    mvp_res=minimize(porfolio_var,x0=weight_0,method='SLSQP',bounds=bonds,constraints=constraints)
    if not mvp_res.success:
        raise RuntimeError(f"MVP 最佳化失敗：{mvp_res.message}")
    mvp_w=mvp_res.x
    mvp_ret=float(mvp_w@ept_returns)
    mvp_vol=np.sqrt(max(porfolio_var(mvp_w),0))


#最大夏普
    def sharpe(w):
        s_ret = float(w @ ept_returns)
        variance = float(w @ cov_value @ w)
        s_vol = np.sqrt(max(variance, 0.0))

        if s_vol < 1e-12:
            return 1e6
        return -(s_ret - risk) / s_vol

    s_res=minimize(sharpe,x0=weight_0,method='SLSQP',bounds=bonds,constraints=constraints)
    if not s_res.success:
        raise RuntimeError(f"組合夏普植最大化失敗：{s_res.message}")
    s_w=s_res.x
    s_ret=float(s_w@ept_returns)
    s_vol=np.sqrt(max(porfolio_var(s_w),0))
    max_sharpe_ret = s_ret

#高報酬
    max_asset_ret = float(np.max(ept_returns))
    target_ret = float(mvp_ret + 0.75 * (max_asset_ret - mvp_ret))
    agg_constraints=[
        {'type':'eq','fun':lambda w:w.sum()-1},
        {'type':'eq','fun':lambda w:(w@ept_returns)-target_ret}
    ]
    agg_res=minimize(porfolio_var,x0=weight_0,method='SLSQP',bounds=bonds,constraints=agg_constraints)
    if not agg_res.success:
        raise RuntimeError(f"高目標報酬組合最佳化失敗：{agg_res.message}")

    agg_w=agg_res.x if agg_res.success else np.eye(asset)[np.argmax(ept_returns)]
    agg_ret=float(agg_w@ept_returns)
    agg_vol=np.sqrt(max(porfolio_var(agg_w),0))


    porfolio={
        'conservative':{
            'name':'保守型',
            'weights':dict(zip(tickets,mvp_w)),
            'return':mvp_ret,
            'vol':mvp_vol
        },
        'moderate':{
                    'name':'穩健型',
                    'weights':dict(zip(tickets,s_w)),
                    'return':s_ret,
                    'vol':s_vol
        },
        'aggressive':{
                    'name':'成長型',
                    'weights':dict(zip(tickets,agg_w)),
                    'return':agg_ret,
                    'vol':agg_vol
        },
    }

    rng=np.random.default_rng(42)
    rand_weight=rng.dirichlet(np.ones(len(tickets)),size=4000)
    p_returns=rand_weight@ept_returns
    p_vars=np.einsum('ij,jk,ik->i',rand_weight,cov_value,rand_weight)
    p_vol=np.sqrt(np.maximum(p_vars,0))

    chart_data = {
        "simulated": [
            {"x": float(vol), "y": float(ret)}
            for vol, ret in zip(p_vol, p_returns)
        ],
        "mvp": {"x": float(mvp_vol), "y": float(mvp_ret)},
        "max_sharpe": {"x": float(s_vol), "y": float(max_sharpe_ret)},
        "aggressive": {"x": float(agg_vol), "y": float(agg_ret)},
    }

    data_as_of = returns.index.max().strftime("%Y-%m-%d")

    return {
        "portfolios": porfolio,
        "chart": chart_data,
        "data_as_of": data_as_of,
    }


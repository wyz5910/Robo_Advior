import yfinance as yf
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from scipy.optimize import minimize

tickets=['0050.TW','0056.TW','00662.TW','00679B.TWO','00878.TW','00635U.TW']
days=252
start='2020-08-01'
end='2026-10-01'
risk=0.0015 #無風剪利率


def mpt():
    df=yf.download(tickets,start=start,end=end,auto_adjust=False,progress=False,threads=False)['Adj Close'].dropna(how='all')
    df.to_csv('data.csv')


    returns=df.pct_change(fill_method=None).dropna(how='any')
    ept_returns=returns.mean()*days
    cov_matrix=returns.cov()*days
    cov_value=cov_matrix.to_numpy()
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
    def shape(w):
        s_ret=w@ept_returns
        s_vol=np.sqrt(w@cov_value@w)
        return -(s_ret-risk)/s_vol

    s_res=minimize(shape,x0=weight_0,method='SLSQP',bounds=bonds,constraints=constraints)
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
                    'name':'積極型',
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

    plt.figure(figsize=(9,6))
    plt.scatter(p_vol,p_returns,c=(p_returns-risk)/p_vol,cmap='viridis',s=10,alpha=0.4,label='Simulatates Portfolios')
    plt.colorbar(label='Shape Ratio')
    
    plt.scatter(mvp_vol, mvp_ret, color="green", marker="o", s=150, label="Conservative (MVP)", zorder=5)
    plt.scatter(s_vol,max_sharpe_ret, color="gold", marker="^", s=150, label="Moderate (Max Sharpe)", zorder=5)
    plt.scatter(agg_vol, agg_ret, color="red", marker="s", s=150, label="Aggressive", zorder=5)

    plt.xlabel("Annualized Volatility (σ)")
    plt.ylabel("Annualized Expected Return")
    plt.title("Efficient Frontier and Investor Optimal Portfolios")
    plt.legend()
    plt.grid(True, linestyle="--", alpha=0.6)
    plt.tight_layout()
    plt.savefig("static/efficient_frontier.png", dpi=300)
    plt.close()

    return porfolio


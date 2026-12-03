"""
Prueba preliminar (exploratoria) de filtros de contexto sobre el conjunto de tendencia.
Reglas fijadas ANTES de mirar resultados, una sola variante por indicador:
  - indicador z-score con media/desv. expandente (solo pasado), mÃ­nimo 365 dÃ­as
  - filtro: si z > 1  -> exposiciÃ³n Ã— 0.5 (seÃ±al de "euforia"/riesgo); si no, sin cambio
Indicadores:
  F  funding medio 30 d (Binance perp)            alto = apalancamiento largo saturado
  N  flujo neto a exchanges 30 d / oferta en exch.  alto = entradas a exchanges (presiÃ³n vendedora)
  S  cambio 90 d de la oferta en exchanges         alto = monedas volviendo a exchanges
Retornos: posiciÃ³n decidida al cierre t se aplica a t+1 (sin costes; comparaciÃ³n relativa).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))
from app import estrategia  # noqa: E402

CM = Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "data" / "coinmetrics"
rng = np.random.default_rng(7)


def cargar(sym, cm):
    sp = pd.read_csv(RAIZ / f"data/spot_1d_{sym}.csv")
    sp.index = pd.to_datetime(sp.openTime, unit="ms").dt.normalize()
    close = sp.close.astype(float)
    fu = pd.read_csv(RAIZ / f"data/funding_{sym}.csv")
    fu.index = pd.to_datetime(fu.fundingTime, unit="ms")
    f_dia = fu.fundingRate.resample("1D").sum()  # suma de 3 cobros/dÃ­a
    c = pd.read_csv(CM / f"{cm}.csv", parse_dates=["time"])
    c.index = c.time.dt.tz_localize(None).dt.normalize()
    df = pd.DataFrame({"close": close}).join(f_dia.rename("fund")).join(
        c[["FlowInExNtv", "FlowOutExNtv", "SplyExNtv"]])
    t = estrategia.calcular(df.close)
    df["obj"] = t.objetivo
    df["ret"] = df.close.pct_change()
    # indicadores (todos con dato conocido al cierre de t; CM se publica ~1 dÃ­a despuÃ©s -> retraso 1 dÃ­a)
    df["F"] = df.fund.rolling(30).mean() * 365
    neto = (df.FlowInExNtv - df.FlowOutExNtv).shift(1)
    df["N"] = neto.rolling(30).sum() / df.SplyExNtv.shift(1)
    df["S"] = df.SplyExNtv.shift(1).pct_change(90)
    for k in "FNS":
        x = df[k]
        m = x.expanding(365).mean()
        s = x.expanding(365).std()
        df["z" + k] = (x - m) / s
    df["fwd30"] = df.close.shift(-30) / df.close - 1
    return df.dropna(subset=["obj"])


def metricas(r):
    r = r.dropna()
    eq = (1 + r).cumprod()
    dd = (eq / eq.cummax() - 1).min()
    sh = r.mean() / r.std() * np.sqrt(365)
    cvar = r[r <= r.quantile(0.05)].mean()
    cagr = eq.iloc[-1] ** (365 / len(r)) - 1
    return dict(cagr=cagr, sharpe=sh, maxdd=dd, cvar5=cvar)


def boot_dsharpe(a, b, bloque=30, n=2000):
    d = pd.concat([a, b], axis=1).dropna().to_numpy()
    T = len(d)
    out = []
    for _ in range(n):
        idx = np.concatenate([np.arange(s, s + bloque) % T for s in rng.integers(0, T, T // bloque + 1)])[:T]
        x = d[idx]
        sa = x[:, 0].mean() / x[:, 0].std()
        sb = x[:, 1].mean() / x[:, 1].std()
        out.append((sb - sa) * np.sqrt(365))
    out = np.array(out)
    return np.mean(out <= 0)  # p unilateral de "no mejora"


for sym, cm in (("BTCUSDT", "btc"), ("ETHUSDT", "eth")):
    df = cargar(sym, cm)
    base = (df.obj.shift(1) * df.ret)
    inicio = df[["zF", "zN", "zS"]].dropna().index.min()
    print(f"\n===== {sym}  (evaluaciÃ³n desde {inicio.date()}, {len(df.loc[inicio:])} dÃ­as) =====")
    b = base.loc[inicio:]
    mb = metricas(b)
    print(f"{'base':10s} CAGR {mb['cagr']:6.1%}  Sharpe {mb['sharpe']:.2f}  MaxDD {mb['maxdd']:6.1%}  CVaR5 {mb['cvar5']:.2%}")
    for k in "FNS":
        z = df["z" + k]
        mult = np.where(z > 1, 0.5, 1.0)
        r = (df.obj * mult).shift(1) * df.ret
        r = r.loc[inicio:]
        m = metricas(r)
        p = boot_dsharpe(b, r)
        expo = (z.loc[inicio:] > 1).mean()
        # IC: correlaciÃ³n de rangos del z con el retorno a 30 d (solapado -> solo orientativo)
        ic = df.loc[inicio:, ["z" + k, "fwd30"]].dropna().corr("spearman").iloc[0, 1]
        # mitades
        mitad = r.index[len(r) // 2]
        s1 = metricas(r.loc[:mitad])["sharpe"] - metricas(b.loc[:mitad])["sharpe"]
        s2 = metricas(r.loc[mitad:])["sharpe"] - metricas(b.loc[mitad:])["sharpe"]
        print(f"filtro {k:3s} CAGR {m['cagr']:6.1%}  Sharpe {m['sharpe']:.2f}  MaxDD {m['maxdd']:6.1%}  CVaR5 {m['cvar5']:.2%}"
              f"  | activo {expo:4.0%} dÃ­as  Î”Sharpe 1Âª/2Âª mitad {s1:+.2f}/{s2:+.2f}  p(no mejora) {p:.2f}  IC30 {ic:+.2f}")


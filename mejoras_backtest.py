"""
¿Qué adaptación merece entrar en el sistema en tiempo real?

  A. Conjunto con pesos iguales (referencia de la investigación anterior)
  B. A + tamaño por volatilidad: exposición = conjunto × min(1, vol_objetivo / vol_30d)
     con umbral de rebalanceo para no pagar comisiones por cambios pequeños
  C. Pesos adaptativos de las 20 señales (aprendizaje en línea, solo con datos pasados):
       C1. Hedge / pesos multiplicativos sobre el log-retorno acumulado de cada señal
       C2. Peso ∝ Sharpe positivo de cada señal en los últimos 365 días
  Evaluación: todo el periodo y fuera de muestra (desde 2022-07), con costes.
"""
import sys

import numpy as np
import pandas as pd

from tendencia_backtest import (CORTE_OOS, COSTE, INICIO_EVAL, L_MOM, N_SMA, cargar, metricas,
                                senal_mom, senal_sma)

sys.stdout.reconfigure(encoding="utf-8")


def senales(c: pd.Series) -> pd.DataFrame:
    return pd.concat([senal_sma(c, n).rename(f"m{n}") for n in N_SMA] +
                     [senal_mom(c, L).rename(f"r{L}") for L in L_MOM], axis=1)


def simular_objetivo(d: pd.DataFrame, objetivo: pd.Series, umbral: float, inicio=INICIO_EVAL, fin=None,
                     coste=COSTE) -> tuple[pd.Series, pd.Series]:
    """Sigue una exposición objetivo (decidida al cierre) operando solo si el cambio supera `umbral`."""
    sl = slice(inicio, fin)
    obj = objetivo.loc[sl].fillna(0).values
    ret = d.close.pct_change().loc[sl].values
    rf = d.rf.loc[sl].values
    w = np.zeros(len(obj))
    r = np.zeros(len(obj))
    prev = 0.0
    for i in range(len(obj)):
        r_i = 0.0 if i == 0 else prev * ret[i] + (1 - prev) * rf[i]
        nuevo = obj[i] if abs(obj[i] - prev) >= umbral or (obj[i] == 0 and prev > 0) else prev
        r[i] = r_i - coste * abs(nuevo - prev)
        prev = w[i] = nuevo
    idx = d.loc[sl].index
    return pd.Series(r, index=idx), pd.Series(w, index=idx)


def vol_30d(c: pd.Series) -> pd.Series:
    return np.log(c).diff().rolling(30).std() * np.sqrt(365)


def pesos_hedge(S: pd.DataFrame, d: pd.DataFrame, eta: float) -> pd.DataFrame:
    """Pesos multiplicativos: w_i ∝ exp(eta · Σ log(1 + r_i)) usando solo retornos ya realizados."""
    ret = d.close.pct_change()
    ri = S.shift(1).mul(ret, axis=0).add((1 - S.shift(1)).mul(d.rf, axis=0))
    acum = np.log1p(ri.fillna(0)).cumsum()
    z = eta * acum
    z = z.sub(z.max(axis=1), axis=0)
    w = np.exp(z)
    return w.div(w.sum(axis=1), axis=0)


def pesos_sharpe(S: pd.DataFrame, d: pd.DataFrame, ventana=365) -> pd.DataFrame:
    ret = d.close.pct_change()
    ri = S.shift(1).mul(ret, axis=0).add((1 - S.shift(1)).mul(d.rf, axis=0))
    exc = ri.sub(d.rf, axis=0)
    sh = exc.rolling(ventana).mean() / exc.rolling(ventana).std()
    w = sh.clip(lower=0)
    tot = w.sum(axis=1)
    igual = pd.DataFrame(1 / S.shape[1], index=S.index, columns=S.columns)
    return w.div(tot.replace(0, np.nan), axis=0).fillna(igual)


def fila(r, w, rf):
    m = metricas(r, rf)
    return {"CAGR": f"{m['cagr']:.1%}", "Sharpe": f"{m['sharpe']:.2f}", "Max DD": f"{m['max_dd']:.1%}",
            "Vol": f"{m['vol']:.0%}", "Exposición": f"{w.mean():.0%}", "Giro/año": f"{w.diff().abs().sum() / (len(w) / 365):.1f}"}


def main():
    pd.set_option("display.width", 200)
    for s in ("BTCUSDT", "ETHUSDT"):
        d = cargar(s)
        c = d.close
        S = senales(c)
        igual = S.mean(axis=1, skipna=False)
        vol = vol_30d(c)
        variantes = {"A  conjunto pesos iguales": (igual, 0.0)}
        for umb in (0.0, 0.05, 0.10):
            for vo in (0.30, 0.40, 0.50, 0.60):
                variantes[f"B  vol obj {vo:.0%} · umbral {umb:.0%}"] = (igual * np.minimum(1, vo / vol), umb)
        for eta in (1, 3, 10):
            w = pesos_hedge(S, d, eta)
            variantes[f"C1 hedge eta={eta}"] = ((w * S).sum(axis=1, min_count=20), 0.0)
        w = pesos_sharpe(S, d)
        variantes["C2 peso ∝ Sharpe 365d"] = ((w * S).sum(axis=1, min_count=20), 0.0)

        for titulo, ini in (("PERIODO COMPLETO", INICIO_EVAL), ("FUERA DE MUESTRA", CORTE_OOS)):
            filas = {}
            bh_r, bh_w = simular_objetivo(d, pd.Series(1.0, index=d.index), 0, ini)
            filas["Comprar y mantener"] = fila(bh_r, bh_w, d.rf)
            for k, (obj, umb) in variantes.items():
                r, w = simular_objetivo(d, obj, umb, ini)
                filas[k] = fila(r, w, d.rf)
            print(f"\n{s} · {titulo} (desde {ini})")
            print(pd.DataFrame(filas).T.to_string())


if __name__ == "__main__":
    main()

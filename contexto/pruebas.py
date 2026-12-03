"""
Banco de pruebas de filtros de contexto: simulación con costes y umbral (como el motor), métricas
invariantes a la escala y bootstrap por bloques emparejado.

Por qué el ratio retorno/|CVaR|: un filtro que solo reduce exposición baja el CVaR de forma mecánica
(menos posición → colas menores). El ratio no cambia si se escala toda la posición, así que solo mejora
si el filtro recorta en los días malos más que en los buenos.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DIAS = 365


def simular(objetivo: pd.Series, ret: pd.Series, coste: float, umbral: float) -> pd.Series:
    """
    Retorno diario de una posición que sigue 'objetivo' (decidido al cierre de t, aplicado a t+1),
    operando solo si el cambio es >= umbral o para salir del todo, y pagando 'coste' por unidad negociada.
    """
    obj = objetivo.reindex(ret.index).to_numpy(float)
    r = ret.to_numpy(float)
    peso, pendiente, out = 0.0, 0.0, np.full(len(r), np.nan)
    for i in range(len(r)):
        if i > 0 and not np.isnan(r[i]):
            out[i] = peso * r[i] - pendiente  # el coste de operar al cierre de ayer se resta hoy
        pendiente = 0.0
        o = obj[i]
        if np.isnan(o):
            continue
        if abs(o - peso) >= umbral or (o == 0 and peso > 0):
            pendiente = coste * abs(o - peso)
            peso = o
    return pd.Series(out, index=ret.index)


def metricas(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 30 or r.std() == 0:
        return {k: float("nan") for k in ("cagr", "sharpe", "ratio_cvar", "cvar5", "maxdd", "dias")}
    eq = (1 + r).cumprod()
    cvar = r[r <= r.quantile(0.05)].mean()
    return {"cagr": float(eq.iloc[-1] ** (DIAS / len(r)) - 1),
            "sharpe": float(r.mean() / r.std() * np.sqrt(DIAS)),
            "ratio_cvar": float(r.mean() * DIAS / abs(cvar)),   # retorno anual por unidad de cola diaria
            "cvar5": float(cvar),
            "maxdd": float((eq / eq.cummax() - 1).min()),
            "dias": int(len(r))}


def _ratio(x: np.ndarray) -> np.ndarray:
    """ratio retorno/|CVaR 5 %| por columna."""
    q = np.quantile(x, 0.05, axis=0)
    cola = np.where(x <= q, x, np.nan)
    return x.mean(axis=0) * DIAS / np.abs(np.nanmean(cola, axis=0))


def bootstrap_mejora(base: pd.Series, nuevo: pd.Series, bloque: int = 30, n: int = 5000,
                     semilla: int = 7) -> dict:
    """
    Bootstrap circular por bloques, emparejado (mismos días para ambas series).
    Devuelve la mejora observada del ratio y p = proporción de remuestras sin mejora (unilateral).
    """
    d = pd.concat([base, nuevo], axis=1).dropna().to_numpy()
    T = len(d)
    rng = np.random.default_rng(semilla)
    nb = T // bloque + 1
    difs = np.empty(n)
    for k in range(n):
        idx = (rng.integers(0, T, nb)[:, None] + np.arange(bloque)).ravel()[:T] % T
        rat = _ratio(d[idx])
        difs[k] = rat[1] - rat[0]
    obs = _ratio(d)
    return {"mejora_ratio": float(obs[1] - obs[0]),
            "mejora_ratio_pct": float((obs[1] - obs[0]) / abs(obs[0])) if obs[0] else float("nan"),
            "p": float((difs <= 0).mean())}


def holm(pvalores: dict[str, float], alfa: float = 0.05) -> dict[str, bool]:
    """Corrección de Holm: qué hipótesis siguen siendo significativas."""
    orden = sorted(pvalores, key=pvalores.get)
    m, ok, seguir = len(orden), {}, True
    for i, h in enumerate(orden):
        seguir = seguir and pvalores[h] <= alfa / (m - i)
        ok[h] = seguir
    return ok


def zscore_expandente(x: pd.Series, minimo: int) -> pd.Series:
    return (x - x.expanding(minimo).mean()) / x.expanding(minimo).std()

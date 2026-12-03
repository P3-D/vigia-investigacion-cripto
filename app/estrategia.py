"""
Lógica de la estrategia, sin red ni estado global. Todo se calcula solo con datos hasta el cierre de cada día.

  señales  : 20 señales binarias (precio > media de n días, retorno de L días > 0)
  conjunto : fracción de señales compradas (0 a 1)
  escala   : min(1, VOL_OBJETIVO / volatilidad realizada de 30 días)
  objetivo : conjunto × escala → peso del activo en su parte de la cartera
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C

NOMBRES = [f"m{n}" for n in C.N_SMA] + [f"r{L}" for L in C.L_MOM]


def senales(close: pd.Series) -> pd.DataFrame:
    cols = {}
    for n in C.N_SMA:
        m = close.rolling(n).mean()
        cols[f"m{n}"] = (close > m).astype(float).where(m.notna())
    for L in C.L_MOM:
        r = close / close.shift(L) - 1
        cols[f"r{L}"] = (r > 0).astype(float).where(r.notna())
    return pd.DataFrame(cols, index=close.index)[NOMBRES]


def volatilidad(close: pd.Series) -> pd.Series:
    return np.log(close).diff().rolling(C.VOL_VENTANA).std() * np.sqrt(365)


def calcular(close: pd.Series) -> pd.DataFrame:
    """Tabla diaria con señales, conjunto, volatilidad, escala y peso objetivo del campeón."""
    S = senales(close)
    out = S.copy()
    out["conjunto"] = S.mean(axis=1, skipna=False)
    out["vol"] = volatilidad(close)
    out["escala"] = np.minimum(1.0, C.VOL_OBJETIVO / out["vol"])
    out["objetivo"] = out["conjunto"] * out["escala"]
    return out


HORIZONTES = {"1d": 1, "7d": 7, "30d": 30}
TRAMOS = 5  # el conjunto (0–1) se agrupa en 5 tramos: 0–20 %, 20–40 %, … de señales alcistas
PREDICTORES = ("postura", "estadistica")


def predicciones(close: pd.Series, conjunto: pd.Series) -> dict[str, dict[str, pd.DataFrame]]:
    """
    Predicciones de dirección a 1, 7 y 30 días, sin mirar al futuro. Dos predictores:

      postura     : lo que "opina" la estrategia: sube si al menos la mitad de las 20 señales son alcistas.
      estadistica : p = P(sube en h días | tramo del conjunto hoy), estimada SOLO con días s cuyo resultado
                    ya se conocía en t (s + h ≤ t), con suavizado de Laplace (subidas+1)/(casos+2).
                    Predice sube si p ≥ 0,5; su confianza es max(p, 1−p).

    'resuelve' es la fecha en que se conoce el resultado (t + h); 'mov' el movimiento real en ese plazo.
    """
    c = close.to_numpy(float)
    n = len(c)
    conj = conjunto.reindex(close.index).to_numpy(float)
    valido = ~np.isnan(conj)
    tramo = np.where(valido, np.clip(np.floor(np.nan_to_num(conj) * TRAMOS), 0, TRAMOS - 1), -1).astype(int)
    fechas = [str(f)[:10] for f in close.index]
    idx = np.arange(n)
    res: dict[str, dict[str, pd.DataFrame]] = {k: {} for k in PREDICTORES}
    for clave, h in HORIZONTES.items():
        futuro = np.full(n, np.nan)
        futuro[:max(n - h, 0)] = c[h:]
        mov = futuro / c - 1
        sube = np.where(np.isnan(mov), np.nan, (mov > 0).astype(float))
        conocido = valido & ~np.isnan(sube)
        casos = np.zeros((TRAMOS, n))
        subidas = np.zeros((TRAMOS, n))
        for b in range(TRAMOS):
            m = conocido & (tramo == b)
            casos[b] = np.cumsum(m)
            subidas[b] = np.cumsum(m & (sube == 1))
        p = np.full(n, np.nan)
        ok = valido & (idx - h >= 0)
        j = idx[ok] - h  # último día cuyo resultado ya se conoce en t
        p[ok] = (subidas[tramo[ok], j] + 1) / (casos[tramo[ok], j] + 2)
        resuelve = np.array([fechas[i + h] if i + h < n else None for i in range(n)], dtype=object)
        comunes = {"tramo": tramo, "sube": sube, "mov": mov, "resuelve": resuelve}
        for nombre, pred, conf in (
            ("postura", np.where(valido, (conj >= 0.5).astype(float), np.nan), np.where(valido, np.abs(conj - 0.5) * 2, np.nan)),
            ("estadistica", np.where(np.isnan(p), np.nan, (p >= 0.5).astype(float)), np.maximum(p, 1 - p)),
        ):
            acierto = np.where(np.isnan(pred) | np.isnan(sube), np.nan, (pred == sube).astype(float))
            res[nombre][clave] = pd.DataFrame({**comunes, "p": p if nombre == "estadistica" else conj, "pred": pred,
                                               "confianza": conf, "acierto": acierto}, index=close.index)
    return res


def ventanas_acierto(hasta: str, desde_global: str, desde_vivo: str | None) -> dict[str, str | None]:
    h = pd.Timestamp(hasta)
    return {"dia": hasta,
            "semana": (h - pd.Timedelta(days=6)).strftime("%Y-%m-%d"),
            "mes": (h - pd.Timedelta(days=29)).strftime("%Y-%m-%d"),
            "vivo": desde_vivo,
            "global": desde_global}


def resumen_acierto(pred: dict[str, pd.DataFrame], hasta: str, desde_global: str, desde_vivo: str | None) -> dict:
    """
    % de acierto por horizonte, agrupado por la fecha en que se RESOLVIÓ la predicción:
    último cierre (día), últimos 7 días (semana), últimos 30 (mes), desde que arrancó en vivo, y global.

      acierto      : fracción de predicciones correctas
      ponderado    : igual pero pesando cada predicción por el tamaño del movimiento (|mov|): acertar
                     las caídas grandes vale más que acertar días planos
      siempre_sube : acierto de una referencia ingenua que siempre dice "sube", en las mismas fechas
    """
    out = {}
    for clave, df in pred.items():
        r = df[df.acierto.notna() & (df.resuelve <= hasta)]
        fila = {}
        for nombre, desde in ventanas_acierto(hasta, desde_global, desde_vivo).items():
            w = r[r.resuelve >= desde] if desde is not None else r.iloc[0:0]
            n = int(len(w))
            peso = w.mov.abs()
            fila[nombre] = {"n": n,
                            "aciertos": int(w.acierto.sum()),
                            "acierto": float(w.acierto.mean()) if n else None,
                            "ponderado": float((peso * w.acierto).sum() / peso.sum()) if n and peso.sum() > 0 else None,
                            "siempre_sube": float(w.sube.mean()) if n else None,
                            "desde": desde}
        out[clave] = fila
    return out


class Aprendiz:
    """
    Pesos multiplicativos (Hedge) sobre las 20 señales. Cada día, al conocerse el rendimiento de la
    jornada, cada señal suma el log-rendimiento que habría tenido como estrategia propia; los pesos son
    softmax(eta × acumulado). Solo usa rendimientos ya realizados.
    """

    def __init__(self, eta: float = C.ETA_RETADOR, acumulado: list[float] | None = None, dias: int = 0):
        self.eta = eta
        self.acum = np.array(acumulado if acumulado is not None else [0.0] * len(NOMBRES), dtype=float)
        self.dias = dias

    def actualizar(self, s_ayer: np.ndarray, ret_hoy: float, rf_hoy: float) -> None:
        r = s_ayer * ret_hoy + (1 - s_ayer) * rf_hoy
        self.acum += np.where(np.isnan(r), 0.0, np.log1p(np.nan_to_num(r)))
        self.dias += 1

    def pesos(self) -> np.ndarray:
        z = self.eta * self.acum
        w = np.exp(z - z.max())
        return w / w.sum()

    def exposicion(self, s_hoy: np.ndarray) -> float:
        if np.isnan(s_hoy).any():
            return float("nan")
        return float((self.pesos() * s_hoy).sum())

    def a_dict(self) -> dict:
        return {"eta": self.eta, "acumulado": self.acum.tolist(), "dias": self.dias}

    @classmethod
    def de_dict(cls, d: dict) -> "Aprendiz":
        return cls(d["eta"], d["acumulado"], d.get("dias", 0))

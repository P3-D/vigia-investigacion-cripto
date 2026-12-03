"""
Fase 3 — hipótesis de texto y eventos (hipotesis/texto.yaml) sobre el conjunto de tendencia.

Uso:  .venv\\Scripts\\python.exe -m contexto.mvp_texto
Salidas: resultados/contexto_texto.json y .html; cada ejecución se anota en hipotesis/ejecuciones.jsonl
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from app import config as C
from app import estrategia
from . import evaluacion, lago
from .mvp_derivados import RETRASO_DECISION, velas

RAIZ = Path(__file__).resolve().parent.parent
REGISTRO = RAIZ / "hipotesis" / "texto.yaml"
SALIDA = RAIZ / "resultados" / "contexto_texto"
UMBRAL_HACK = 100e6


def hackeo_reciente(t: pd.DatetimeIndex, dias: int = 7) -> pd.Series:
    """True si en los 'dias' anteriores a cada decisión se conoció un hackeo >= 100 M USD."""
    h = lago.leer_a_fecha("defillama_hacks")
    cuando = np.sort(h.loc[h.valor >= UMBRAL_HACK, "conocido_en"].to_numpy("datetime64[ns]"))
    tt = t.to_numpy("datetime64[ns]")
    n_hasta = np.searchsorted(cuando, tt, side="right")
    n_antes = np.searchsorted(cuando, tt - np.timedelta64(dias, "D"), side="right")
    return pd.Series(n_hasta - n_antes > 0, index=t)


def pico_gdelt(tema: str, t: pd.DatetimeIndex, hasta: str) -> pd.Series:
    """z de crecimiento de la cuota del tema, con lo conocido en cada decisión (GDELT del día D se conoce D+1 00:15)."""
    datos = lago.leer_a_fecha("gdelt")
    for clave in ("cripto", tema):  # relleno incompleto: no se evalúa con datos parciales
        hecho = datos[(datos.clave == clave) & datos.variable.isin(["articulos", "sin_datos"])]
        if hecho.empty or hecho.fecha_evento.max() < pd.Timestamp(hasta):
            return pd.Series(np.nan, index=t)
    dia = lambda clave: datos[(datos.clave == clave) & (datos.variable == "articulos")].set_index("fecha_evento").valor
    n, total = dia(tema), dia("cripto")
    dias = pd.date_range(min(n.index.min(), total.index.min()), max(n.index.max(), total.index.max()), freq="D")
    cuota = (n.reindex(dias) / total.reindex(dias).replace(0, np.nan))
    z = (cuota.rolling(7, min_periods=7).mean() - cuota.rolling(90, min_periods=90).mean()) / \
        cuota.rolling(90, min_periods=90).std()
    conocido = z.copy()
    conocido.index = z.index + pd.Timedelta(days=1, minutes=15)  # el z del día D usa el dato de D
    return pd.merge_asof(pd.DataFrame({"t": t}), conocido.rename("z").rename_axis("k").reset_index(),
                         left_on="t", right_on="k").set_index("t").z


def evaluar() -> dict:
    reg = yaml.safe_load(REGISTRO.read_text(encoding="utf-8"))
    datos = {}
    for sym in C.SIMBOLOS:
        close = velas(sym)
        t = close.index + RETRASO_DECISION
        base = estrategia.calcular(close).objetivo
        h5 = hackeo_reciente(t)
        fin = reg["periodos"]["reservado"][1]
        z6, z7 = pico_gdelt("regulacion", t, fin), pico_gdelt("hackeo", t, fin)
        hacks = lago.leer_a_fecha("defillama_hacks")
        inicio_hacks = hacks.fecha_evento.min() + pd.Timedelta(days=1)
        objs = {"base": base,
                "H5": base * pd.Series(np.where(h5.to_numpy(), 0.5, 1.0), index=close.index).where(t >= inicio_hacks)}
        for h, z in (("H6", z6), ("H7", z7)):
            mult = pd.Series(np.where(z.to_numpy() > 2, 0.5, 1.0), index=close.index).where(z.notna().to_numpy())
            objs[h] = base * mult
        datos[sym] = {"ret": close.pct_change(), "obj": objs}
    return evaluacion.evaluar(datos, reg)


INTRO = ("Hackeos de DeFiLlama y volumen de noticias de GDELT. Si se cumple la condición, la exposición se reduce "
         "a la mitad. Registro: <code>hipotesis/texto.yaml</code>.")


def main() -> dict:
    res = evaluar()
    evaluacion.guardar(res, SALIDA, "Vigía · contexto de texto y eventos (Fase 3)", INTRO)
    return res


if __name__ == "__main__":
    evaluacion.imprimir(main())
    print(f"Informe: {SALIDA.with_suffix('.html')}")

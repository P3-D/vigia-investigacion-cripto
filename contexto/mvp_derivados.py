"""
Fase 1 — MVP de derivados: evalúa las hipótesis registradas en hipotesis/derivados.yaml sobre el
conjunto de tendencia, con datos del lago leídos «a fecha de decisión».

Uso:  .venv\\Scripts\\python.exe -m contexto.mvp_derivados
Salidas: resultados/contexto_derivados.json y .html; cada ejecución se anota en hipotesis/ejecuciones.jsonl
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from app import config as C
from app import estrategia
from . import evaluacion, lago
from .pruebas import zscore_expandente

RAIZ = Path(__file__).resolve().parent.parent
REGISTRO = RAIZ / "hipotesis" / "derivados.yaml"
SALIDA = RAIZ / "resultados" / "contexto_derivados"
RETRASO_DECISION = pd.Timedelta(days=1, minutes=5)  # vela del día D → decisión a las 00:05 UTC de D+1


def velas(sym: str) -> pd.Series:
    con = sqlite3.connect(f"file:{C.DB_PATH}?mode=ro", uri=True)
    df = pd.read_sql("SELECT fecha, close FROM velas_1d WHERE symbol = ? ORDER BY fecha", con, params=(sym,))
    con.close()
    return pd.Series(df.close.to_numpy(float), index=pd.to_datetime(df.fecha), name=sym)


def vencimientos(desde: int, hasta: int) -> pd.DatetimeIndex:
    """Último viernes de mar/jun/sep/dic a las 08:00 UTC (entrega de los trimestrales de Binance)."""
    out = []
    for a in range(desde, hasta + 1):
        for m in (3, 6, 9, 12):
            fin = pd.Timestamp(a, m, 1) + pd.offsets.MonthEnd(0)
            out.append(fin - pd.Timedelta(days=(fin.weekday() - 4) % 7) + pd.Timedelta(hours=8))
    return pd.DatetimeIndex(out)


def indicadores(sym: str, close: pd.Series) -> pd.DataFrame:
    """Indicadores por día D, usando solo lo conocido a las 00:05 UTC de D+1."""
    t = close.index + RETRASO_DECISION
    out = pd.DataFrame(index=close.index)

    # H1: funding medio 30 días, anualizado (3 cobros al día)
    f = lago.leer_a_fecha("binance_funding")
    f = f[f.clave == sym].set_index("conocido_en").sort_index().valor
    media30 = f.rolling("30D").mean() * 3 * 365
    out["funding30"] = pd.merge_asof(pd.DataFrame({"t": t}), media30.rename("v").reset_index(),
                                     left_on="t", right_on="conocido_en").v.to_numpy()

    # H2: cambio log a 30 días del interés abierto en monedas
    oi = lago.serie_punto_en_el_tiempo("binance_oi", sym, "oi_monedas", t)
    # el archivo de Binance trae algún 0 suelto (2022-03-07, 2024-07-11/12): se toma el último valor válido
    out["oi"] = oi.where(oi > 0).ffill(limit=3).to_numpy()
    out["oi_cambio30"] = np.log(out.oi).diff(30)

    # H3: prima anualizada del trimestral sobre el contado, media de 7 días
    trim = lago.serie_punto_en_el_tiempo("binance_trim", sym, "trim_close", t).to_numpy()
    venc = vencimientos(2020, 2028)
    dias_venc = np.array([(venc[venc > x][0] - x).total_seconds() / 86400 for x in t])
    out["prima_trim"] = (trim / close.to_numpy() - 1) * 365 / dias_venc
    out["prima_trim7"] = out.prima_trim.rolling(7).mean()

    # H4: volatilidad implícita (DVOL de Deribit, en %)
    out["dvol"] = lago.serie_punto_en_el_tiempo("deribit_dvol", sym, "dvol", t).to_numpy()
    return out


def objetivos(close: pd.Series, ind: pd.DataFrame, reg: dict) -> dict[str, pd.Series]:
    base = estrategia.calcular(close)
    minimo = reg["comun"]["zscore"]["minimo_dias"]
    objs = {"base": base.objetivo}
    for h, col in (("H1", "funding30"), ("H2", "oi_cambio30"), ("H3", "prima_trim7")):
        z = zscore_expandente(ind[col].dropna(), minimo).reindex(ind.index)
        mult = pd.Series(np.where(z > 1, 0.5, 1.0), index=ind.index).where(z.notna())
        objs[h] = base.objetivo * mult  # NaN donde el indicador aún no existe
    escala_iv = np.minimum(1.0, C.VOL_OBJETIVO / (ind.dvol / 100))
    objs["H4"] = base.conjunto * escala_iv
    return objs


def evaluar() -> dict:
    reg = yaml.safe_load(REGISTRO.read_text(encoding="utf-8"))
    datos = {}
    for sym in C.SIMBOLOS:
        close = velas(sym)
        ind = indicadores(sym, close)
        datos[sym] = {"close": close, "ret": close.pct_change(), "ind": ind, "obj": objetivos(close, ind, reg)}
    return evaluacion.evaluar(datos, reg)


INTRO = ("Regla común: si el indicador supera en 1 desviación su media histórica (solo pasado, mínimo 365 días), "
         "la exposición se reduce a la mitad. Registro: <code>hipotesis/derivados.yaml</code>.")


def main() -> dict:
    res = evaluar()
    evaluacion.guardar(res, SALIDA, "Vigía · contexto de derivados (Fase 1)", INTRO)
    return res


if __name__ == "__main__":
    evaluacion.imprimir(main())
    print(f"Informe: {SALIDA.with_suffix('.html')}")

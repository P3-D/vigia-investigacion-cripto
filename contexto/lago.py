"""
Lago de datos bitemporal: Parquet de solo añadido + consultas con DuckDB.

Cada fila guarda:
  fuente        de dónde viene (p. ej. 'binance_oi')
  clave         qué serie es (p. ej. 'BTCUSDT')
  fecha_evento  a qué momento se refiere el dato (UTC)
  conocido_en   desde cuándo se podía conocer (UTC). En capturas en vivo es la hora de descarga; en
                rellenos históricos, la hora de publicación estimada (y origen = 'relleno')
  version       instante de la ingesta: cada ingesta es una versión; nada se sobrescribe
  origen        'captura' (visto en vivo) o 'relleno' (descargado después)
  variable, valor

Una consulta «a fecha t» devuelve, para cada (clave, fecha_evento, variable), la última versión con
conocido_en ≤ t. Así un dato revisado después de t nunca se cuela en una decisión tomada en t.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

RAIZ = Path(__file__).resolve().parent.parent / "data" / "lago"
COLUMNAS = ["fuente", "clave", "fecha_evento", "conocido_en", "version", "origen", "variable", "valor"]


def ahora() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)


def escribir(fuente: str, df: pd.DataFrame, origen: str, raiz: Path = RAIZ) -> Path | None:
    """
    Añade una versión. df en formato largo con columnas clave, fecha_evento, conocido_en, variable, valor
    (fechas UTC sin zona). Devuelve el archivo escrito, o None si no había filas.
    """
    if df.empty:
        return None
    if origen not in ("captura", "relleno"):
        raise ValueError("origen debe ser 'captura' o 'relleno'")
    v = ahora()
    out = df.assign(fuente=fuente, version=v, origen=origen)
    out["fecha_evento"] = pd.to_datetime(out.fecha_evento)
    out["conocido_en"] = pd.to_datetime(out.conocido_en)
    out["valor"] = out.valor.astype(float)
    out = out.dropna(subset=["valor"])[COLUMNAS]
    if (out.conocido_en < out.fecha_evento).any():
        raise ValueError(f"{fuente}: hay datos 'conocidos' antes de ocurrir")
    carpeta = raiz / f"fuente={fuente}"
    carpeta.mkdir(parents=True, exist_ok=True)
    # sufijo aleatorio: dos escrituras en el mismo tic del reloj no deben pisarse
    archivo = carpeta / f"v{v:%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex[:8]}.parquet"
    out.to_parquet(archivo, index=False)
    return archivo


def _patron(fuente: str, raiz: Path) -> str | None:
    carpeta = raiz / f"fuente={fuente}"
    if not carpeta.exists() or not any(carpeta.glob("*.parquet")):
        return None
    return str(carpeta / "*.parquet").replace("\\", "/")


def leer_a_fecha(fuente: str, a_fecha: pd.Timestamp | str | None = None, raiz: Path = RAIZ) -> pd.DataFrame:
    """Lo que se sabía a una fecha (por defecto, hoy): última versión conocida de cada dato."""
    patron = _patron(fuente, raiz)
    if patron is None:
        return pd.DataFrame(columns=COLUMNAS)
    t = pd.Timestamp(a_fecha) if a_fecha is not None else ahora()
    sql = f"""
        SELECT * EXCLUDE (rn) FROM (
            SELECT *, row_number() OVER (PARTITION BY clave, fecha_evento, variable
                                         ORDER BY conocido_en DESC, version DESC) AS rn
            FROM read_parquet('{patron}') WHERE conocido_en <= ?
        ) WHERE rn = 1 ORDER BY clave, variable, fecha_evento"""
    return duckdb.connect().execute(sql, [t.to_pydatetime()]).df()


def serie_punto_en_el_tiempo(fuente: str, clave: str, variable: str, decisiones: pd.DatetimeIndex,
                             raiz: Path = RAIZ) -> pd.Series:
    """
    Para cada instante de decisión, el último valor de la serie que ya se conocía en ese instante
    (ASOF JOIN sobre conocido_en). Usa la primera versión publicada de cada dato salvo que una revisión
    ya fuese conocida antes de la decisión.
    """
    patron = _patron(fuente, raiz)
    if patron is None:
        return pd.Series(index=decisiones, dtype=float)
    con = duckdb.connect()
    con.register("dec", pd.DataFrame({"t": pd.to_datetime(decisiones)}))
    sql = f"""
        WITH obs AS (
            SELECT fecha_evento, conocido_en, valor FROM read_parquet('{patron}')
            WHERE clave = ? AND variable = ?
        ),
        -- para cada decisión: entre los datos conocidos, el de fecha_evento más reciente y, de ese, la
        -- versión más reciente ya conocida
        cand AS (
            SELECT d.t, o.fecha_evento, o.conocido_en, o.valor FROM dec d JOIN obs o ON o.conocido_en <= d.t
        ),
        mejor AS (
            SELECT t, arg_max(valor, (fecha_evento, conocido_en)) AS valor FROM cand GROUP BY t
        )
        SELECT d.t, m.valor FROM dec d LEFT JOIN mejor m USING (t) ORDER BY d.t"""
    df = con.execute(sql, [clave, variable]).df()
    return pd.Series(df.valor.to_numpy(float), index=pd.DatetimeIndex(df.t), name=variable)


def resumen(raiz: Path = RAIZ) -> pd.DataFrame:
    """Qué hay en el lago: fuente, clave, variable, primer y último dato, nº de versiones."""
    if not raiz.exists() or not any(raiz.glob("fuente=*/*.parquet")):
        return pd.DataFrame()
    patron = str(raiz / "fuente=*" / "*.parquet").replace("\\", "/")
    return duckdb.connect().execute(f"""
        SELECT fuente, clave, variable, min(fecha_evento) AS desde, max(fecha_evento) AS hasta,
               count(DISTINCT version) AS versiones, count(*) AS filas
        FROM read_parquet('{patron}') GROUP BY ALL ORDER BY ALL""").df()

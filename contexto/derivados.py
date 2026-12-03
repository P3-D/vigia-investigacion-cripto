"""
Descarga de datos de derivados (todos públicos y gratuitos, sin claves) hacia el lago bitemporal.

  binance_funding   cobros de funding del perpetuo USDT-M (cada 8 h)          desde 2019-09
  binance_oi        interés abierto y ratios largo/corto al cierre de cada día desde 2020-09
                    (archivo diario de data.binance.vision; la API REST solo guarda 30 días)
  binance_prima     índice de prima del perpetuo (vela diaria)                  desde 2019-12
  binance_trim      futuro trimestral continuo (contrato vigente, vela diaria)  desde 2021-02
  deribit_dvol      índice de volatilidad implícita DVOL (vela diaria)          desde 2021-03

La primera descarga es 'relleno' (conocido_en = hora de publicación estimada: cierre de la vela o
del cobro). Las siguientes son 'captura' (conocido_en = hora real de descarga).

Uso:  .venv\\Scripts\\python.exe -m contexto.derivados
"""
from __future__ import annotations

import io
import logging
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

from . import lago

log = logging.getLogger("contexto.derivados")
SIMBOLOS = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}
FAPI = "https://fapi.binance.com"
ARCHIVO = "https://data.binance.vision/data/futures/um/daily/metrics"
DERIBIT = "https://www.deribit.com/api/v2/public/get_volatility_index_data"
INICIO = {"binance_funding": "2019-09-01", "binance_oi": "2020-08-01", "binance_prima": "2019-09-01",
          "binance_trim": "2020-12-01", "deribit_dvol": "2021-03-01"}
sesion = requests.Session()
sesion.headers["User-Agent"] = "vigia-contexto/1.0"
sesion.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))


def _get(url, **params):
    for intento in range(4):
        try:
            r = sesion.get(url, params=params, timeout=30)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r
        except requests.RequestException:
            if intento == 3:
                raise
    return None


def _ms(t: pd.Timestamp) -> int:
    return int(pd.Timestamp(t).value // 1_000_000)


def _largo(df: pd.DataFrame, clave: str, columnas: dict[str, str]) -> pd.DataFrame:
    partes = [pd.DataFrame({"clave": clave, "fecha_evento": df.fecha_evento, "conocido_en": df.conocido_en,
                            "variable": var, "valor": pd.to_numeric(df[col], errors="coerce")})
              for col, var in columnas.items()]
    return pd.concat(partes, ignore_index=True)


# ---------- descargadores: devuelven formato largo con conocido_en = publicación estimada ----------

def funding(sym: str, desde: pd.Timestamp) -> pd.DataFrame:
    filas, t = [], _ms(desde)
    while True:
        r = _get(f"{FAPI}/fapi/v1/fundingRate", symbol=sym, startTime=t, limit=1000).json()
        if not r:
            break
        filas += r
        t = r[-1]["fundingTime"] + 1
        if len(r) < 1000:
            break
    if not filas:
        return pd.DataFrame()
    df = pd.DataFrame(filas)
    df["fecha_evento"] = pd.to_datetime(df.fundingTime, unit="ms")
    df["conocido_en"] = df.fecha_evento
    return _largo(df, sym, {"fundingRate": "funding"})


def _klines(ruta: str, desde: pd.Timestamp, **params) -> pd.DataFrame:
    filas, t = [], _ms(desde)
    while True:
        r = _get(f"{FAPI}{ruta}", interval="1d", startTime=t, limit=1500, **params).json()
        if not r:
            break
        filas += r
        t = r[-1][0] + 86_400_000
        if len(r) < 1500:
            break
    if not filas:
        return pd.DataFrame()
    df = pd.DataFrame(filas).iloc[:, :7]
    df.columns = ["abre", "open", "high", "low", "close", "volume", "cierra"]
    df["fecha_evento"] = pd.to_datetime(df.abre, unit="ms")
    df["conocido_en"] = pd.to_datetime(df.cierra + 1, unit="ms")
    return df[df.conocido_en <= lago.ahora()]  # solo velas ya cerradas


def prima(sym: str, desde: pd.Timestamp) -> pd.DataFrame:
    df = _klines("/fapi/v1/premiumIndexKlines", desde, symbol=sym)
    return _largo(df, sym, {"close": "prima"}) if len(df) else df


def trimestral(sym: str, desde: pd.Timestamp) -> pd.DataFrame:
    df = _klines("/fapi/v1/continuousKlines", desde, pair=sym, contractType="CURRENT_QUARTER")
    return _largo(df, sym, {"close": "trim_close"}) if len(df) else df


def _oi_dia(sym: str, dia: pd.Timestamp) -> pd.DataFrame | None:
    r = _get(f"{ARCHIVO}/{sym}/{sym}-metrics-{dia:%Y-%m-%d}.zip")
    if r is None:
        return None
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        df = pd.read_csv(z.open(z.namelist()[0]))
    df["create_time"] = pd.to_datetime(df.create_time)
    df = df[(df.create_time < dia + pd.Timedelta(days=1)) & (df.sum_open_interest > 0)].drop_duplicates("create_time")
    if df.empty:
        return None
    u = df.iloc[[-1]].copy()  # foto al cierre del día (≈ 23:55 UTC)
    u["fecha_evento"] = u.create_time
    u["conocido_en"] = u.create_time + pd.Timedelta(minutes=5)
    return u


def interes_abierto(sym: str, desde: pd.Timestamp) -> pd.DataFrame:
    hoy = lago.ahora().normalize()
    dias = list(pd.date_range(desde.normalize(), hoy - pd.Timedelta(days=1), freq="D"))
    with ThreadPoolExecutor(12) as ex:
        partes = [p for p in ex.map(lambda d: _oi_dia(sym, d), dias) if p is not None]
    if not partes:
        return pd.DataFrame()
    df = pd.concat(partes, ignore_index=True)
    return _largo(df, sym, {"sum_open_interest": "oi_monedas", "sum_open_interest_value": "oi_usd",
                            "sum_toptrader_long_short_ratio": "ls_top", "count_long_short_ratio": "ls_cuentas"})


def dvol(sym: str, desde: pd.Timestamp) -> pd.DataFrame:
    moneda = SIMBOLOS[sym]
    filas, ini, fin = [], _ms(desde), _ms(lago.ahora())
    while ini < fin:
        tramo_fin = min(fin, ini + 900 * 86_400_000)
        r = _get(DERIBIT, currency=moneda, start_timestamp=ini, end_timestamp=tramo_fin, resolution="1D").json()
        filas += r["result"]["data"]
        ini = tramo_fin + 1
    if not filas:
        return pd.DataFrame()
    df = pd.DataFrame(filas, columns=["t", "open", "high", "low", "close"]).drop_duplicates("t")
    df["fecha_evento"] = pd.to_datetime(df.t, unit="ms")
    df["conocido_en"] = df.fecha_evento + pd.Timedelta(days=1)
    df = df[df.conocido_en <= lago.ahora()]
    return _largo(df, sym, {"close": "dvol"})


FUENTES = {"binance_funding": funding, "binance_oi": interes_abierto, "binance_prima": prima,
           "binance_trim": trimestral, "deribit_dvol": dvol}


def actualizar(fuentes: list[str] | None = None) -> dict[str, int]:
    """Descarga lo nuevo de cada fuente y lo añade al lago. Devuelve filas añadidas por fuente."""
    hechas = {}
    for fuente in fuentes or FUENTES:
        conocido = lago.leer_a_fecha(fuente)
        total = 0
        for sym in SIMBOLOS:
            previo = conocido[conocido.clave == sym]
            if previo.empty:
                desde, origen = pd.Timestamp(INICIO[fuente]), "relleno"
            else:
                ultimo = previo.fecha_evento.max()
                desde = (ultimo + pd.Timedelta(days=1)).normalize() if fuente == "binance_oi" else ultimo + pd.Timedelta(milliseconds=1)
                origen = "captura"
            nuevo = FUENTES[fuente](sym, desde)
            if len(nuevo) and not previo.empty:
                nuevo = nuevo[nuevo.fecha_evento > previo.fecha_evento.max()]
            if len(nuevo) and origen == "captura":
                nuevo = nuevo.assign(conocido_en=lago.ahora())
            lago.escribir(fuente, nuevo, origen)
            total += len(nuevo)
            log.info("%s %s: %d filas nuevas (%s)", fuente, sym, len(nuevo), origen)
        hechas[fuente] = total
    return hechas


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(actualizar())
    print(lago.resumen().to_string())

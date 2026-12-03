"""
Descarga datos públicos de Binance (sin API key) para la investigación de carry de funding.

  - Historial de funding del perpetuo USDⓈ-M  (/fapi/v1/fundingRate)  -> data/funding_<SYM>.csv
  - Velas diarias spot                        (/api/v3/klines)        -> data/spot_1d_<SYM>.csv
  - Velas diarias del perpetuo                (/fapi/v1/klines)       -> data/perp_1d_<SYM>.csv

Uso:
    .venv/Scripts/python.exe descargar_datos.py                 # BTCUSDT y ETHUSDT
    .venv/Scripts/python.exe descargar_datos.py SOLUSDT BNBUSDT # otros símbolos

Si los CSV ya existen, solo descarga lo nuevo (actualización incremental).
"""
import sys
import time
from pathlib import Path

import pandas as pd
import requests

sys.stdout.reconfigure(encoding="utf-8")

DATA = Path(__file__).parent / "data"
DATA.mkdir(exist_ok=True)

FAPI = "https://fapi.binance.com"
SPOT = "https://api.binance.com"
INICIO_MS = int(pd.Timestamp("2019-09-01", tz="UTC").timestamp() * 1000)       # perpetuos
INICIO_SPOT_MS = int(pd.Timestamp("2017-08-01", tz="UTC").timestamp() * 1000)  # spot: todo el historial
DIA_MS = 86_400_000
TESORO = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/avg_interest_rates"

session = requests.Session()
session.headers["User-Agent"] = "research-script/1.0"


def _get(url: str, params: dict) -> list:
    for intento in range(5):
        r = session.get(url, params=params, timeout=30)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (418, 429):  # rate limit: esperar y reintentar
            time.sleep(10 * (intento + 1))
            continue
        r.raise_for_status()
    raise RuntimeError(f"Fallaron los reintentos: {url} {params}")


def _inicio_incremental(path: Path, col_ms: str, inicio_ms: int = INICIO_MS) -> tuple[pd.DataFrame | None, int]:
    if path.exists():
        prev = pd.read_csv(path)
        # Si el archivo empieza mucho después del inicio pedido, se vuelve a descargar entero
        if len(prev) and prev[col_ms].min() <= inicio_ms + 60 * DIA_MS:
            return prev, int(prev[col_ms].max()) + 1
    return None, inicio_ms


def descargar_funding(symbol: str) -> pd.DataFrame:
    path = DATA / f"funding_{symbol}.csv"
    prev, start = _inicio_incremental(path, "fundingTime")
    filas = []
    while True:
        lote = _get(f"{FAPI}/fapi/v1/fundingRate",
                    {"symbol": symbol, "startTime": start, "limit": 1000})
        if not lote:
            break
        filas.extend(lote)
        start = lote[-1]["fundingTime"] + 1
        if len(lote) < 1000:
            break
        time.sleep(0.3)
    nuevo = pd.DataFrame(filas)
    if len(nuevo):
        nuevo = nuevo[["fundingTime", "fundingRate", "markPrice"]]
        nuevo["fundingRate"] = pd.to_numeric(nuevo["fundingRate"])
        nuevo["markPrice"] = pd.to_numeric(nuevo["markPrice"], errors="coerce")
    df = pd.concat([prev, nuevo]) if prev is not None else nuevo
    df = df.drop_duplicates("fundingTime").sort_values("fundingTime")
    df.to_csv(path, index=False)
    return df


KCOLS = ["openTime", "open", "high", "low", "close", "volume", "closeTime",
         "quoteVolume", "trades", "takerBuyBase", "takerBuyQuote", "ignore"]


def descargar_klines(symbol: str, mercado: str) -> pd.DataFrame:
    base, endpoint, limite = ((SPOT, "/api/v3/klines", 1000) if mercado == "spot"
                              else (FAPI, "/fapi/v1/klines", 1500))
    path = DATA / f"{mercado}_1d_{symbol}.csv"
    prev, start = _inicio_incremental(path, "openTime", INICIO_SPOT_MS if mercado == "spot" else INICIO_MS)
    ahora_ms = int(time.time() * 1000)
    filas = []
    while start < ahora_ms:
        lote = _get(f"{base}{endpoint}",
                    {"symbol": symbol, "interval": "1d", "startTime": start, "limit": limite})
        if not lote:
            break
        filas.extend(lote)
        start = lote[-1][0] + DIA_MS
        if len(lote) < limite:
            break
        time.sleep(0.3)
    nuevo = pd.DataFrame(filas, columns=KCOLS)
    # Solo velas cerradas: descarta la vela del día en curso
    nuevo = nuevo[nuevo["closeTime"] < ahora_ms]
    for c in ["open", "high", "low", "close", "volume", "quoteVolume"]:
        nuevo[c] = pd.to_numeric(nuevo[c])
    nuevo = nuevo[["openTime", "open", "high", "low", "close", "volume", "quoteVolume"]]
    df = pd.concat([prev, nuevo]) if prev is not None else nuevo
    df = df.drop_duplicates("openTime").sort_values("openTime")
    df.to_csv(path, index=False)
    return df


def descargar_tbill() -> pd.DataFrame:
    """Tipo medio mensual de las letras del Tesoro de EE. UU. (Fiscal Data API, % anual)."""
    params = {"filter": "security_desc:eq:Treasury Bills,record_date:gte:2017-01-01",
              "fields": "record_date,avg_interest_rate_amt", "sort": "record_date", "page[size]": 1000}
    j = _get(TESORO, params)
    df = pd.DataFrame(j["data"]).rename(columns={"record_date": "fecha", "avg_interest_rate_amt": "tasa_pct"})
    df["tasa_pct"] = pd.to_numeric(df.tasa_pct)
    df.to_csv(DATA / "tbill_mensual.csv", index=False)
    return df


def main(simbolos: list[str]) -> None:
    tb = descargar_tbill()
    print(f"Letras del Tesoro: {len(tb)} meses, último {tb.iloc[-1].fecha} = {tb.iloc[-1].tasa_pct:.2f} %")
    for sym in simbolos:
        f = descargar_funding(sym)
        s = descargar_klines(sym, "spot")
        p = descargar_klines(sym, "perp")
        ts = lambda ms: pd.to_datetime(ms, unit="ms", utc=True).strftime("%Y-%m-%d")
        print(f"{sym}: funding {len(f)} eventos ({ts(f.fundingTime.min())} -> {ts(f.fundingTime.max())}), "
              f"spot {len(s)} días, perp {len(p)} días")


if __name__ == "__main__":
    main(sys.argv[1:] or ["BTCUSDT", "ETHUSDT"])

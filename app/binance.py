"""Acceso a datos públicos de Binance (REST y WebSocket) y a los tipos del Tesoro de EE. UU. Sin claves."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable

import pandas as pd
import requests
import websockets

from . import config as C

log = logging.getLogger("vigia.binance")
_ses = requests.Session()
_ses.headers["User-Agent"] = "vigia-local/1.0"
DIA_MS = 86_400_000


def _get(url: str, params: dict) -> list | dict:
    for intento in range(5):
        r = _ses.get(url, params=params, timeout=20)
        if r.status_code == 200:
            return r.json()
        if r.status_code in (418, 429):
            time.sleep(5 * (intento + 1))
            continue
        r.raise_for_status()
    raise RuntimeError(f"Binance no respondió: {url}")


def klines(symbol: str, intervalo: str, fin_ms: int | None = None, inicio_ms: int | None = None,
           limite: int = 1000) -> list[list]:
    p = {"symbol": symbol, "interval": intervalo, "limit": limite}
    if fin_ms is not None:
        p["endTime"] = fin_ms
    if inicio_ms is not None:
        p["startTime"] = inicio_ms
    return _get(f"{C.BINANCE_REST}/api/v3/klines", p)


def velas_diarias(symbol: str, desde: str) -> pd.DataFrame:
    """Velas diarias CERRADAS desde la fecha dada (YYYY-MM-DD) hasta ayer."""
    inicio = int(pd.Timestamp(desde, tz="UTC").timestamp() * 1000)
    ahora = int(time.time() * 1000)
    filas = []
    while inicio < ahora:
        lote = klines(symbol, "1d", inicio_ms=inicio, limite=1000)
        if not lote:
            break
        filas.extend(lote)
        inicio = lote[-1][0] + DIA_MS
        if len(lote) < 1000:
            break
    filas = [k for k in filas if k[6] < ahora]  # solo velas cerradas
    df = pd.DataFrame([{"fecha": pd.to_datetime(k[0], unit="ms").strftime("%Y-%m-%d"), "open": float(k[1]),
                        "high": float(k[2]), "low": float(k[3]), "close": float(k[4]), "volume": float(k[5])}
                       for k in filas])
    return df.set_index("fecha") if len(df) else df


def precios_actuales(simbolos: list[str]) -> dict[str, dict]:
    out = {}
    for s in simbolos:
        t = _get(f"{C.BINANCE_REST}/api/v3/ticker/24hr", {"symbol": s})
        out[s] = {"precio": float(t["lastPrice"]), "apertura_24h": float(t["openPrice"]),
                  "cambio_24h": float(t["priceChangePercent"]) / 100, "ts": int(t["closeTime"])}
    return out


def tbill_mensual() -> dict[str, float]:
    """Tipo medio mensual de las letras del Tesoro (decimal anual) por mes 'YYYY-MM'."""
    params = {"filter": "security_desc:eq:Treasury Bills,record_date:gte:2017-01-01",
              "fields": "record_date,avg_interest_rate_amt", "sort": "record_date", "page[size]": 1000}
    j = _get(C.TESORO_API, params)
    return {r["record_date"][:7]: float(r["avg_interest_rate_amt"]) / 100 for r in j["data"]}


async def escuchar(streams: list[str], al_recibir: Callable[[dict], Awaitable[None]],
                   al_cambiar_estado: Callable[[bool], Awaitable[None]]) -> None:
    """Conexión permanente al stream combinado de Binance, con reconexión exponencial."""
    url = f"{C.BINANCE_WS}?streams={'/'.join(streams)}"
    espera = 1
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=2 ** 20) as ws:
                espera = 1
                await al_cambiar_estado(True)
                async for msg in ws:
                    await al_recibir(json.loads(msg))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # red caída, cierre del servidor (Binance corta cada 24 h), etc.
            log.warning("WebSocket Binance desconectado: %s", e)
        await al_cambiar_estado(False)
        await asyncio.sleep(espera)
        espera = min(espera * 2, 60)

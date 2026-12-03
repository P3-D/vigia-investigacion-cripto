"""Fuente de datos sin red para pruebas: lee los CSV de data/ con la misma interfaz que app.binance."""
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"


class FuenteLocal:
    def __init__(self, hasta: str | None = None):
        self.hasta = hasta  # simula que "hoy" es el día siguiente a `hasta`

    def velas_diarias(self, symbol: str, desde: str) -> pd.DataFrame:
        s = pd.read_csv(DATA / f"spot_1d_{symbol}.csv")
        s["fecha"] = pd.to_datetime(s.openTime, unit="ms").dt.strftime("%Y-%m-%d")
        df = s.set_index("fecha")[["open", "high", "low", "close", "volume"]]
        df = df[df.index >= desde]
        return df[df.index <= self.hasta] if self.hasta else df

    def tbill_mensual(self) -> dict[str, float]:
        t = pd.read_csv(DATA / "tbill_mensual.csv")
        return {f[:7]: v / 100 for f, v in zip(t.fecha, t.tasa_pct)}

    def precios_actuales(self, simbolos):
        out = {}
        for s in simbolos:
            c = float(self.velas_diarias(s, "2017-01-01").close.iloc[-1])
            out[s] = {"precio": c, "apertura_24h": c, "cambio_24h": 0.0, "ts": 0}
        return out

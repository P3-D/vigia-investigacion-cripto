"""Exporta los datos diarios que usa la herramienta web (web/carry_data.json)."""
import json
import sys
from pathlib import Path

import pandas as pd

from carry_backtest import cargar

sys.stdout.reconfigure(encoding="utf-8")
WEB = Path(__file__).parent / "web"
WEB.mkdir(exist_ok=True)


def g6(x: float) -> float:
    return float(f"{x:.6g}")


def main(simbolos=("BTCUSDT", "ETHUSDT")) -> None:
    out = {"generado": pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M UTC"), "simbolos": {}}
    for s in simbolos:
        d = cargar(s)
        out["simbolos"][s] = {
            "fecha": [t.strftime("%Y-%m-%d") for t in d.index],
            "high": [round(x, 2) for x in d.high],
            "close": [round(x, 2) for x in d.close],
            "fu": [g6(x) for x in d.fund_usd],      # Σ tasa × precio del día (USD por unidad)
            "fr": [round(x, 8) for x in d.fund_rate],  # Σ tasas del día
            "n": [int(x) for x in d.n_eventos],
        }
    path = WEB / "carry_data.json"
    path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"{path} ({path.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main(tuple(sys.argv[1:]) or ("BTCUSDT", "ETHUSDT"))

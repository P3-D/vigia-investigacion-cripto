"""Exporta datos para el simulador web de tendencia (web/tendencia_data.json) y métricas de referencia
para la prueba de paridad JS/Python (resultados/tendencia_ref.json)."""
import json
import sys
from pathlib import Path

import pandas as pd

from tendencia_backtest import backtest, cargar, metricas, senal_conjunto, senal_cruce, senal_mom, senal_sma

sys.stdout.reconfigure(encoding="utf-8")
RAIZ = Path(__file__).parent


def main() -> None:
    tb = pd.read_csv(RAIZ / "data" / "tbill_mensual.csv")
    out = {"generado": pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M UTC"),
           "tbill": {f[:7]: round(t / 100, 6) for f, t in zip(tb.fecha, tb.tasa_pct)},
           "simbolos": {}}
    ref = []
    for s in ("BTCUSDT", "ETHUSDT"):
        d = cargar(s)
        out["simbolos"][s] = {"fecha": [t.strftime("%Y-%m-%d") for t in d.index],
                              "close": [round(x, 2) for x in d.close]}
        c = d.close.round(2)
        casos = [
            ({"tipo": "sma", "n": 200}, senal_sma(c, 200), 0, "2018-09-01"),
            ({"tipo": "sma", "n": 100, "banda": 0.02}, senal_sma(c, 100, 0.02), 1, "2018-09-01"),
            ({"tipo": "cruce", "f": 50, "s": 200}, senal_cruce(c, 50, 200), 0, "2020-01-01"),
            ({"tipo": "mom", "L": 90}, senal_mom(c, 90), 0, "2018-09-01"),
            ({"tipo": "conjunto"}, senal_conjunto(c), 0, "2018-09-01"),
        ]
        dd = d.assign(close=c)
        for regla, w, lag, ini in casos:
            w = w.shift(lag)
            m = metricas(backtest(dd, w, ini), dd.rf, w)
            ref.append({"activo": s, "regla": regla, "retraso": lag, "inicio": ini,
                        **{k: float(v) for k, v in m.items()}})
    (RAIZ / "web" / "tendencia_data.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    (RAIZ / "resultados" / "tendencia_ref.json").write_text(json.dumps(ref, indent=1), encoding="utf-8")
    print(f"web/tendencia_data.json ({(RAIZ / 'web' / 'tendencia_data.json').stat().st_size / 1024:.0f} KB), "
          f"{len(ref)} casos de referencia")


if __name__ == "__main__":
    main()

"""
Backtest de CARRY DE FUNDING delta-neutral (largo spot + corto perpetuo) con datos reales de Binance.

Modelo (resolución diaria, conservador):
  - Capital total C. Nocional N = C·L/(1+L): N en spot y C-N = N/L como garantía del corto (margen aislado).
  - Cada evento de funding: ingreso = cantidad × precio × tasa (negativo si la tasa es negativa: pagas).
  - Liquidación: se revisa con el MÁXIMO diario. Si el precio toca el nivel de liquidación del corto,
    se pierde el margen restante, no se cobra el funding de ese día y la cobertura se reabre al
    precio de liquidación pagando comisiones de entrada.
  - Rebalanceo: si el cierre se aleja más de `banda` del precio del último ajuste, se vuelve al
    apalancamiento objetivo, pagando comisiones sobre lo operado en ambas patas.
  - Modo "filtro": solo se mantiene la posición si el funding medio de los últimos `lookback` días
    (anualizado) supera `umbral_entrada`; se sale si cae por debajo de `umbral_salida`.
    La decisión usa solo datos hasta el cierre del día (sin mirar al futuro) y se ejecuta a ese cierre.
  - Limitaciones: no se modela el basis (prima perp vs spot) al entrar/salir, ni el rendimiento de la
    garantía en USDT, ni el riesgo de contraparte del exchange.

Uso:
    .venv/Scripts/python.exe carry_backtest.py
    .venv/Scripts/python.exe carry_backtest.py --apalancamiento 2 --modo filtro --lookback 14
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

RAIZ = Path(__file__).parent
DATA = RAIZ / "data"
RES = RAIZ / "resultados"
EVENTOS_POR_ANIO = 3 * 365  # funding cada 8h


@dataclass
class Params:
    capital: float = 10_000.0
    apalancamiento: float = 3.0      # del corto en perpetuo (margen aislado)
    fee_spot: float = 0.0010         # 0.10% taker spot (0.075% pagando con BNB)
    fee_perp: float = 0.0005         # 0.05% taker USDⓈ-M
    slippage: float = 0.0002         # por pata y por operación
    mmr: float = 0.004               # margen de mantenimiento (tramo 1 BTC/ETH)
    banda: float = 0.10              # rebalancear si el precio se mueve ±10% desde el último ajuste
    modo: str = "siempre"            # "siempre" | "filtro"
    lookback: int = 7                # días para el promedio de funding (modo filtro)
    umbral_entrada: float = 0.05     # funding anualizado para entrar (modo filtro)
    umbral_salida: float = 0.0       # funding anualizado para salir (modo filtro)
    rend_caja: float = 0.0           # rendimiento anual del capital cuando estás fuera
    inicio: str | None = None
    fin: str | None = None


# ----------------------------------------------------------------------------
# Datos
# ----------------------------------------------------------------------------
def cargar(symbol: str) -> pd.DataFrame:
    """Una fila por día UTC: OHLC spot, funding sumado del día y basis perp/spot."""
    f = pd.read_csv(DATA / f"funding_{symbol}.csv")
    s = pd.read_csv(DATA / f"spot_1d_{symbol}.csv")
    p = pd.read_csv(DATA / f"perp_1d_{symbol}.csv")

    s["fecha"] = pd.to_datetime(s.openTime, unit="ms").dt.normalize()
    p["fecha"] = pd.to_datetime(p.openTime, unit="ms").dt.normalize()
    f["fecha"] = pd.to_datetime(f.fundingTime, unit="ms").dt.normalize()

    s = s.set_index("fecha")[["open", "high", "low", "close"]]
    f = f.merge(s[["close"]], left_on="fecha", right_index=True, how="left")
    # markPrice solo existe desde oct-2023: antes se aproxima con el cierre spot del día
    f["precio"] = f.markPrice.fillna(f.close)
    f["fund_usd"] = f.fundingRate * f.precio
    f["negativo"] = f.fundingRate < 0
    fd = f.groupby("fecha").agg(fund_rate=("fundingRate", "sum"),
                                fund_usd=("fund_usd", "sum"),
                                n_eventos=("fundingRate", "size"))

    d = s.join(fd, how="inner")
    d["basis"] = p.set_index("fecha")["close"].reindex(d.index) / d.close - 1
    return d


# ----------------------------------------------------------------------------
# Simulación
# ----------------------------------------------------------------------------
def simular(d: pd.DataFrame, prm: Params) -> dict:
    if prm.inicio:
        d = d[d.index >= pd.Timestamp(prm.inicio)]
    if prm.fin:
        d = d[d.index <= pd.Timestamp(prm.fin)]

    L = prm.apalancamiento
    coste_lado = prm.fee_spot + prm.fee_perp + 2 * prm.slippage
    senal = d.fund_rate.rolling(prm.lookback, min_periods=prm.lookback).mean() * 365

    caja, qty, colat, ps = prm.capital, 0.0, 0.0, 0.0
    en_pos = False
    cont = dict(liquidaciones=0, rebalanceos=0, entradas=0, salidas=0,
                costes=0.0, funding_cobrado=0.0, funding_pagado=0.0, dias_dentro=0)
    eq = np.empty(len(d))
    eventos = []

    def entrar(E: float, P: float):
        nonlocal qty, colat, ps
        coste = E * L / (1 + L) * coste_lado
        E -= coste
        N = E * L / (1 + L)
        qty, colat, ps = N / P, N / L, P
        cont["costes"] += coste

    for i, (fecha, r) in enumerate(d.iterrows()):
        if en_pos:
            cont["dias_dentro"] += 1
            p_liq = (colat + qty * ps) / (qty * (1 + prm.mmr))
            if r.high >= p_liq:
                # Corto liquidado: el exchange se queda con el margen restante (mmr). Se asume que se
                # reabre la cobertura al precio de liquidación (bot reactivo), sin exposición direccional.
                cont["liquidaciones"] += 1
                eventos.append((fecha, "LIQUIDACIÓN", p_liq))
                caja = qty * p_liq  # = equity total previa − margen de mantenimiento perdido
                qty = colat = ps = 0.0
                en_pos = False
                entrar(caja, p_liq)
                en_pos = True
            else:
                ingreso = qty * r.fund_usd
                colat += ingreso
                cont["funding_cobrado" if ingreso >= 0 else "funding_pagado"] += ingreso
                if abs(r.close / ps - 1) > prm.banda:
                    E = colat + qty * ps
                    q_obj = E * L / (1 + L) / r.close
                    coste = abs(q_obj - qty) * r.close * coste_lado
                    cont["costes"] += coste
                    cont["rebalanceos"] += 1
                    E -= coste
                    N = E * L / (1 + L)
                    qty, colat, ps = N / r.close, N / L, r.close
        else:
            caja *= 1 + prm.rend_caja / 365

        # Decisión al cierre (solo con información disponible hasta hoy)
        if prm.modo == "siempre":
            quiero = True
        else:
            s_hoy = senal.iloc[i]
            if np.isnan(s_hoy):
                quiero = False
            elif en_pos:
                quiero = s_hoy >= prm.umbral_salida
            else:
                quiero = s_hoy > prm.umbral_entrada

        if en_pos and not quiero:
            coste = qty * r.close * coste_lado
            cont["costes"] += coste
            caja = colat + qty * ps - coste
            qty = colat = ps = 0.0
            en_pos = False
            cont["salidas"] += 1
            eventos.append((fecha, "salida", r.close))
        elif not en_pos and quiero:
            entrar(caja, r.close)
            caja = 0.0
            en_pos = True
            cont["entradas"] += 1
            eventos.append((fecha, "entrada", r.close))

        eq[i] = colat + qty * ps if en_pos else caja

    curva = pd.Series(eq, index=d.index, name="equity")
    return {"curva": curva, "metricas": metricas(curva, cont, prm), "eventos": eventos}


def metricas(curva: pd.Series, cont: dict, prm: Params) -> dict:
    dias = (curva.index[-1] - curva.index[0]).days or 1
    total = curva.iloc[-1] / prm.capital - 1
    cagr = (curva.iloc[-1] / prm.capital) ** (365 / dias) - 1
    dd = (curva / curva.cummax() - 1).min()
    ret_d = curva.pct_change().dropna()
    vol = ret_d.std() * np.sqrt(365)
    return {
        "desde": curva.index[0].date().isoformat(), "hasta": curva.index[-1].date().isoformat(),
        "capital_final": round(curva.iloc[-1], 2), "retorno_total": total, "cagr": cagr,
        "max_drawdown": dd, "volatilidad_anual": vol,
        "pct_tiempo_dentro": cont["dias_dentro"] / len(curva),
        **{k: v for k, v in cont.items() if k != "dias_dentro"},
    }


def retornos_anuales(curva: pd.Series) -> pd.Series:
    fin_anio = curva.groupby(curva.index.year).last()
    base = fin_anio.shift(1)
    base.iloc[0] = curva.iloc[0]
    return fin_anio / base - 1


# ----------------------------------------------------------------------------
# Estadísticas descriptivas del funding (sin estrategia)
# ----------------------------------------------------------------------------
def racha_max(mask: pd.Series) -> int:
    grupos = (mask != mask.shift()).cumsum()
    return int(mask.groupby(grupos).sum().max()) if mask.any() else 0


def stats_funding(symbol: str) -> pd.DataFrame:
    f = pd.read_csv(DATA / f"funding_{symbol}.csv")
    f["t"] = pd.to_datetime(f.fundingTime, unit="ms")
    d = cargar(symbol)
    filas = {}
    for anio, g in f.groupby(f.t.dt.year):
        b = d.basis[d.index.year == anio].dropna()
        filas[anio] = {
            "funding_anualizado": g.fundingRate.mean() * EVENTOS_POR_ANIO,
            "mediana_anualizada": g.fundingRate.median() * EVENTOS_POR_ANIO,
            "pct_eventos_negativos": (g.fundingRate < 0).mean(),
            "pct_en_0.01%_base": np.isclose(g.fundingRate, 0.0001).mean(),
            "racha_neg_max_dias": racha_max(g.fundingRate < 0) / 3,
            "basis_medio": b.mean(),
            "basis_p5": b.quantile(0.05),
            "basis_p95": b.quantile(0.95),
        }
    return pd.DataFrame(filas).T


def funding_reciente(symbol: str) -> dict:
    f = pd.read_csv(DATA / f"funding_{symbol}.csv")
    out = {}
    for n in (30, 90, 180, 365):
        out[f"ultimos_{n}d"] = f.fundingRate.tail(n * 3).mean() * EVENTOS_POR_ANIO
    return out


# ----------------------------------------------------------------------------
# Informe
# ----------------------------------------------------------------------------
def pct(x, dec=1):
    return "—" if pd.isna(x) else f"{x * 100:.{dec}f}%"


def tabla_metricas(res: dict[str, dict]) -> pd.DataFrame:
    filas = {}
    for nombre, r in res.items():
        m = r["metricas"]
        filas[nombre] = {
            "CAGR": pct(m["cagr"]), "Retorno total": pct(m["retorno_total"], 0),
            "Max DD": pct(m["max_drawdown"]), "Vol anual": pct(m["volatilidad_anual"]),
            "% dentro": pct(m["pct_tiempo_dentro"], 0), "Liquid.": m["liquidaciones"],
            "Rebal.": m["rebalanceos"], "Entr.": m["entradas"],
            "Costes $": round(m["costes"]), "Funding pagado $": round(m["funding_pagado"]),
        }
    return pd.DataFrame(filas).T


def graficos(curvas: dict[str, pd.Series], datos: dict[str, pd.DataFrame]) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    RES.mkdir(exist_ok=True)
    fig, ax = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    for nombre, c in curvas.items():
        ax[0].plot(c.index, c.values, label=nombre, lw=1.4)
    ax[0].set_title("Equity del carry de funding (capital inicial 10.000 USD)")
    ax[0].legend()
    ax[0].grid(alpha=0.3)
    for sym, d in datos.items():
        ax[1].plot(d.index, d.fund_rate.rolling(30).mean() * 365 * 100, label=f"{sym} (30d)", lw=1.1)
    ax[1].axhline(10.95, color="gray", ls="--", lw=1, label="Base Binance 0.01%/8h ≈ 10.95%")
    ax[1].axhline(0, color="black", lw=0.8)
    ax[1].set_title("Funding anualizado, media móvil 30 días (%)")
    ax[1].legend()
    ax[1].grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(RES / "carry_equity_funding.png", dpi=130)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k, v in asdict(Params()).items():
        ap.add_argument(f"--{k}", type=type(v) if v is not None else str, default=v)
    ap.add_argument("--simbolos", nargs="+", default=["BTCUSDT", "ETHUSDT"])
    args = vars(ap.parse_args())
    simbolos = args.pop("simbolos")
    base = Params(**args)
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 20)

    datos = {s: cargar(s) for s in simbolos}

    print("=" * 100)
    print("1) EL FUNDING EN BRUTO (sin estrategia, sin costes)")
    print("=" * 100)
    for s in simbolos:
        st = stats_funding(s)
        fmt = st.copy()
        for c in fmt.columns:
            fmt[c] = st[c].map(lambda x: f"{x:.1f}" if c == "racha_neg_max_dias"
                               else pct(x, 3 if c.startswith("basis") else 1))
        print(f"\n{s}")
        print(fmt.to_string())
        print("  Reciente:", {k: pct(v) for k, v in funding_reciente(s).items()})

    print("\n" + "=" * 100)
    print("2) ESTRATEGIA (parámetros: " + ", ".join(f"{k}={v}" for k, v in asdict(base).items()
                                              if v is not None) + ")")
    print("=" * 100)
    res, curvas = {}, {}
    for s in simbolos:
        for modo in ("siempre", "filtro"):
            prm = replace(base, modo=modo)
            r = simular(datos[s], prm)
            res[f"{s} {modo}"] = r
            curvas[f"{s} {modo}"] = r["curva"]
    print(tabla_metricas(res).to_string())
    for k, r in res.items():
        liqs = [f"{f.date()} @ {p:,.0f}" for f, t, p in r["eventos"] if t == "LIQUIDACIÓN"]
        if liqs:
            print(f"  Liquidaciones {k}: {', '.join(liqs)}")

    print("\nRetorno por año calendario (sobre el capital total):")
    anual = pd.DataFrame({k: retornos_anuales(r["curva"]) for k, r in res.items()})
    print(anual.map(pct).to_string())

    print("\n" + "=" * 100)
    print("3) SENSIBILIDAD AL APALANCAMIENTO DEL CORTO (modo siempre)")
    print("=" * 100)
    sens = {}
    for s in simbolos:
        for L in (1, 2, 3, 5, 10):
            sens[f"{s} {L}x"] = simular(datos[s], replace(base, modo="siempre", apalancamiento=L))
    print(tabla_metricas(sens).to_string())

    print("\n" + "=" * 100)
    print("4) ROBUSTEZ DEL FILTRO (lookback × umbral de entrada) — CAGR / Max DD")
    print("=" * 100)
    for s in simbolos:
        grid = {}
        for lb in (3, 7, 14, 30):
            fila = {}
            for ue in (0.0, 0.05, 0.10, 0.15):
                m = simular(datos[s], replace(base, modo="filtro", lookback=lb, umbral_entrada=ue))["metricas"]
                fila[f"entrar>{ue:.0%}"] = f"{pct(m['cagr'])} / {pct(m['max_drawdown'])}"
            grid[f"lookback {lb}d"] = fila
        print(f"\n{s}")
        print(pd.DataFrame(grid).T.to_string())

    graficos(curvas, datos)
    RES.mkdir(exist_ok=True)
    resumen = {k: r["metricas"] for k, r in res.items()}
    (RES / "carry_resumen.json").write_text(json.dumps(resumen, indent=2, default=float), encoding="utf-8")
    print(f"\nGráfico: {RES / 'carry_equity_funding.png'}")
    print(f"Resumen: {RES / 'carry_resumen.json'}")


if __name__ == "__main__":
    main()

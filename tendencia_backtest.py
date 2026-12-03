"""
Backtest de SEGUIMIENTO DE TENDENCIA en diario (BTC y ETH spot, Binance desde 2017).

Reglas (solo largo o en caja, sin apalancamiento ni cortos):
  - sma:     comprado si el cierre > media simple de n días
  - cruce:   comprado si media rápida > media lenta
  - mom:     comprado si el retorno de los últimos L días > 0
  - conjunto: exposición = fracción de 20 señales (12 medias + 8 momentum) que están compradas.
              No elige parámetro: evita el sesgo de quedarse con "el que mejor salió".

Ejecución: la señal se calcula con el cierre del día t y se opera a ese cierre (en cripto 24/7 el cierre
de t es la apertura de t+1). El rendimiento del día t+1 usa la posición decidida en t: sin mirar al futuro.
Costes: comisión + deslizamiento por cada cambio de posición. La caja rinde el tipo de las letras del
Tesoro de EE. UU. de ese mes.

Uso:
    .venv/Scripts/python.exe tendencia_backtest.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

RAIZ = Path(__file__).parent
DATA = RAIZ / "data"
RES = RAIZ / "resultados"
RES.mkdir(exist_ok=True)

COSTE = 0.0015          # 0.10% comisión spot taker + 0.05% deslizamiento, por cada cambio de posición
INICIO_EVAL = "2018-09-01"  # todas las reglas ya tienen datos (la más larga necesita 365 días)
CORTE_OOS = "2022-07-01"    # dentro de muestra: 2018-09 → 2022-06 · fuera de muestra: 2022-07 → hoy

N_SMA = [20, 30, 50, 75, 100, 125, 150, 175, 200, 225, 250, 300]
L_MOM = [20, 30, 60, 90, 120, 180, 250, 365]
CRUCES = [(f, s) for f in (10, 20, 30, 50) for s in (50, 100, 150, 200, 250) if f < s]


# ----------------------------------------------------------------------------
# Datos
# ----------------------------------------------------------------------------
def cargar(symbol: str) -> pd.DataFrame:
    s = pd.read_csv(DATA / f"spot_1d_{symbol}.csv")
    s["fecha"] = pd.to_datetime(s.openTime, unit="ms").dt.normalize()
    d = s.set_index("fecha")[["close"]]
    tb = pd.read_csv(DATA / "tbill_mensual.csv")
    mes = pd.to_datetime(tb.fecha).dt.to_period("M")
    tasa = pd.Series(tb.tasa_pct.values / 100, index=mes)
    d["rf"] = d.index.to_period("M").map(tasa).astype(float)
    d["rf"] = d["rf"].ffill().bfill() / 365  # rendimiento diario de la caja
    return d


# ----------------------------------------------------------------------------
# Señales (1 = comprado, 0 = en caja). NaN mientras no hay historia suficiente.
# ----------------------------------------------------------------------------
def senal_sma(c: pd.Series, n: int, banda: float = 0.0) -> pd.Series:
    """Con banda > 0: entra si cierre > media·(1+banda) y sale si cierre < media·(1−banda)."""
    m = c.rolling(n).mean()
    if banda == 0:
        return (c > m).astype(float).where(m.notna())
    cv, mv = c.values, m.values
    w = np.full(len(cv), np.nan)
    pos = 0.0
    for i in range(len(cv)):
        if np.isnan(mv[i]):
            continue
        if pos == 0 and cv[i] > mv[i] * (1 + banda):
            pos = 1.0
        elif pos == 1 and cv[i] < mv[i] * (1 - banda):
            pos = 0.0
        w[i] = pos
    return pd.Series(w, index=c.index)


def senal_cruce(c: pd.Series, f: int, s: int) -> pd.Series:
    mf, ms = c.rolling(f).mean(), c.rolling(s).mean()
    return (mf > ms).astype(float).where(ms.notna())


def senal_mom(c: pd.Series, L: int) -> pd.Series:
    r = c / c.shift(L) - 1
    return (r > 0).astype(float).where(r.notna())


def senal_conjunto(c: pd.Series) -> pd.Series:
    sen = [senal_sma(c, n) for n in N_SMA] + [senal_mom(c, L) for L in L_MOM]
    return pd.concat(sen, axis=1).mean(axis=1, skipna=False)


# ----------------------------------------------------------------------------
# Motor
# ----------------------------------------------------------------------------
def backtest(d: pd.DataFrame, w: pd.Series, inicio=INICIO_EVAL, fin=None, coste=COSTE) -> pd.Series:
    """Devuelve la serie de rendimientos diarios netos de la estrategia en [inicio, fin]."""
    ret = d.close.pct_change()
    sl = slice(inicio, fin)
    w = w.loc[sl].fillna(0).values
    ret = ret.loc[sl].values
    rf = d.rf.loc[sl].values
    w_prev = np.concatenate([[0.0], w[:-1]])        # posición mantenida durante el día
    giro = np.abs(np.diff(np.concatenate([[0.0], w])))  # cambio decidido al cierre de cada día
    r = w_prev * ret + (1 - w_prev) * rf - coste * giro
    r[0] = -coste * giro[0]  # primer día: solo se entra
    return pd.Series(r, index=d.loc[sl].index)


def metricas(r: pd.Series, rf: pd.Series, w: pd.Series | None = None) -> dict:
    eq = (1 + r).cumprod()
    anios = len(r) / 365
    cagr = eq.iloc[-1] ** (1 / anios) - 1
    exc = r - rf.reindex(r.index)
    sharpe = exc.mean() / exc.std() * np.sqrt(365) if exc.std() > 0 else np.nan
    dd = (eq / eq.cummax() - 1).min()
    out = {"cagr": cagr, "vol": r.std() * np.sqrt(365), "sharpe": sharpe, "max_dd": dd,
           "calmar": cagr / abs(dd) if dd < 0 else np.nan}
    if w is not None:
        ww = w.reindex(r.index).fillna(0)
        out["exposicion"] = ww.mean()
        out["giro_anio"] = ww.diff().abs().sum() / anios  # nº de posiciones completas operadas al año
    return out


def fmt(m: dict) -> dict:
    p = lambda x: f"{x * 100:.1f}%"
    o = {"CAGR": p(m["cagr"]), "Sharpe": f"{m['sharpe']:.2f}", "Max DD": p(m["max_dd"]),
         "Calmar": f"{m['calmar']:.2f}", "Vol": p(m["vol"])}
    if "exposicion" in m:
        o["Exposición"] = p(m["exposicion"])
        o["Giro/año"] = f"{m['giro_anio']:.1f}"
    return o


def familia(c: pd.Series) -> dict[str, pd.Series]:
    out = {f"sma {n}": senal_sma(c, n) for n in N_SMA}
    out |= {f"cruce {f}/{s}": senal_cruce(c, f, s) for f, s in CRUCES}
    out |= {f"mom {L}": senal_mom(c, L) for L in L_MOM}
    return out


# ----------------------------------------------------------------------------
# Prueba contra el azar: misma estrategia, pero con el calendario de posiciones desplazado.
# Conserva exposición, número de operaciones y duración de cada tramo; rompe la relación con el precio.
# ----------------------------------------------------------------------------
def prueba_azar(d, w, n=1000, semilla=7, inicio=INICIO_EVAL):
    rng = np.random.default_rng(semilla)
    w_eval = w.loc[inicio:].fillna(0)
    real = metricas(backtest(d, w, inicio), d.rf)["sharpe"]
    N = len(w_eval)
    sims = []
    for _ in range(n):
        k = int(rng.integers(60, N - 60))
        ws = pd.Series(np.roll(w_eval.values, k), index=w_eval.index)
        sims.append(metricas(backtest(d, ws, inicio), d.rf)["sharpe"])
    sims = np.array(sims)
    return real, float(np.mean(sims >= real)), float(np.median(sims))


# ----------------------------------------------------------------------------
def main() -> None:
    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_rows", 100)
    simbolos = ["BTCUSDT", "ETHUSDT"]
    datos = {s: cargar(s) for s in simbolos}
    resumen = {}

    for s in simbolos:
        d = datos[s]
        c = d.close
        bh = backtest(d, pd.Series(1.0, index=d.index))
        m_bh = metricas(bh, d.rf)
        caja = metricas(d.rf.loc[INICIO_EVAL:], d.rf)
        fam = familia(c)
        filas = {"COMPRAR Y MANTENER": fmt(m_bh) | {"Exposición": "100.0%", "Giro/año": "0.0"}}
        ms = {}
        for nombre, w in fam.items():
            ms[nombre] = metricas(backtest(d, w), d.rf, w)
            filas[nombre] = fmt(ms[nombre])
        wc = senal_conjunto(c)
        ms["CONJUNTO"] = metricas(backtest(d, wc), d.rf, wc)
        filas["CONJUNTO (20 señales)"] = fmt(ms["CONJUNTO"])

        print("=" * 110)
        print(f"{s}  ·  evaluación {INICIO_EVAL} → {c.index[-1].date()}  ·  coste {COSTE:.2%} por cambio  ·  "
              f"caja = letras del Tesoro (CAGR caja {caja['cagr']:.1%})")
        print("=" * 110)
        print(pd.DataFrame(filas).T.to_string())

        reglas = [k for k in ms if k != "CONJUNTO"]
        sh = np.array([ms[k]["sharpe"] for k in reglas])
        dd = np.array([ms[k]["max_dd"] for k in reglas])
        cg = np.array([ms[k]["cagr"] for k in reglas])
        print(f"\nRobustez ({len(reglas)} reglas): Sharpe > comprar y mantener en {np.mean(sh > m_bh['sharpe']):.0%} · "
              f"caída máx. menor en {np.mean(dd > m_bh['max_dd']):.0%} · CAGR mayor en {np.mean(cg > m_bh['cagr']):.0%}")
        print(f"  Mediana de las reglas: CAGR {np.median(cg):.1%}, Sharpe {np.median(sh):.2f}, Max DD {np.median(dd):.1%}  "
              f"(comprar y mantener: {m_bh['cagr']:.1%}, {m_bh['sharpe']:.2f}, {m_bh['max_dd']:.1%})")

        # Fuera de muestra: elegir la mejor regla por Sharpe en 2018-09→2022-06 y ver qué hace después
        print(f"\nFuera de muestra (elegir con datos hasta {CORTE_OOS}, evaluar después):")
        fin_is = (pd.Timestamp(CORTE_OOS) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        is_sh = {k: metricas(backtest(d, w, INICIO_EVAL, fin_is), d.rf)["sharpe"] for k, w in fam.items()}
        oos = {k: metricas(backtest(d, w, CORTE_OOS), d.rf, w) for k, w in fam.items()}
        mejor = max(is_sh, key=is_sh.get)
        oos_bh = metricas(backtest(d, pd.Series(1.0, index=d.index), CORTE_OOS), d.rf)
        oos_conj = metricas(backtest(d, wc, CORTE_OOS), d.rf, wc)
        rank = pd.Series(is_sh).rank().corr(pd.Series({k: v["sharpe"] for k, v in oos.items()}).rank())
        tabla_oos = {
            f"Mejor dentro de muestra ({mejor})": fmt(oos[mejor]),
            "Mediana de las 40 reglas": {"CAGR": f"{np.median([v['cagr'] for v in oos.values()]):.1%}",
                                         "Sharpe": f"{np.median([v['sharpe'] for v in oos.values()]):.2f}",
                                         "Max DD": f"{np.median([v['max_dd'] for v in oos.values()]):.1%}"},
            "CONJUNTO": fmt(oos_conj),
            "COMPRAR Y MANTENER": fmt(oos_bh),
        }
        print(pd.DataFrame(tabla_oos).T.fillna("").to_string())
        print(f"  Correlación de rangos Sharpe dentro vs fuera de muestra: {rank:.2f} "
              "(cerca de 0 = el ranking de parámetros no se mantiene)")

        # Prueba contra el azar
        print("\nPrueba contra el azar (1000 calendarios desplazados, misma exposición y nº de operaciones):")
        for nombre, w in [("sma 200", fam["sma 200"]), ("cruce 50/200", fam["cruce 50/200"]),
                          ("mom 90", fam["mom 90"]), ("CONJUNTO", wc)]:
            real, pval, med = prueba_azar(d, w)
            print(f"  {nombre:14s} Sharpe real {real:.2f} · mediana azar {med:.2f} · p = {pval:.3f}")

        # Sensibilidad: banda de tolerancia y retraso de ejecución
        print("\nSensibilidad (Sharpe / Max DD / giro al año):")
        filas_s = {}
        for nombre, fn in [("sma 100", lambda b: senal_sma(c, 100, b)), ("sma 200", lambda b: senal_sma(c, 200, b))]:
            for b in (0.0, 0.02, 0.05):
                fila = {}
                for lag in (0, 1):
                    w = fn(b).shift(lag)
                    m = metricas(backtest(d, w), d.rf, w)
                    fila[f"retraso {lag}d"] = f"{m['sharpe']:.2f} / {m['max_dd']:.0%} / {m['giro_anio']:.1f}"
                filas_s[f"{nombre} banda {b:.0%}"] = fila
        for lag in (0, 1):
            w = wc.shift(lag)
            m = metricas(backtest(d, w), d.rf, w)
            filas_s.setdefault("CONJUNTO", {})[f"retraso {lag}d"] = f"{m['sharpe']:.2f} / {m['max_dd']:.0%} / {m['giro_anio']:.1f}"
        print(pd.DataFrame(filas_s).T.to_string())

        # Año por año
        r_bh, r_200, r_c = bh, backtest(d, fam["sma 200"]), backtest(d, wc)
        anual = pd.DataFrame({
            "Comprar y mantener": (1 + r_bh).groupby(r_bh.index.year).prod() - 1,
            "SMA 200": (1 + r_200).groupby(r_200.index.year).prod() - 1,
            "Conjunto": (1 + r_c).groupby(r_c.index.year).prod() - 1,
        })
        print("\nAño por año:")
        print(anual.map(lambda x: f"{x:.1%}").to_string())

        resumen[s] = {"bh": m_bh, "reglas": ms, "anual": anual.to_dict()}

    # Cartera 50/50 BTC+ETH (rebalanceo diario implícito)
    print("\n" + "=" * 110)
    print("CARTERA 50 % BTC + 50 % ETH")
    print("=" * 110)
    db, de = datos["BTCUSDT"], datos["ETHUSDT"]
    bh_p = 0.5 * backtest(db, pd.Series(1.0, index=db.index)) + 0.5 * backtest(de, pd.Series(1.0, index=de.index))
    wb, we = senal_conjunto(db.close), senal_conjunto(de.close)
    c_p = 0.5 * backtest(db, wb) + 0.5 * backtest(de, we)
    s_p = 0.5 * backtest(db, senal_sma(db.close, 200)) + 0.5 * backtest(de, senal_sma(de.close, 200))
    print(pd.DataFrame({"Comprar y mantener": fmt(metricas(bh_p, db.rf)),
                        "SMA 200": fmt(metricas(s_p, db.rf)),
                        "Conjunto": fmt(metricas(c_p, db.rf))}).T.to_string())

    graficos(datos)
    (RES / "tendencia_resumen.json").write_text(json.dumps(resumen, indent=1, default=str), encoding="utf-8")


def graficos(datos):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(3, 2, figsize=(13, 10), gridspec_kw={"height_ratios": [2.2, 1, 1.3]})
    for j, (s, d) in enumerate(datos.items()):
        c = d.close
        fam = familia(c)
        curvas = {"Comprar y mantener": backtest(d, pd.Series(1.0, index=d.index)),
                  "SMA 200": backtest(d, fam["sma 200"]),
                  "Conjunto": backtest(d, senal_conjunto(c))}
        for nombre, r in curvas.items():
            eq = 10_000 * (1 + r).cumprod()
            ax[0, j].plot(eq.index, eq.values, lw=1.3, label=nombre)
            ax[1, j].plot(eq.index, (eq / eq.cummax() - 1) * 100, lw=1, label=nombre)
        ax[0, j].set_yscale("log")
        ax[0, j].set_title(f"{s}: capital (escala log, 10.000 USD)")
        ax[0, j].legend()
        ax[1, j].set_title("Caída desde máximos (%)")
        for a in ax[:2, j]:
            a.grid(alpha=0.3)
        bh = metricas(curvas["Comprar y mantener"], d.rf)["sharpe"]
        sh = [metricas(backtest(d, fam[f"sma {n}"]), d.rf)["sharpe"] for n in N_SMA]
        ax[2, j].bar([str(n) for n in N_SMA], sh, color="#2a78d6")
        ax[2, j].axhline(bh, color="#eb6834", lw=1.5, ls="--", label=f"Comprar y mantener ({bh:.2f})")
        ax[2, j].set_title("Sharpe de 'precio > SMA n' según n")
        ax[2, j].legend()
        ax[2, j].grid(alpha=0.3, axis="y")
    fig.tight_layout()
    fig.savefig(RES / "tendencia.png", dpi=120)
    plt.close(fig)
    print(f"\nGráfico: {RES / 'tendencia.png'}")


if __name__ == "__main__":
    main()

"""
Evaluación común de hipótesis de contexto: misma simulación, mismas métricas, mismos criterios
registrados y mismo informe HTML para todas las fases.

  datos[símbolo] = {"ret": rendimientos diarios, "obj": {"base": objetivo, "H…": objetivo modificado}}
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import numpy as np
import pandas as pd

from .pruebas import bootstrap_mejora, holm, metricas, simular

SIMBOLOS = ("BTCUSDT", "ETHUSDT")
EJECUCIONES = Path(__file__).resolve().parent.parent / "hipotesis" / "ejecuciones.jsonl"


def evaluar(datos: dict, reg: dict) -> dict:
    coste, umbral = reg["comun"]["coste"], reg["comun"]["umbral"]
    periodos = {k: (pd.Timestamp(a), pd.Timestamp(b)) for k, (a, b) in reg["periodos"].items()}
    res = {"generado": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "registro": reg, "hipotesis": {}}
    for h in reg["hipotesis"]:
        # ventana: días en que el indicador existe para los dos activos
        primeros = [datos[s]["obj"][h].first_valid_index() for s in SIMBOLOS]
        if any(p is None for p in primeros):  # sin datos todavía: cuenta en Holm con p = 1
            res["hipotesis"][h] = {"nombre": reg["hipotesis"][h]["nombre"], "inicio": None,
                                   "desarrollo": {}, "reservado": {}}
            continue
        inicio = max(primeros) + pd.Timedelta(days=1)
        r_base, r_new, activo = {}, {}, {}
        for s in SIMBOLOS:
            d = datos[s]
            nuevo = d["obj"][h].fillna(d["obj"]["base"])  # antes de existir el indicador = base
            r_base[s] = simular(d["obj"]["base"], d["ret"], coste, umbral).loc[inicio:]
            r_new[s] = simular(nuevo, d["ret"], coste, umbral).loc[inicio:]
            activo[s] = ((d["obj"][h] - d["obj"]["base"]).abs() > 1e-9).loc[inicio:]
        r_base["cartera"] = (r_base["BTCUSDT"] + r_base["ETHUSDT"]) / 2
        r_new["cartera"] = (r_new["BTCUSDT"] + r_new["ETHUSDT"]) / 2
        filas = {}
        for p, (a, b) in periodos.items():
            filas[p] = {}
            for k in (*SIMBOLOS, "cartera"):
                rb, rn = r_base[k].loc[a:b].dropna(), r_new[k].loc[a:b].dropna()
                if len(rb) < 60:
                    filas[p][k] = None
                    continue
                act = np.mean([activo[s].loc[a:b].mean() for s in SIMBOLOS]) if k == "cartera" \
                    else activo[k].loc[a:b].mean()
                filas[p][k] = {"base": metricas(rb), "nuevo": metricas(rn), **bootstrap_mejora(rb, rn),
                               "dias_distinto": float(act), "desde": str(rb.index[0].date()),
                               "hasta": str(rb.index[-1].date())}
        res["hipotesis"][h] = {"nombre": reg["hipotesis"][h]["nombre"], "inicio": str(inicio.date()), **filas}

    # decisión con los criterios registrados (periodo reservado); Holm dentro de la familia de la fase
    ps = {h: (v["reservado"].get("cartera") or {"p": 1.0})["p"] for h, v in res["hipotesis"].items()}
    sig = holm(ps)
    for h, v in res["hipotesis"].items():
        rv, dv = v["reservado"], v["desarrollo"]
        c = rv.get("cartera")
        if c is None:
            v["criterios"], v["decision"] = {}, "SIN DATOS SUFICIENTES"
            continue
        signos = [rv[s]["mejora_ratio"] for s in SIMBOLOS] + \
                 ([dv["cartera"]["mejora_ratio"]] if dv and dv.get("cartera") else [])
        crit = {"C1": c["mejora_ratio_pct"] >= 0.10,
                "C2": bool(sig[h]),
                "C3": c["nuevo"]["sharpe"] - c["base"]["sharpe"] >= -0.05,
                "C4": all(x > 0 for x in signos)}
        v["criterios"] = crit
        v["decision"] = "SE QUEDA (pasa a retador en papel)" if all(crit.values()) else "DESCARTADA"
    return res


def pct(x, d=1):
    return "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x * 100:.{d}f} %"


def html(res: dict, titulo: str, intro: str) -> str:
    reg = res["registro"]
    bloques = []
    for h, v in res["hipotesis"].items():
        filas = []
        for p in ("desarrollo", "reservado"):
            for k in (*SIMBOLOS, "cartera"):
                x = v[p].get(k) if v[p] else None
                if not x:
                    continue
                b, n = x["base"], x["nuevo"]
                filas.append(
                    f"<tr class='{'res' if p == 'reservado' else ''}'><td>{p}</td><td>{k}</td><td>{x['desde']} → {x['hasta']}</td>"
                    f"<td>{pct(x['dias_distinto'], 0)}</td><td>{b['sharpe']:.2f} → {n['sharpe']:.2f}</td>"
                    f"<td>{b['ratio_cvar']:.1f} → {n['ratio_cvar']:.1f}</td><td>{pct(x['mejora_ratio_pct'])}</td>"
                    f"<td>{x['p']:.3f}</td><td>{pct(b['maxdd'])} → {pct(n['maxdd'])}</td>"
                    f"<td>{pct(b['cagr'])} → {pct(n['cagr'])}</td></tr>")
        crit = " ".join(f"<span class='{'ok' if ok else 'no'}'>{c} {'✓' if ok else '✗'}</span>"
                        for c, ok in v["criterios"].items())
        info = reg["hipotesis"][h]
        nota = f"<p class='nota'>{escape(info['nota'])}</p>" if info.get("nota") else ""
        bloques.append(f"""
<section><h2>{h} · {escape(v['nombre'])} <em class="{'si' if v['decision'].startswith('SE') else 'des'}">{v['decision']}</em></h2>
<p>{escape(info['idea'])}. <b>Indicador:</b> {escape(info.get('indicador') or info.get('regla'))}.</p>{nota}
<p class="crit">{crit}</p>
<table><tr><th>Periodo</th><th>Activo</th><th>Días</th><th>Días con cambio</th><th>Sharpe</th>
<th>Ratio ret./CVaR</th><th>Mejora ratio</th><th>p</th><th>Caída máx.</th><th>CAGR</th></tr>{''.join(filas)}</table></section>""")
    crits = "".join(f"<li><b>{k}</b>: {escape(t)}</li>" for k, t in reg["criterios_para_quedarse"].items())
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>{escape(titulo)}</title>
<style>
body{{font:14px/1.5 system-ui,Segoe UI,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#1d2433;background:#fafbfc}}
h1{{font-size:1.5rem;margin-bottom:.2rem}} h2{{font-size:1.1rem;margin:0 0 .4rem}} section{{background:#fff;border:1px solid #e3e7ee;border-radius:10px;padding:1rem 1.2rem;margin:1rem 0;overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}} th,td{{padding:.3rem .5rem;border-bottom:1px solid #eef1f5;text-align:right;white-space:nowrap}}
th:nth-child(-n+3),td:nth-child(-n+3){{text-align:left}} th{{color:#5b6475;font-weight:600}} tr.res td{{background:#f6f9ff}}
em{{font-style:normal;font-size:.8rem;padding:.15rem .5rem;border-radius:99px;margin-left:.5rem}} em.des{{background:#fdecec;color:#a12626}} em.si{{background:#e5f6ea;color:#1c6b35}}
.crit span{{margin-right:.8rem;font-weight:600}} .ok{{color:#1c6b35}} .no{{color:#a12626}} .nota{{color:#8a5a00}} .sub{{color:#5b6475}}
</style></head><body>
<h1>{escape(titulo)}</h1>
<p class="sub">Generado {res['generado']}. Hipótesis registradas el {reg['fecha_registro']}. {intro}
Costes 0,15 % y umbral de 10 puntos, como el motor. Cartera 50 % BTC / 50 % ETH. Filas azules = periodo reservado (decide).</p>
<section><h2>Criterios para quedarse (todos, en el periodo reservado)</h2><ul>{crits}</ul>
<p class="sub">«Ratio ret./CVaR» = retorno anual / |media del 5 % de peores días|. No cambia si solo se reduce la posición en bloque:
mejora solo si el filtro recorta más en los días malos que en los buenos. p = proporción de remuestras (bootstrap por bloques de 30 días) sin mejora.</p></section>
{''.join(bloques)}
</body></html>"""


def guardar(res: dict, salida: Path, titulo: str, intro: str) -> None:
    salida.parent.mkdir(exist_ok=True)
    salida.with_suffix(".json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    salida.with_suffix(".html").write_text(html(res, titulo, intro), encoding="utf-8")
    with EJECUCIONES.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"fecha": res["generado"], "fase": res["registro"]["fase"],
                            "hipotesis": {h: {"decision": v["decision"],
                                              "p_reservado": (v["reservado"].get("cartera") or {}).get("p")}
                                          for h, v in res["hipotesis"].items()}}, ensure_ascii=False) + "\n")


def imprimir(res: dict) -> None:
    for h, v in res["hipotesis"].items():
        c, d = v["reservado"].get("cartera"), (v["desarrollo"] or {}).get("cartera")
        dev = f"desarrollo Δratio {pct(d['mejora_ratio_pct'])} p={d['p']:.2f} cambia {pct(d['dias_distinto'], 0)}" if d else "desarrollo: sin datos"
        rsv = (f"reservado Δratio {pct(c['mejora_ratio_pct'])} p={c['p']:.3f} ΔSharpe "
               f"{c['nuevo']['sharpe'] - c['base']['sharpe']:+.2f} cambia {pct(c['dias_distinto'], 0)}") if c else "reservado: sin datos"
        print(f"{h} {v['nombre']:34s} desde {v['inicio']} | {dev} | {rsv} → {v['decision']} {v['criterios']}")

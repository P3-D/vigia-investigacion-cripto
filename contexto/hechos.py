"""
Hechos de la semana para el informe: cada hecho es una frase con cifras ya calculadas por el sistema,
su fuente y un enlace. El redactor (LLM o plantilla) solo puede reformular estos hechos y citarlos por id;
el validador rechaza cualquier frase con cifras que no estén en los hechos que cita.

  id       S… sistema · M… mercado · D… derivados · N… noticias · E… eventos · P… pruebas estadísticas
  texto    frase en español con las cifras exactas, tal y como pueden citarse
  fuente   de dónde sale; enlace: URL de la noticia o archivo local con los datos
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from app import config as C
from app import estrategia
from . import documentos, lago, temas

RAIZ = Path(__file__).resolve().parent.parent
MENOS = "−"


# ---------- formato español: 1.234,5 · −4,2 % ----------
def num(x: float, dec: int = 0) -> str:
    s = f"{abs(x):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return (MENOS if x < 0 and round(abs(x), dec) > 0 else "") + s


def pct(x: float, dec: int = 1, signo: bool = False) -> str:
    s = num(x * 100, dec)
    if signo and x > 0 and round(x * 100, dec) > 0:
        s = "+" + s
    return s + " %"


def _hecho(id_, seccion, texto, fuente, enlace=None, fecha=None, **datos) -> dict:
    return {"id": id_, "seccion": seccion, "texto": texto, "fuente": fuente, "enlace": enlace,
            "fecha": fecha, "datos": {k: (float(v) if isinstance(v, (int, float, np.floating)) else v)
                                      for k, v in datos.items()}}


def _db():
    return sqlite3.connect(f"file:{C.DB_PATH}?mode=ro", uri=True)


def _velas(sym: str) -> pd.Series:
    with _db() as con:
        df = pd.read_sql("SELECT fecha, close FROM velas_1d WHERE symbol = ? ORDER BY fecha", con, params=(sym,))
    return pd.Series(df.close.to_numpy(float), index=pd.to_datetime(df.fecha))


def generar(hasta: str | None = None) -> dict:
    """Hechos de los 7 días que terminan en el último cierre diario (o en 'hasta')."""
    closes = {s: _velas(s) for s in C.SIMBOLOS}
    fin = pd.Timestamp(hasta) if hasta else min(c.index.max() for c in closes.values())
    ini = fin - pd.Timedelta(days=6)
    t_dec = fin + pd.Timedelta(days=1, minutes=5)  # lo que se sabía al cierre de 'fin'
    hechos: list[dict] = []
    nombre = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}

    # ---- mercado y sistema ----
    for s in C.SIMBOLOS:
        c = closes[s].loc[:fin]
        a = nombre[s]
        t = estrategia.calcular(c)
        h = t.loc[fin]
        h7 = t.loc[fin - pd.Timedelta(days=7)]
        r7, r30 = c.iloc[-1] / c.iloc[-8] - 1, c.iloc[-1] / c.iloc[-31] - 1
        dmax = c.iloc[-1] / c.iloc[-365:].max() - 1
        hechos.append(_hecho(f"M{a}", "mercado",
                             f"{a} cerró el {fin:%d-%m-%Y} en {num(c.iloc[-1])} USD: {pct(r7, signo=True)} en 7 días, "
                             f"{pct(r30, signo=True)} en 30 días y {pct(dmax)} desde su máximo de 365 días.",
                             "Binance, velas diarias", "data/vigia.db (velas_1d)", str(fin.date()),
                             cierre=c.iloc[-1], r7=r7, r30=r30, desde_max=dmax))
        n_alc = int(round(h.conjunto * 20))
        n_alc7 = int(round(h7.conjunto * 20))
        hechos.append(_hecho(f"S{a}", "sistema",
                             f"Vigía tiene como objetivo {pct(h.objetivo, 0)} de la parte de {a} invertida "
                             f"({n_alc} de 20 señales alcistas; volatilidad de 30 días {pct(h.vol, 0)}); hace 7 días "
                             f"el objetivo era {pct(h7.objetivo, 0)} con {n_alc7} de 20 señales alcistas.",
                             "Motor de Vigía (conjunto de 20 señales y tamaño por volatilidad)", "app/estrategia.py",
                             str(fin.date()), objetivo=h.objetivo, senales=n_alc, vol=h.vol,
                             objetivo_7d=h7.objetivo, senales_7d=n_alc7))
    with _db() as con:
        cart = pd.read_sql("SELECT fecha, modelo, valor FROM carteras WHERE fecha <= ? ORDER BY fecha", con,
                           params=(str(fin.date()),))
        ops = pd.read_sql("SELECT fecha, modelo, symbol, lado, valor_usd, motivo FROM operaciones "
                          "WHERE modelo = 'campeon' AND fecha BETWEEN ? AND ?", con,
                          params=(str(ini.date()), str(fin.date())))
    if len(cart):
        ult = cart.groupby("modelo").last()
        desde = cart.fecha.min()
        camp, mant = ult.loc["campeon", "valor"], ult.loc["mantener", "valor"]
        hechos.append(_hecho("SCART", "sistema",
                             f"La cartera en papel de Vigía vale {num(camp)} USD ({pct(camp / C.CAPITAL_INICIAL - 1, signo=True)} "
                             f"desde el {pd.Timestamp(desde):%d-%m-%Y}); comprar y mantener valdría {num(mant)} USD "
                             f"({pct(mant / C.CAPITAL_INICIAL - 1, signo=True)}).",
                             "Carteras en papel de Vigía", "data/vigia.db (carteras)", str(fin.date()),
                             valor=camp, valor_mantener=mant))
    hechos.append(_hecho("SOPS", "sistema",
                         (f"Vigía hizo {len(ops)} operaciones en papel en la semana: " +
                          "; ".join(f"{r.lado} de {nombre.get(r.symbol, r.symbol)} por {num(r.valor_usd)} USD ({r.motivo})"
                                    for r in ops.itertuples()) + ".") if len(ops) else
                         "Vigía no hizo operaciones en papel esta semana.",
                         "Operaciones en papel de Vigía", "data/vigia.db (operaciones)", str(fin.date()), n=len(ops)))

    # ---- derivados (lo conocido al cierre) ----
    for s in C.SIMBOLOS:
        a = nombre[s]
        f = lago.leer_a_fecha("binance_funding", t_dec)
        f = f[f.clave == s].set_index("fecha_evento").valor
        if len(f):
            f7 = f[f.index > t_dec - pd.Timedelta(days=7)].mean() * 3 * 365
            f90 = f[f.index > t_dec - pd.Timedelta(days=90)].mean() * 3 * 365
            partes = [f"el funding medio de 7 días equivale a {pct(f7)} anual (media de 90 días: {pct(f90)})"]
            datos = {"funding7": f7, "funding90": f90}
            oi = lago.serie_punto_en_el_tiempo("binance_oi", s, "oi_monedas",
                                               pd.DatetimeIndex([t_dec - pd.Timedelta(days=7), t_dec]))
            if oi.notna().all() and oi.iloc[0] > 0:
                partes.append(f"el interés abierto en monedas cambió {pct(oi.iloc[1] / oi.iloc[0] - 1, signo=True)} en 7 días")
                datos["oi7"] = oi.iloc[1] / oi.iloc[0] - 1
            dv = lago.serie_punto_en_el_tiempo("deribit_dvol", s, "dvol",
                                               pd.DatetimeIndex([t_dec - pd.Timedelta(days=7), t_dec]))
            if dv.notna().all():
                partes.append(f"la volatilidad implícita (DVOL) está en {num(dv.iloc[1], 1)} (hace 7 días: {num(dv.iloc[0], 1)})")
                datos["dvol"], datos["dvol7"] = dv.iloc[1], dv.iloc[0]
            hechos.append(_hecho(f"D{a}", "derivados", f"En {a}: " + "; ".join(partes) + ".",
                                 "Binance (funding, interés abierto) y Deribit (DVOL)", "data/lago", str(fin.date()), **datos))

    # ---- noticias: los 7 días hasta ahora (el informe no decide nada: puede usar lo último conocido);
    #      con 'hasta' explícito (semana cerrada), solo lo conocido al cierre de esa semana ----
    ahora = lago.ahora()
    n_fin = min(ahora, t_dec) if hasta else ahora
    n_ini = (n_fin - pd.Timedelta(days=7)).normalize()
    hist = temas.tabla_historias(n_fin)
    if len(hist):
        todas = hist[hist.dia >= n_ini]
        cobertura = (n_fin.normalize() - hist.dia.min()).days + 1
        hist = hist[hist.es_cripto.astype(bool)]  # solo historias que mencionan cripto
        semana = hist[hist.dia >= n_ini]
        previa = hist[(hist.dia >= n_ini - pd.Timedelta(days=7)) & (hist.dia < n_ini)]
        hechos.append(_hecho("NCOB", "noticias",
                             f"La captura de noticias lleva {cobertura} {'día' if cobertura == 1 else 'días'}: "
                             f"{len(todas)} historias en la semana, de las que {len(semana)} mencionan cripto y son las "
                             f"únicas que se cuentan; el clasificador de temas es por reglas y aún no se ha evaluado "
                             f"contra etiquetas hechas a mano.",
                             "Captura RSS de Vigía", "data/lago/docs", str(fin.date()), dias=cobertura,
                             historias=len(todas), historias_cripto=len(semana)))
        for tm in temas.TEMAS:
            sem = semana[semana[tm]]
            if sem.empty:
                continue
            comp = f" (semana anterior: {len(previa[previa[tm]])})" if cobertura >= 14 else ""
            hechos.append(_hecho(f"N{tm}", "noticias",
                                 f"{temas.NOMBRES[tm]}: {len(sem)} {'historia' if len(sem) == 1 else 'historias'} "
                                 f"en la semana{comp}.",
                                 "Captura RSS de Vigía, clasificador " + temas.VERSION, "data/lago/docs",
                                 str(fin.date()), historias=len(sem)))
            for k, r in enumerate(sem.sort_values(["medios", "docs"], ascending=False).head(3).itertuples(), 1):
                hechos.append(_hecho(f"N{tm}{k}", "noticias", f"«{r.titulo}» ({r.medios} {'medio' if r.medios == 1 else 'medios'}, {r.dia:%d-%m}).",
                                     "Prensa (RSS)", r.url, str(r.dia.date()), medios=r.medios))
        docs = documentos.a_fecha(n_fin)
        reg = docs[(docs.categoria == "regulador") & (docs.conocido_en >= n_ini)]
        reg_c = reg[(reg.titulo.fillna("") + " " + reg.resumen.fillna("")).map(temas.es_cripto)]
        for k, r in enumerate(reg_c.sort_values("conocido_en", ascending=False).head(5).itertuples(), 1):
            hechos.append(_hecho(f"NREG{k}", "noticias", f"Nota oficial de {r.fuente.upper()}: «{r.titulo}».",
                                 r.fuente.upper(), r.url, str(r.conocido_en.date())))
        if reg_c.empty:
            hechos.append(_hecho("NREG0", "noticias",
                                 f"SEC, CFTC y ESMA publicaron {len(reg)} {'nota' if len(reg) == 1 else 'notas'} en la "
                                 f"semana; ninguna menciona cripto.", "SEC, CFTC y ESMA (RSS)", "data/lago/docs",
                                 str(fin.date()), notas=len(reg)))

    # ---- eventos: hackeos y versiones ----
    hk = lago.leer_a_fecha("defillama_hacks", t_dec)
    hk = hk[(hk.fecha_evento >= ini) & (hk.fecha_evento <= fin) & (hk.valor >= 1e6)].sort_values("valor", ascending=False)
    titulos = documentos.a_fecha(t_dec).set_index("url").titulo
    for k, r in enumerate(hk.head(5).itertuples(), 1):
        url = "https://defillama.com/hacks?id=" + r.clave
        hechos.append(_hecho(f"E{k}", "eventos", f"{titulos.get(url, r.clave)}, el {r.fecha_evento:%d-%m-%Y}.",
                             "DeFiLlama (lista de hackeos)", "https://defillama.com/hacks", str(r.fecha_evento.date()),
                             importe=r.valor))
    if hk.empty:
        hechos.append(_hecho("E0", "eventos", "DeFiLlama no registra hackeos de 1 M USD o más en la semana.",
                             "DeFiLlama (lista de hackeos)", "https://defillama.com/hacks", str(fin.date())))
    d = documentos.a_fecha(t_dec)
    rel = d[d.fuente.str.startswith("github:") & (d.publicado >= ini) & (d.publicado < t_dec)]
    for k, r in enumerate(rel.sort_values("publicado").itertuples(), 1):
        hechos.append(_hecho(f"EV{k}", "eventos", f"Nueva versión publicada: {r.titulo} ({r.publicado:%d-%m}).",
                             "GitHub", r.url, str(r.publicado.date())))

    # ---- pruebas estadísticas hechas por el sistema (las únicas relaciones históricas citables) ----
    tr = json.loads((RAIZ / "resultados" / "tendencia_resumen.json").read_text(encoding="utf-8"))
    for s in C.SIMBOLOS:
        cj, bh = tr[s]["reglas"]["CONJUNTO"], tr[s]["bh"]
        hechos.append(_hecho(f"P0{nombre[s]}", "pruebas",
                             f"Backtest del conjunto de 20 señales en {nombre[s]}: caída máxima {pct(cj['max_dd'], 0)} frente a "
                             f"{pct(bh['max_dd'], 0)} de comprar y mantener; rentabilidad anual {pct(cj['cagr'], 0)} frente a "
                             f"{pct(bh['cagr'], 0)}.", "Backtest de tendencia (tendencia_backtest.py)",
                             "resultados/tendencia_resumen.json", None, max_dd=cj["max_dd"], max_dd_bh=bh["max_dd"],
                             cagr=cj["cagr"], cagr_bh=bh["cagr"]))
    for archivo in ("contexto_derivados", "contexto_texto"):
        ruta = RAIZ / "resultados" / f"{archivo}.json"
        if not ruta.exists():
            continue
        res = json.loads(ruta.read_text(encoding="utf-8"))
        for h, v in res["hipotesis"].items():
            c = (v.get("reservado") or {}).get("cartera")
            detalle = (f": en el periodo reservado la mejora del ratio retorno/riesgo de cola fue "
                       f"{pct(c['mejora_ratio_pct'], signo=True)} (p = {num(c['p'], 2)})") if c else ""
            hechos.append(_hecho(f"P{h}", "pruebas",
                                 f"Prueba {h} «{v['nombre']}»: {v['decision'].lower().replace(' (', ', ').rstrip(')')}"
                                 f"{detalle.replace(': en', '; en', 1)}.",
                                 f"Prueba registrada de antemano ({archivo}.json)", f"resultados/{archivo}.html",
                                 res["generado"][:10], **({"mejora": c["mejora_ratio_pct"], "p": c["p"]} if c else {})))
    return {"semana": [str(ini.date()), str(fin.date())], "noticias_hasta": str(n_fin)[:16],
            "generado": str(lago.ahora())[:16], "hechos": hechos}

"""
Temas, historias y crecimiento de cada tema.

1. Clasificador v1 por reglas (transparente y reproducible): palabras clave con límites de palabra,
   en inglés y español, sobre título + resumen. Un documento puede tener varios temas.
   Es la línea base; un clasificador entrenado (embeddings + regresión logística) solo lo sustituirá si
   lo supera en un conjunto etiquetado a mano (ver exportar_para_etiquetar).
2. Historias: la misma noticia contada por varios medios se agrupa. Se procesan los documentos en el
   orden en que se conocieron; cada uno se une a la historia del documento más parecido de las 72 h
   anteriores si la similitud de coseno de sus títulos (embeddings bge-small, local) es ≥ 0,80.
   Así el agrupamiento a fecha t solo depende de lo conocido hasta t.
3. Crecimiento: por tema, cuota diaria de historias nuevas sobre el total de historias del día;
   z = (media de 7 días − media de 90 días) / desviación de 90 días. Solo con prensa (panel fijo de medios).
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from . import documentos

VERSION = "reglas-v1"
REGLAS = {
    "regulacion": r"\b(sec|cftc|esma|regulat\w*|regulador\w*|regulaci\w+|lawsuits?|sues?|sued|court|tribunal|"
                  r"bans?|banned|prohib\w+|crackdown|legislation|bill|congress|senate|mica|compliance|"
                  r"enforcement|licen[cs]\w*|sanction\w*|demanda)\b",
    "hackeo": r"\b(hack\w*|exploit\w*|drain\w*|stolen|theft|breach\w*|phishing|rug ?pull|attackers?|"
              r"vulnerabilit\w+|robo|hackeo\w*)\b",
    "adopcion": r"\b(etfs?|adopt\w*|adopci\w+|institutional\w*|institucional\w*|treasur(y|ies)|blackrock|"
                r"fidelity|inflows?|payments?|pagos?|partnership\w*)\b",
    "tecnico": r"\b(upgrades?|hard ?fork|forks?|mainnet|testnet|eip-?\d*|bip-?\d*|halving|layer[ -]?2|"
               r"rollups?|pectra|fusaka|taproot|client release|release candidate|v\d+\.\d+)\b",
    "macro": r"\b(fed|federal reserve|fomc|inflation|inflaci\w+|cpi|interest rates?|rate cuts?|recession\w*|"
             r"jobs report|treasury yields|tariffs?|aranceles)\b",
}
_RX = {t: re.compile(p, re.IGNORECASE) for t, p in REGLAS.items()}
# ¿habla de cripto? La prensa cripto también publica sobre IA, bolsa o geopolítica, y los reguladores y la Fed
# casi nunca hablan de cripto: el informe solo cuenta las historias que lo mencionan en título o resumen
CRIPTO = re.compile(r"\b(crypto\w*|cripto\w*|bitcoin\w*|btc|ether|ethereum|eth|stablecoins?|tokeni[sz]\w*|"
                    r"blockchain\w*|defi|web3|binance|coinbase|kraken|altcoins?|memecoins?|solana|xrp|usdt|usdc|"
                    r"tether|digital assets?|activos? digital\w*|activos? virtual\w*|virtual assets?|nfts?|"
                    r"satoshi|depeg\w*|on-?chain)\b", re.IGNORECASE)


def es_cripto(texto: str) -> bool:
    return bool(CRIPTO.search(texto or ""))


TEMAS = list(REGLAS)
UMBRAL_SIMILITUD = 0.80
VENTANA_HISTORIA = pd.Timedelta(hours=72)
MODELO = "BAAI/bge-small-en-v1.5"


def clasificar(texto: str) -> list[str]:
    return [t for t, rx in _RX.items() if rx.search(texto or "")]


@lru_cache(maxsize=1)
def _modelo():
    import os
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from fastembed import TextEmbedding
    # en el proyecto y no en %TEMP%, que Windows puede limpiar; sin red si ya está descargado
    cache = str(documentos.lago.RAIZ.parent / "modelos")
    try:
        return TextEmbedding(MODELO, cache_dir=cache, local_files_only=True)
    except Exception:
        return TextEmbedding(MODELO, cache_dir=cache)


def embeber(textos: list[str]) -> np.ndarray:
    if not textos:
        return np.zeros((0, 384))
    v = np.array(list(_modelo().embed(textos, batch_size=64)))
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def historias(docs: pd.DataFrame, emb: np.ndarray | None = None) -> pd.Series:
    """Asigna un id de historia a cada documento (docs ordenados por conocido_en)."""
    docs = docs.sort_values("conocido_en").reset_index(drop=True)
    if emb is None:
        emb = embeber(docs.titulo.fillna("").tolist())
    t = docs.conocido_en.to_numpy()
    ids = np.empty(len(docs), dtype=np.int64)
    ini = 0
    for i in range(len(docs)):
        while t[ini] < t[i] - np.timedelta64(VENTANA_HISTORIA):
            ini += 1
        if i > ini:
            sim = emb[ini:i] @ emb[i]
            j = int(sim.argmax())
            if sim[j] >= UMBRAL_SIMILITUD:
                ids[i] = ids[ini + j]
                continue
        ids[i] = i
    return pd.Series(ids, index=docs.doc_id.to_numpy(), name="historia")


def tabla_historias(t=None) -> pd.DataFrame:
    """Una fila por historia de prensa conocida a fecha t: primer día, nº de medios y temas."""
    d = documentos.a_fecha(t)
    d = d[d.categoria.isin(["prensa_cripto", "regulador", "macro"])].sort_values("conocido_en")
    if d.empty:
        return pd.DataFrame(columns=["historia", "dia", "titulo", "url", "medios", "docs", "es_cripto", *TEMAS])
    d["historia"] = historias(d).reindex(d.doc_id).to_numpy()
    texto = d.titulo.fillna("") + " " + d.resumen.fillna("")
    d["temas"] = texto.map(clasificar)
    d["cripto"] = texto.map(es_cripto)
    filas = []
    for h, g in d.groupby("historia", sort=False):
        temas = set().union(*g.temas)
        filas.append({"historia": int(h), "dia": g.conocido_en.min().normalize(), "titulo": g.titulo.iloc[0],
                      "url": g.url.iloc[0], "medios": g.fuente.nunique(), "docs": len(g),
                      "es_cripto": bool(g.cripto.any()),
                      **{tm: tm in temas for tm in TEMAS}})
    return pd.DataFrame(filas)


def crecimiento(hist: pd.DataFrame, corto: int = 7, largo: int = 90) -> pd.DataFrame:
    """Cuota diaria de historias por tema y su z de crecimiento (7 frente a 90 días)."""
    if hist.empty:
        return pd.DataFrame()
    dias = pd.date_range(hist.dia.min(), hist.dia.max(), freq="D")
    total = hist.groupby("dia").size().reindex(dias, fill_value=0)
    out = {}
    for tm in TEMAS:
        n = hist[hist[tm]].groupby("dia").size().reindex(dias, fill_value=0)
        cuota = (n / total.replace(0, np.nan))
        c = cuota.rolling(corto, min_periods=corto).mean()
        m, s = cuota.rolling(largo, min_periods=largo).mean(), cuota.rolling(largo, min_periods=largo).std()
        out[(tm, "historias")] = n
        out[(tm, "cuota")] = cuota
        out[(tm, "z")] = (c - m) / s
    return pd.DataFrame(out)


NOMBRES = {"regulacion": "Regulación", "hackeo": "Hackeos", "adopcion": "Adopción",
           "tecnico": "Actualizaciones técnicas", "macro": "Macro"}


def informe_html(ruta) -> None:
    """Página con lo ocurrido en los últimos 7 días: historias por tema, hackeos, versiones y GDELT."""
    from html import escape

    from . import lago
    ahora = lago.ahora()
    hist = tabla_historias()
    docs = documentos.a_fecha()
    cre = crecimiento(hist)
    hace7, hace14 = ahora.normalize() - pd.Timedelta(days=7), ahora.normalize() - pd.Timedelta(days=14)
    dias_captura = (hist.dia.max() - hist.dia.min()).days + 1 if len(hist) else 0
    secciones = []
    for tm in TEMAS:
        sem = hist[(hist.dia >= hace7) & hist[tm]]
        previa = hist[(hist.dia >= hace14) & (hist.dia < hace7) & hist[tm]]
        z = cre[(tm, "z")].dropna() if len(cre) else pd.Series(dtype=float)
        zt = f"z de crecimiento {z.iloc[-1]:+.1f}" if len(z) else f"z disponible tras 90 días de captura (llevamos {dias_captura})"
        top = sem.sort_values(["medios", "docs"], ascending=False).head(6)
        lis = "".join(f"<li><a href='{escape(r.url)}'>{escape(r.titulo)}</a> <span class='sub'>{r.dia:%d-%m} · {r.medios} medio(s)</span></li>"
                      for r in top.itertuples())
        secciones.append(f"<section><h2>{NOMBRES[tm]} <span class='sub'>{len(sem)} historias en 7 días "
                         f"(semana anterior: {len(previa)}) · {zt}</span></h2><ul>{lis or '<li class=sub>Nada esta semana</li>'}</ul></section>")
    hk = lago.leer_a_fecha("defillama_hacks")
    hk = hk[(hk.fecha_evento >= ahora - pd.Timedelta(days=30)) & (hk.valor >= 1e6)].sort_values("valor", ascending=False)
    titulos = docs.set_index("url").titulo
    lis_hk = "".join(f"<li>{escape(titulos.get('https://defillama.com/hacks?id=' + r.clave, r.clave))} "
                     f"<span class='sub'>{r.fecha_evento:%d-%m}</span></li>" for r in hk.head(10).itertuples())
    rel = docs[docs.fuente.str.startswith("github:") & (docs.publicado >= ahora - pd.Timedelta(days=30))]
    lis_rel = "".join(f"<li><a href='{escape(r.url)}'>{escape(r.titulo)}</a> <span class='sub'>{r.publicado:%d-%m}</span></li>"
                      for r in rel.sort_values("publicado", ascending=False).head(10).itertuples())
    g = lago.leer_a_fecha("gdelt")
    g = g[g.variable == "articulos"].pivot_table(index="fecha_evento", columns="clave", values="valor")
    gd = ""
    if "cripto" in g:
        filas = []
        for tm in [c for c in g.columns if c != "cripto"]:
            cuota = (g[tm] / g.cripto).dropna()
            if len(cuota) >= 97:
                z = (cuota.rolling(7).mean() - cuota.rolling(90).mean()) / cuota.rolling(90).std()
                filas.append(f"<tr><td>{NOMBRES.get(tm, tm)}</td><td>{cuota.iloc[-7:].mean():.1%}</td>"
                             f"<td>{cuota.iloc[-90:].mean():.1%}</td><td>{z.iloc[-1]:+.1f}</td><td>{cuota.index[-1]:%d-%m-%Y}</td></tr>")
        if filas:
            gd = ("<section><h2>Atención de los medios (GDELT) <span class='sub'>cuota de artículos cripto que tratan "
                  "cada tema</span></h2><table><tr><th>Tema</th><th>7 días</th><th>90 días</th><th>z</th><th>Último día</th></tr>"
                  + "".join(filas) + "</table></section>")
    Path(ruta).write_text(f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Vigía · noticias y temas</title>
<style>body{{font:14px/1.5 system-ui,Segoe UI,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1d2433;background:#fafbfc}}
h1{{font-size:1.5rem}} h2{{font-size:1.05rem;margin:0 0 .3rem}} section{{background:#fff;border:1px solid #e3e7ee;border-radius:10px;padding:.9rem 1.2rem;margin:1rem 0}}
ul{{margin:.3rem 0;padding-left:1.2rem}} a{{color:#1f4fa8;text-decoration:none}} a:hover{{text-decoration:underline}} .sub{{color:#5b6475;font-weight:400;font-size:.85rem}}
table{{border-collapse:collapse}} td,th{{padding:.25rem .8rem;border-bottom:1px solid #eef1f5;text-align:right}} td:first-child,th:first-child{{text-align:left}}</style></head><body>
<h1>Vigía · noticias y temas</h1>
<p class="sub">Actualizado {ahora:%Y-%m-%d %H:%M} UTC · {len(docs)} documentos · clasificador {VERSION} (por reglas; sin evaluar aún contra etiquetas a mano).
Es contexto informativo: ningún tema ha demostrado por ahora mejorar las decisiones del sistema.</p>
{gd}{''.join(secciones)}
<section><h2>Hackeos (DeFiLlama, 30 días, ≥ 1 M USD)</h2><ul>{lis_hk or '<li class=sub>Ninguno</li>'}</ul></section>
<section><h2>Versiones de software (GitHub, 30 días)</h2><ul>{lis_rel or '<li class=sub>Ninguna</li>'}</ul></section>
</body></html>""", encoding="utf-8")


def exportar_para_etiquetar(ruta, n: int = 400, semilla: int = 3) -> None:
    """Muestra de titulares para etiquetar a mano (columna por tema, 1/0) y evaluar el clasificador."""
    h = tabla_historias()
    m = h.sample(min(n, len(h)), random_state=semilla)[["historia", "titulo", "url"]]
    for tm in TEMAS:
        m[tm] = ""
    m.to_csv(ruta, index=False, encoding="utf-8-sig")

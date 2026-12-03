"""
Ingesta de texto: RSS oficiales, versiones publicadas en GitHub y hackeos de DeFiLlama.

Solo APIs oficiales y RSS públicos. De cada noticia se guarda título, resumen del propio RSS y enlace
(los términos de uso de los medios suelen prohibir copiar el texto completo).

  RSS       captura: conocido_en = hora de descarga. No hay historia: se acumula desde hoy.
  GitHub    versiones publicadas (sello published_at del servidor de GitHub): relleno desde el inicio.
            Sin token: 60 consultas/h; con la variable de entorno GITHUB_TOKEN, 5.000/h.
  DeFiLlama lista de hackeos con fecha e importe: va al lago numérico (fuente 'defillama_hacks') y,
            como documento, al almacén de textos. La lista se compila a posteriori: conocido_en = fecha + 1 día.

Uso:  .venv\\Scripts\\python.exe -m contexto.texto
"""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor

import feedparser
import pandas as pd
import requests

from . import documentos, lago

log = logging.getLogger("contexto.texto")
UA = "vigia-contexto/1.0 (lector RSS personal)"

RSS = {  # nombre: (url, categoría)
    "coindesk": ("https://www.coindesk.com/arc/outboundfeeds/rss/", "prensa_cripto"),
    "cointelegraph": ("https://cointelegraph.com/rss", "prensa_cripto"),
    "theblock": ("https://www.theblock.co/rss.xml", "prensa_cripto"),
    "decrypt": ("https://decrypt.co/feed", "prensa_cripto"),
    "bitcoinmagazine": ("https://bitcoinmagazine.com/.rss/full/", "prensa_cripto"),
    "cryptoslate": ("https://cryptoslate.com/feed/", "prensa_cripto"),
    "dlnews": ("https://www.dlnews.com/arc/outboundfeeds/rss/", "prensa_cripto"),
    "sec": ("https://www.sec.gov/news/pressreleases.rss", "regulador"),
    "cftc": ("https://www.cftc.gov/RSS/RSSGP/rssgp.xml", "regulador"),
    "esma": ("https://www.esma.europa.eu/rss.xml", "regulador"),
    "fed": ("https://www.federalreserve.gov/feeds/press_all.xml", "macro"),
    "blog_ethereum": ("https://blog.ethereum.org/feed.xml", "protocolo"),
    "bitcoincore": ("https://bitcoincore.org/en/rss.xml", "protocolo"),
}
REPOS = ["bitcoin/bitcoin", "ethereum/go-ethereum", "sigp/lighthouse", "prysmaticlabs/prysm",
         "ethereum/solidity", "lightningnetwork/lnd"]


def _rss(nombre: str) -> pd.DataFrame:
    url, cat = RSS[nombre]
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=30)
        r.raise_for_status()
    except requests.RequestException as e:
        log.warning("RSS %s falló: %s", nombre, e)
        return pd.DataFrame()
    f = feedparser.parse(r.content)
    filas = [{"fuente": nombre, "categoria": cat, "url": e.get("link"), "titulo": e.get("title", ""),
              "resumen": e.get("summary", ""), "publicado": e.get("published") or e.get("updated")}
             for e in f.entries if e.get("link")]
    return pd.DataFrame(filas)


def capturar_rss() -> dict[str, int]:
    with ThreadPoolExecutor(8) as ex:
        tablas = dict(zip(RSS, ex.map(_rss, RSS)))
    return {n: documentos.guardar(df, "captura") for n, df in tablas.items()}


def github() -> int:
    cab = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        cab["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    ya = documentos.a_fecha()
    total = 0
    for repo in REPOS:
        fuente = f"github:{repo}"
        origen = "relleno" if ya[ya.fuente == fuente].empty else "captura"
        filas, pagina = [], 1
        while pagina <= (10 if origen == "relleno" else 1):
            r = requests.get(f"https://api.github.com/repos/{repo}/releases", headers=cab,
                             params={"per_page": 100, "page": pagina}, timeout=30)
            if r.status_code == 403:
                log.warning("GitHub: límite de consultas alcanzado; se sigue en la próxima captura")
                return total
            r.raise_for_status()
            lote = r.json()
            filas += [{"fuente": fuente, "categoria": "protocolo", "url": x["html_url"],
                       "titulo": f"{repo} {x.get('name') or x['tag_name']}",
                       "resumen": ("Versión previa. " if x.get("prerelease") else "") + (x.get("body") or ""),
                       "publicado": x["published_at"], "conocido_en": x["published_at"]}
                      for x in lote if x.get("published_at") and not x.get("draft")]
            if len(lote) < 100:
                break
            pagina += 1
        total += documentos.guardar(pd.DataFrame(filas), origen)
    return total


def hackeos() -> int:
    r = requests.get("https://api.llama.fi/hacks", headers={"User-Agent": UA}, timeout=60)
    r.raise_for_status()
    df = pd.DataFrame(r.json())
    df["fecha"] = pd.to_datetime(df.date, unit="s")
    df["clave"] = "hack:" + df.defillamaId.fillna(df.name).astype(str) + ":" + df.date.astype(str)
    previo = lago.leer_a_fecha("defillama_hacks")
    df["url"] = "https://defillama.com/hacks?id=" + df.clave  # parámetro, no '#': la URL canónica quita el fragmento
    # nuevo = ni en el lago numérico ni como documento (los hackeos sin importe solo quedan como documento)
    ya = documentos.conocidos()
    nuevos = df[~df.clave.isin(set(previo.clave)) & ~df.url.map(documentos.doc_id).isin(ya)]
    origen = "relleno" if previo.empty else "captura"
    num = pd.DataFrame({"clave": nuevos.clave, "fecha_evento": nuevos.fecha, "variable": "importe_usd",
                        "valor": pd.to_numeric(nuevos.amount, errors="coerce")})
    num["conocido_en"] = num.fecha_evento + pd.Timedelta(days=1) if origen == "relleno" else lago.ahora()
    num["conocido_en"] = num.conocido_en.clip(upper=lago.ahora())
    lago.escribir("defillama_hacks", num.dropna(subset=["valor"]), origen)
    docs = pd.DataFrame({
        "fuente": "defillama", "categoria": "eventos",
        "url": nuevos.url,
        "titulo": "Hackeo: " + nuevos.name.astype(str) + " (" + (nuevos.amount.fillna(0) / 1e6).round(1).astype(str)
                  + " M USD, " + nuevos.technique.fillna("técnica desconocida").astype(str) + ")",
        "resumen": nuevos.description.fillna(""), "publicado": nuevos.fecha,
        "conocido_en": (nuevos.fecha + pd.Timedelta(days=1)).clip(upper=lago.ahora())})
    documentos.guardar(docs, origen)
    return len(nuevos)


def actualizar() -> dict:
    out = {"rss": capturar_rss()}
    for nombre, f in (("github", github), ("hackeos", hackeos)):
        try:
            out[nombre] = f()
        except Exception as e:
            log.warning("%s falló: %s", nombre, e)
            out[nombre] = f"error: {e}"
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(actualizar())
    d = documentos.a_fecha()
    print(d.groupby(["categoria", "origen"]).size().to_string())

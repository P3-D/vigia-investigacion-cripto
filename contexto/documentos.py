"""
Almacén de documentos (noticias, notas de prensa, versiones de software) con la fecha en que se
conocieron de verdad.

  doc_id       sha1 de la URL canónica: la misma noticia vista dos veces es un solo documento
  fuente       nombre del canal (p. ej. 'coindesk', 'sec', 'github:bitcoin/bitcoin')
  categoria    prensa_cripto | regulador | protocolo | macro | eventos
  url, titulo, resumen (≤ 600 caracteres, sin HTML; nunca se guarda el texto completo del artículo)
  publicado    fecha que declara el publicador (informativa: se puede editar o antedatar)
  conocido_en  primera vez que lo vimos (captura) o sello fiable del servidor (relleno de GitHub/DeFiLlama)
  origen       'captura' | 'relleno'

Se guarda en Parquet de solo añadido en data/lago/docs/; una consulta «a fecha t» usa la primera vez que
se vio cada documento y descarta lo visto después de t.
"""
from __future__ import annotations

import hashlib
import html
import re
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import duckdb
import pandas as pd

from . import lago

RAIZ = lago.RAIZ / "docs"
COLUMNAS = ["doc_id", "fuente", "categoria", "url", "titulo", "resumen", "publicado", "conocido_en",
            "origen", "version"]
_SEGUIMIENTO = re.compile(r"^(utm_|fbclid|gclid|mc_|ref$|source$|cmpid$|guccounter)")


def url_canonica(url: str) -> str:
    p = urlsplit(url.strip())
    host = p.netloc.lower().removeprefix("www.")
    q = urlencode(sorted((k, v) for k, v in parse_qsl(p.query) if not _SEGUIMIENTO.match(k.lower())))
    ruta = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, ruta, q, ""))


def doc_id(url: str) -> str:
    return hashlib.sha1(url_canonica(url).encode()).hexdigest()


def limpiar(texto: str | None, maximo: int = 600) -> str:
    t = re.sub(r"<[^>]+>", " ", texto or "")
    t = re.sub(r"\s+", " ", html.unescape(t)).strip()
    return t[:maximo]


def _patron(raiz: Path) -> str | None:
    if not raiz.exists() or not any(raiz.glob("*.parquet")):
        return None
    return str(raiz / "*.parquet").replace("\\", "/")


def conocidos(raiz: Path = RAIZ) -> set[str]:
    patron = _patron(raiz)
    if patron is None:
        return set()
    return set(duckdb.connect().execute(f"SELECT DISTINCT doc_id FROM read_parquet('{patron}')").df().doc_id)


def guardar(docs: pd.DataFrame, origen: str, raiz: Path = RAIZ) -> int:
    """Añade solo los documentos nuevos (por doc_id). Devuelve cuántos se guardaron."""
    if docs.empty:
        return 0
    d = docs.copy()
    d["doc_id"] = d.url.map(doc_id)
    d = d.drop_duplicates("doc_id")
    d = d[~d.doc_id.isin(conocidos(raiz))]
    if d.empty:
        return 0
    v = lago.ahora()
    d["origen"] = origen
    d["version"] = v
    if "conocido_en" not in d or origen == "captura":
        d["conocido_en"] = v
    for col in ("publicado", "resumen", "categoria"):
        if col not in d:
            d[col] = None
    d["publicado"] = pd.to_datetime(d.publicado, utc=True, errors="coerce").dt.tz_localize(None)
    d["conocido_en"] = pd.to_datetime(d.conocido_en, utc=True).dt.tz_localize(None)
    if (d.conocido_en > v).any():
        raise ValueError("hay documentos 'conocidos' en el futuro")
    d["titulo"] = d.titulo.map(lambda x: limpiar(x, 300))
    d["resumen"] = d.resumen.map(limpiar)
    raiz.mkdir(parents=True, exist_ok=True)
    d[COLUMNAS].to_parquet(raiz / f"v{v:%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex[:8]}.parquet", index=False)
    return len(d)


def a_fecha(t: pd.Timestamp | str | None = None, raiz: Path = RAIZ) -> pd.DataFrame:
    """Documentos conocidos a la fecha t (por defecto, ahora), con su primera aparición."""
    patron = _patron(raiz)
    if patron is None:
        return pd.DataFrame(columns=COLUMNAS)
    t = pd.Timestamp(t) if t is not None else lago.ahora()
    return duckdb.connect().execute(f"""
        SELECT * EXCLUDE (rn) FROM (
            SELECT *, row_number() OVER (PARTITION BY doc_id ORDER BY conocido_en, version) AS rn
            FROM read_parquet('{patron}') WHERE conocido_en <= ?
        ) WHERE rn = 1 ORDER BY conocido_en""", [t.to_pydatetime()]).df()

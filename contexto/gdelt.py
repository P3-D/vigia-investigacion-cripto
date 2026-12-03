"""
Volumen diario de noticias por tema desde GDELT (API DOC 2.0, gratuita, sin claves).

Por cada tema guarda en el lago (fuente 'gdelt', clave = tema):
  articulos  nº de artículos que casan con la consulta ese día (UTC)
  total      nº total de artículos que GDELT vigiló ese día (sirve para normalizar)
conocido_en = fin del día + 15 min (GDELT publica cada 15 minutos).

GDELT dice admitir una consulta cada 5 s, pero en la práctica bloquea la IP (HTTP 429) durante horas si
se le insiste. Por eso se trabaja «a goteo»: una consulta cada 15 minutos (la hace el icono de la
bandeja) y, ante un aviso, pausa de 1 h, 2 h, 4 h… sin reintentar en el acto. Cada tramo (1 año, o un
trimestre si GDELT no da resolución diaria) se guarda en cuanto llega, así que el relleno es reanudable.

Uso manual:  .venv\\Scripts\\python.exe -m contexto.gdelt   (goteo hasta estar al día; Ctrl+C para parar)
"""
from __future__ import annotations

import json
import logging
import time

import pandas as pd
import requests

from . import lago

log = logging.getLogger("contexto.gdelt")
API = "https://api.gdeltproject.org/api/v2/doc/doc"
CRIPTO = "(bitcoin OR ethereum OR cryptocurrency OR crypto)"
# Consultas registradas en hipotesis/texto.yaml: no cambiarlas sin registrar una versión nueva
TEMAS = {
    "cripto": CRIPTO,
    "regulacion": f"{CRIPTO} (SEC OR regulation OR regulator OR lawsuit OR ban OR crackdown)",
    "hackeo": f"{CRIPTO} (hack OR hacked OR exploit OR stolen OR drained)",
    "adopcion": f"{CRIPTO} (ETF OR adoption OR institutional OR treasury)",
    "tecnico": f'{CRIPTO} (upgrade OR "hard fork" OR mainnet OR halving)',
    "macro": f'{CRIPTO} ("federal reserve" OR inflation OR "interest rates" OR recession)',
}
INICIO = pd.Timestamp("2017-01-01")
ESPERA = 45.0  # GDELT dice 5 s, pero en la práctica castiga ritmos mucho más lentos
TEMAS_RELLENO = ["cripto", "regulacion", "hackeo"]  # los que necesitan las hipótesis; el resto se rellena poco a poco
sesion = requests.Session()
sesion.headers["User-Agent"] = "vigia-contexto/1.0"


class Limite(Exception):
    pass


def _consulta(q: str, ini: pd.Timestamp, fin: pd.Timestamp) -> pd.DataFrame:
    r = sesion.get(API, params={"query": q, "mode": "timelinevolraw", "format": "json", "timelinesmooth": 0,
                                "startdatetime": f"{ini:%Y%m%d%H%M%S}", "enddatetime": f"{fin:%Y%m%d%H%M%S}"},
                   timeout=120)
    texto = r.text.strip()
    if texto.startswith("Please limit"):
        raise Limite()
    r.raise_for_status()
    if not texto:
        return pd.DataFrame(columns=["dia", "articulos", "total"])
    d = json.loads(texto)
    if d.get("query_details", {}).get("date_resolution") not in (None, "day", "hour"):
        raise ValueError("resolución no diaria")
    datos = d["timeline"][0]["data"] if d.get("timeline") else []
    df = pd.DataFrame(datos)
    if df.empty:
        return pd.DataFrame(columns=["dia", "articulos", "total"])
    df["dia"] = pd.to_datetime(df.date, format="%Y%m%dT%H%M%SZ").dt.normalize()
    # si GDELT devuelve horas, se suman al día; el total ('norm') también es por intervalo
    return df.groupby("dia").agg(articulos=("value", "sum"), total=("norm", "sum")).reset_index()


ESTADO = lago.RAIZ / "gdelt_estado.json"
PAUSA_MIN, PAUSA_MAX = 3600, 24 * 3600


def _estado() -> dict:
    try:
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"bloqueado_hasta": None, "pausa": PAUSA_MIN}


def _guardar_estado(e: dict) -> None:
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps(e), encoding="utf-8")


def pendiente(temas: list[str] | None = None) -> tuple[str, pd.Timestamp, str] | None:
    """Siguiente (tema, desde, origen) por descargar; primero los temas que necesitan las hipótesis."""
    hoy = lago.ahora().normalize()
    previo = lago.leer_a_fecha("gdelt")
    orden = temas or TEMAS_RELLENO + [t for t in TEMAS if t not in TEMAS_RELLENO]
    for tema in orden:
        p = previo[(previo.clave == tema) & previo.variable.isin(["articulos", "sin_datos"])]
        desde = INICIO if p.empty else p.fecha_evento.max() + pd.Timedelta(days=1)
        if desde < hoy:
            return tema, desde, ("relleno" if desde < hoy - pd.Timedelta(days=3) else "captura")
    return None


def goteo(temas: list[str] | None = None) -> str:
    """
    Una sola consulta a GDELT, solo si no estamos castigados. GDELT bloquea la IP (429) si se le insiste,
    así que tras un aviso se espera 1 h, luego 2 h, 4 h… (máx. 24 h) y nunca se reintenta en el acto.
    Pensado para llamarse cada 15 minutos: el relleno de 2017 a hoy termina en uno o varios días.
    """
    e = _estado()
    ahora = lago.ahora()
    if e.get("bloqueado_hasta") and ahora < pd.Timestamp(e["bloqueado_hasta"]):
        return f"en pausa hasta {e['bloqueado_hasta'][:16]} UTC"
    sig = pendiente(temas)
    if sig is None:
        return "al día"
    tema, ini, origen = sig
    hoy = ahora.normalize()
    fin = min(ini + pd.DateOffset(years=1), hoy)
    try:
        try:
            df = _consulta(TEMAS[tema], ini, fin - pd.Timedelta(seconds=1))
        except ValueError:  # tramo largo sin resolución diaria: la próxima vez se pide un trimestre
            fin = min(ini + pd.DateOffset(months=3), hoy)
            time.sleep(ESPERA)
            df = _consulta(TEMAS[tema], ini, fin - pd.Timedelta(seconds=1))
    except (Limite, requests.RequestException) as err:
        pausa = int(e.get("pausa", PAUSA_MIN))
        e = {"bloqueado_hasta": (ahora + pd.Timedelta(seconds=pausa)).isoformat(),
             "pausa": min(pausa * 2, PAUSA_MAX)}
        _guardar_estado(e)
        log.info("GDELT no atiende (%s); pausa hasta %s UTC", type(err).__name__, e["bloqueado_hasta"][:16])
        return f"limitado; pausa hasta {e['bloqueado_hasta'][:16]} UTC"
    _guardar_estado({"bloqueado_hasta": None, "pausa": PAUSA_MIN})
    df = df[(df.dia >= ini) & (df.dia < fin) & (df.dia < hoy)]
    if len(df):
        largo = pd.concat([pd.DataFrame({"clave": tema, "fecha_evento": df.dia, "variable": v, "valor": df[v]})
                           for v in ("articulos", "total")], ignore_index=True)
        largo["conocido_en"] = largo.fecha_evento + pd.Timedelta(days=1, minutes=15)
        if origen == "captura":
            largo["conocido_en"] = largo.conocido_en.clip(lower=lago.ahora())
        lago.escribir("gdelt", largo, origen)
    elif fin < hoy:  # tramo sin datos (p. ej. antes de que GDELT cubra la consulta): marca para no repetirlo
        ultimo = fin - pd.Timedelta(days=1)
        lago.escribir("gdelt", pd.DataFrame({"clave": [tema], "fecha_evento": [ultimo], "variable": ["sin_datos"],
                                             "valor": [1.0], "conocido_en": [ultimo + pd.Timedelta(days=1, minutes=15)]}),
                      origen)
    log.info("GDELT %s %s → %s: %d días", tema, ini.date(), fin.date(), len(df))
    return f"{tema} {ini.date()} → {fin.date()}: {len(df)} días"


def progreso() -> pd.DataFrame:
    g = lago.leer_a_fecha("gdelt")
    g = g[g.variable == "articulos"]
    return g.groupby("clave").fecha_evento.agg(["min", "max", "count"])


if __name__ == "__main__":
    # relleno manual: una consulta cada 15 min mientras no haya castigo (Ctrl+C para parar)
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    while True:
        r = goteo(sys.argv[1:] or None)
        print(r, flush=True)
        if r == "al día":
            break
        time.sleep(15 * 60)

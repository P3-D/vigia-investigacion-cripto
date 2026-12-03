"""
Informe semanal: hechos del sistema → redacción → validación → HTML con cada frase enlazada a sus hechos.

El LLM solo redacta. No calcula, no aporta datos propios y no puede afirmar relaciones históricas: las
únicas que se pueden citar son las pruebas estadísticas del sistema (hechos P…). El validador comprueba
cada frase y descarta las que no cumplen; si descarta demasiadas, el informe se hace por plantilla.

Redactores (variable de entorno VIGIA_LLM; por defecto 'auto' = el primero disponible):
  claude     API de Claude (SDK oficial 'anthropic'); credenciales con ANTHROPIC_API_KEY o `ant auth login`.
             Modelo claude-opus-5-5 (variable VIGIA_CLAUDE_MODELO). Un informe cuesta del orden de 0,1–0,3 USD.
  ollama     LLM local con Ollama (http://127.0.0.1:11434), modelo VIGIA_OLLAMA_MODELO (por defecto qwen3:8b).
  plantilla  sin LLM: las frases de los propios hechos, ordenadas por sección. Siempre disponible.

Uso:  .venv\\Scripts\\python.exe -m contexto.informe
"""
from __future__ import annotations

import json
import logging
import os
import re
from html import escape
from pathlib import Path

import pandas as pd
import requests

from . import hechos as H

log = logging.getLogger("contexto.informe")
RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "resultados" / "informes"
ULTIMO = RAIZ / "resultados" / "informe_semanal.html"
SECCIONES = [("resumen", "Resumen"), ("mercado", "Mercado y sistema"), ("derivados", "Derivados"),
             ("noticias", "Noticias y eventos"), ("pruebas", "Qué dicen las pruebas del sistema")]
MAX_RECHAZO = 0.25

ESQUEMA = {
    "type": "object",
    "properties": {"secciones": {"type": "array", "items": {
        "type": "object",
        "properties": {"seccion": {"type": "string", "enum": [s for s, _ in SECCIONES]},
                       "frases": {"type": "array", "items": {
                           "type": "object",
                           "properties": {"texto": {"type": "string"},
                                          "hechos": {"type": "array", "items": {"type": "string"}}},
                           "required": ["texto", "hechos"], "additionalProperties": False}}},
        "required": ["seccion", "frases"], "additionalProperties": False}}},
    "required": ["secciones"], "additionalProperties": False}

SISTEMA = """Eres el redactor del informe semanal de Vigía, un sistema de seguimiento de tendencia en BTC y ETH que opera solo en papel.
Recibes una lista de HECHOS (cada uno con id, sección y texto). Escribe en español un informe breve y claro para su dueño.

Reglas obligatorias (un validador automático descarta cada frase que las incumpla):
1. Usa SOLO la información de los hechos. No añadas datos, contexto ni conocimiento propio.
2. Cada frase cita en "hechos" los id de los que sale (al menos uno, y todos los que use).
3. Copia las cifras EXACTAMENTE como aparecen en los hechos citados (mismo formato, signo y decimales). No calcules ni redondees cifras nuevas.
4. No afirmes causas ni conexiones entre hechos (nada de "porque", "debido a", "provocó", "impulsado por", "lastrado por"), aunque ocurran a la vez.
5. No hagas predicciones ni des consejos de inversión. No uses "históricamente", "suele" ni "tiende a" salvo para repetir lo que dice un hecho P (prueba del sistema) que cites.
6. Secciones, en este orden: resumen (2–3 frases con lo esencial), mercado (mercado y posición del sistema), derivados, noticias (noticias, hackeos y versiones), pruebas (qué han concluido las pruebas estadísticas del sistema).
7. Frases cortas. Entre 12 y 25 frases en total. Si una sección no tiene hechos, omítela.
"""


# ---------------- redactores ----------------
def resumen_plantilla(hs: dict) -> list[dict]:
    """Tres frases que juntan varios hechos (mercado, posición, contexto). Las cifras se formatean igual que en
    los hechos, así que pasan por el mismo validador que un LLM."""
    por_id = {h["id"]: h for h in hs["hechos"]}
    d = {i: h.get("datos") or {} for i, h in por_id.items()}
    frases = []
    if all({"r7", "r30"} <= d.get(i, {}).keys() for i in ("MBTC", "METH")):
        frases.append({"texto": f"En la semana, BTC {H.pct(d['MBTC']['r7'], signo=True)} y ETH "
                                f"{H.pct(d['METH']['r7'], signo=True)}; en 30 días, {H.pct(d['MBTC']['r30'], signo=True)} "
                                f"y {H.pct(d['METH']['r30'], signo=True)}.", "hechos": ["MBTC", "METH"]})
    if all({"objetivo", "objetivo_7d"} <= d.get(i, {}).keys() for i in ("SBTC", "SETH")):
        b, e = d["SBTC"], d["SETH"]
        ops = d.get("SOPS", {}).get("n", 0)
        texto = (f"Vigía tiene como objetivo {H.pct(b['objetivo'], 0)} en BTC y {H.pct(e['objetivo'], 0)} en ETH "
                 f"(hace 7 días: {H.pct(b['objetivo_7d'], 0)} y {H.pct(e['objetivo_7d'], 0)}); "
                 + (f"{int(ops)} operaciones en papel en la semana." if ops else "sin operaciones en papel en la semana."))
        frases.append({"texto": texto, "hechos": ["SBTC", "SETH"] + (["SOPS"] if "SOPS" in d else [])})
    partes, citas = [], []
    temas_n = [(i, h) for i, h in por_id.items() if re.fullmatch(r"N[a-z]+", i) and "historias" in d[i]]
    if temas_n:
        i, h = max(temas_n, key=lambda x: x[1]["datos"].get("historias", 0))
        partes.append(f"el tema con más historias sobre cripto fue {h['texto'].split(':')[0]} "
                      f"({int(h['datos']['historias'])})")
        citas.append(i)
    if "E1" in por_id:
        partes.append("el mayor hackeo registrado por DeFiLlama: " + por_id["E1"]["texto"].removeprefix("Hackeo: ").rstrip("."))
        citas.append("E1")
    elif "E0" in por_id:
        partes.append("DeFiLlama no registra hackeos de 1 M USD o más")
        citas.append("E0")
    if partes:
        texto = "; ".join(partes) + "."
        frases.append({"texto": texto[0].upper() + texto[1:], "hechos": citas})
    return frases


def redactar_plantilla(hs: dict) -> dict:
    orden = {"mercado": ["mercado", "sistema"], "derivados": ["derivados"], "noticias": ["noticias", "eventos"],
             "pruebas": ["pruebas"]}
    out = []
    lista = hs["hechos"]
    resumen = resumen_plantilla(hs)
    if resumen:
        out.append({"seccion": "resumen", "frases": resumen})
    for sec, tipos in orden.items():
        frases = [{"texto": h["texto"], "hechos": [h["id"]]} for h in lista if h["seccion"] in tipos]
        if frases:
            out.append({"seccion": sec, "frases": frases})
    return {"secciones": out}


def _hay_credenciales_claude() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    perfil = Path.home() / ".config" / "anthropic"
    return perfil.exists() and any(perfil.rglob("*"))


def redactar_claude(hs: dict) -> dict:
    import anthropic
    client = anthropic.Anthropic()
    modelo = os.environ.get("VIGIA_CLAUDE_MODELO", "claude-opus-5-5")
    # 'fallbacks': si el modelo rechaza la petición por política, la API la repite en otro modelo
    resp = client.beta.messages.create(
        model=modelo, max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ESQUEMA}},
        system=SISTEMA,
        messages=[{"role": "user", "content": "HECHOS:\n" + json.dumps(_para_llm(hs), ensure_ascii=False, indent=1)}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude rechazó la petición: {resp.stop_details}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("La respuesta de Claude se cortó por longitud")
    texto = next(b.text for b in resp.content if b.type == "text")
    log.info("Claude (%s): %s tokens de entrada, %s de salida", resp.model, resp.usage.input_tokens, resp.usage.output_tokens)
    return json.loads(texto)


def _ollama_url() -> str:
    return os.environ.get("VIGIA_OLLAMA_URL", "http://127.0.0.1:11434")


def _hay_ollama() -> bool:
    try:
        return requests.get(f"{_ollama_url()}/api/tags", timeout=3).ok
    except requests.RequestException:
        return False


def redactar_ollama(hs: dict) -> dict:
    modelo = os.environ.get("VIGIA_OLLAMA_MODELO", "qwen3:8b")
    r = requests.post(f"{_ollama_url()}/api/chat", timeout=1800, json={
        "model": modelo, "stream": False, "format": ESQUEMA, "think": False, "options": {"temperature": 0},
        "messages": [{"role": "system", "content": SISTEMA},
                     {"role": "user", "content": "HECHOS:\n" + json.dumps(_para_llm(hs), ensure_ascii=False, indent=1)}]})
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def _para_llm(hs: dict) -> list[dict]:
    return [{"id": h["id"], "seccion": h["seccion"], "texto": h["texto"]} for h in hs["hechos"]]


def elegir_redactor() -> str:
    pref = os.environ.get("VIGIA_LLM", "auto")
    if pref != "auto":
        return pref
    if _hay_credenciales_claude():
        return "claude"
    if _hay_ollama():
        return "ollama"
    return "plantilla"


# ---------------- validador ----------------
# fechas enteras primero (02-12-2026, 2026-12-02): si no, solo se comprobaría su primer número
_NUM = re.compile(r"(?<![\d\-−])([+\-−]?)(\d{2}-\d{2}-\d{4}|\d{4}-\d{2}-\d{2}|\d+(?:[.,]\d+)*)")
# «de/a» + artículo se contraen («debido al», «a raíz del»): de ahí los \w* finales
_CAUSAL = re.compile(r"\b(porque|debido a\w*|a causa de\w*|a raíz de\w*|por culpa de\w*|caus\w+|provoc\w+|"
                     r"por eso|por ello|impuls\w+|lastr\w+|arrastr\w+|empuj\w+|desencaden\w+|gracias a\w*|"
                     r"como consecuencia|consecuencia de\w*|explica\w*|motiv\w+|llev[óa] a\w*)\b", re.IGNORECASE)
_PREDICCION = re.compile(r"\b(predic\w+|pronostic\w+|anticip\w+|probablemente|previsiblemente|se espera|"
                         r"esperamos|subirá|bajará|caerá|seguirá|recomend\w+|aconsej\w+|conviene|deberías|"
                         r"oportunidad de compra)\b", re.IGNORECASE)
_HISTORICO = re.compile(r"\b(históricamente|suele\w*|tiende\w*|en el pasado|normalmente|por lo general)\b", re.IGNORECASE)
# verbos de precio; «mejora/empeora» no, porque las pruebas hablan de «mejora del ratio» con signo propio
_SUBE = re.compile(r"\b(sub[ieí]\w*|aument\w+|gan[óa]\w*|crec\w+|alza|repunt\w+)\b", re.IGNORECASE)
_BAJA = re.compile(r"\b(baj[óa]\w*|cay\w+|caíd\w+|descend\w+|perdi\w+|retroce\w+|disminu\w+)\b", re.IGNORECASE)


def _numeros(texto: str) -> list[tuple[str, str]]:
    return [(s.replace("-", "−"), n) for s, n in _NUM.findall(texto)]


def validar_frase(frase: dict, por_id: dict) -> list[str]:
    errores = []
    ids = frase.get("hechos") or []
    if not ids:
        return ["no cita ningún hecho"]
    falta = [i for i in ids if i not in por_id]
    if falta:
        return [f"cita hechos inexistentes: {', '.join(falta)}"]
    texto = frase["texto"]
    fuente = " ".join(por_id[i]["texto"] for i in ids)
    permitidos = _numeros(fuente)
    con_signo = {(s, n) for s, n in permitidos}
    digitos = {n for _, n in permitidos}
    for s, n in _numeros(texto):
        if n not in digitos:
            errores.append(f"cifra {s}{n} no está en los hechos citados")
        elif s and (s, n) not in con_signo:
            errores.append(f"signo de {s}{n} distinto al de los hechos")
        elif not s:
            signos = {sg for sg, m in permitidos if m == n}
            if signos == {"−"} and _SUBE.search(texto) and not _BAJA.search(texto):
                errores.append(f"habla de subida con una cifra negativa ({n})")
            if "−" not in signos and signos and _BAJA.search(texto) and not _SUBE.search(texto) and "+" in signos:
                errores.append(f"habla de bajada con una cifra positiva ({n})")
    if _CAUSAL.search(texto):
        errores.append(f"afirma una causa («{_CAUSAL.search(texto).group(0)}»)")
    if _PREDICCION.search(texto):
        errores.append(f"predicción o consejo («{_PREDICCION.search(texto).group(0)}»)")
    if _HISTORICO.search(texto) and not any(i.startswith("P") for i in ids):
        errores.append("relación histórica sin citar una prueba del sistema (P…)")
    return errores


def validar(salida: dict, hs: dict) -> dict:
    por_id = {h["id"]: h for h in hs["hechos"]}
    aceptadas, rechazadas = [], []
    for sec in salida.get("secciones", []):
        buenas = []
        for f in sec.get("frases", []):
            err = validar_frase(f, por_id)
            (rechazadas if err else buenas).append({**f, "errores": err} if err else f)
        if buenas:
            aceptadas.append({"seccion": sec["seccion"], "frases": buenas})
    total = sum(len(s["frases"]) for s in aceptadas) + len(rechazadas)
    citados = {i for s in aceptadas for f in s["frases"] for i in f["hechos"]}
    return {"secciones": aceptadas, "rechazadas": rechazadas, "total": total,
            "tasa_rechazo": len(rechazadas) / total if total else 1.0,
            "hechos_sin_citar": [h["id"] for h in hs["hechos"] if h["id"] not in citados]}


# ---------------- informe ----------------
def generar(redactor: str | None = None, hasta: str | None = None) -> Path:
    hs = H.generar(hasta)
    redactor = redactor or elegir_redactor()
    nota = ""
    try:
        salida = {"claude": redactar_claude, "ollama": redactar_ollama, "plantilla": redactar_plantilla}[redactor](hs)
    except Exception as e:
        log.warning("Redactor %s falló (%s): se usa la plantilla", redactor, e)
        nota = f"El redactor «{redactor}» falló ({e}); informe hecho por plantilla."
        redactor, salida = "plantilla", redactar_plantilla(hs)
    v = validar(salida, hs)
    if redactor != "plantilla" and v["tasa_rechazo"] > MAX_RECHAZO:
        nota = (f"El validador rechazó {len(v['rechazadas'])} de {v['total']} frases de «{redactor}» "
                f"(más del {MAX_RECHAZO:.0%}): informe hecho por plantilla. Las frases rechazadas se listan al final.")
        rech = v["rechazadas"]
        redactor = f"plantilla (tras rechazar {redactor})"
        v = validar(redactar_plantilla(hs), hs)
        v["rechazadas"] = rech
    CARPETA.mkdir(parents=True, exist_ok=True)
    base = CARPETA / f"informe_{hs['semana'][1]}"
    base.with_suffix(".json").write_text(json.dumps({"hechos": hs, "redactor": redactor, "salida_bruta": salida,
                                                     "validacion": v, "nota": nota}, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    pagina = html(hs, v, redactor, nota)
    base.with_suffix(".html").write_text(pagina, encoding="utf-8")
    # la página «último informe» no retrocede: un informe de una semana pasada no pisa uno más reciente
    if base.name >= max(p.stem for p in CARPETA.glob("informe_*.json")):
        ULTIMO.write_text(pagina, encoding="utf-8")
    log.info("Informe semanal %s (%s): %d frases, %d rechazadas", hs["semana"][1], redactor, v["total"],
             len(v["rechazadas"]))
    return base.with_suffix(".html")


def ultimo_domingo() -> str:
    """Último domingo con cierre diario disponible en BTC y ETH: fin de la semana del informe automático."""
    fin = min(H._velas(s).index.max() for s in H.C.SIMBOLOS)
    return str((fin - pd.Timedelta(days=(fin.weekday() + 1) % 7)).date())


def semanal(redactor: str | None = None) -> Path | None:
    """Genera el informe de la última semana cerrada (lunes a domingo) si aún no existe; si existe, None."""
    dom = ultimo_domingo()
    if (CARPETA / f"informe_{dom}.json").exists():
        return None
    return generar(redactor, hasta=dom)


def _enlace(h: dict) -> str:
    e = h.get("enlace")
    if not e:
        return ""
    url = e if e.startswith("http") else (RAIZ / e.split(" ")[0]).as_uri()
    return f"<a href='{escape(url)}'>{escape(e if not e.startswith('http') else 'abrir')}</a>"


def grupo(id_: str) -> str:
    """Subapartado de una frase según el primer hecho que cita (vale igual para la plantilla y para un LLM)."""
    from .temas import NOMBRES
    m = re.fullmatch(r"N([a-z]+)\d*", id_)
    if m and m.group(1) in NOMBRES:
        return NOMBRES[m.group(1)]
    for prefijo, nombre in (("NCOB", "Cobertura"), ("NREG", "Notas oficiales de reguladores"),
                            ("EV", "Versiones de software"), ("E", "Hackeos (DeFiLlama)"),
                            ("P0", "Backtest del conjunto de tendencia"), ("P", "Pruebas de contexto registradas")):
        if id_.startswith(prefijo):
            return nombre
    return ""


def _frase_html(f: dict, por_id: dict) -> str:
    citas = "<sup>" + ", ".join(f"<a href='#h-{escape(i)}'>{escape(i)}</a>" for i in f["hechos"]) + "</sup>"
    # enlace directo a la fuente si la frase cita una sola noticia/nota/versión
    web = [por_id[i]["enlace"] for i in f["hechos"] if str(por_id.get(i, {}).get("enlace") or "").startswith("http")]
    ir = f" <a class='ir' href='{escape(web[0])}' title='abrir la fuente'>↗</a>" if len(web) == 1 else ""
    return escape(f["texto"]) + citas + ir


def _seccion_html(sec: dict, por_id: dict) -> str:
    if sec["seccion"] not in ("noticias", "pruebas"):
        return "<ul>" + "".join(f"<li>{_frase_html(f, por_id)}</li>" for f in sec["frases"]) + "</ul>"
    bloques: list[tuple[str, list[dict]]] = []
    for f in sec["frases"]:
        g = grupo(f["hechos"][0])
        if bloques and bloques[-1][0] == g:
            bloques[-1][1].append(f)
        else:
            bloques.append((g, [f]))
    return "".join((f"<h3>{escape(g)}</h3>" if g else "") + "<ul>" +
                   "".join(f"<li>{_frase_html(f, por_id)}</li>" for f in fs) + "</ul>" for g, fs in bloques)


def html(hs: dict, v: dict, redactor: str, nota: str) -> str:
    titulos = dict(SECCIONES)
    por_id = {h["id"]: h for h in hs["hechos"]}
    cuerpo = [f"<section class='{escape(sec['seccion'])}'><h2>{titulos.get(sec['seccion'], sec['seccion'])}</h2>"
              f"{_seccion_html(sec, por_id)}</section>" for sec in v["secciones"]]
    filas = "".join(f"<tr id='h-{escape(h['id'])}'><td>{escape(h['id'])}</td><td>{escape(h['texto'])}</td>"
                    f"<td>{escape(h['fuente'])}</td><td>{_enlace(h)}</td></tr>" for h in hs["hechos"])
    rech = "".join(f"<li>«{escape(f['texto'])}» → {escape('; '.join(f['errores']))}</li>" for f in v["rechazadas"])
    rech_html = f"<section><h2>Frases rechazadas por el validador</h2><ul>{rech}</ul></section>" if rech else ""
    nota_html = f"<p class='nota'>{escape(nota)}</p>" if nota else ""
    return f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Vigía · informe semanal {hs['semana'][1]}</title>
<style>body{{font:15px/1.6 system-ui,Segoe UI,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1d2433;background:#fafbfc}}
h1{{font-size:1.5rem;margin-bottom:.2rem}} h2{{font-size:1.05rem;margin:0 0 .4rem}}
section{{background:#fff;border:1px solid #e3e7ee;border-radius:10px;padding:.9rem 1.2rem;margin:1rem 0}}
sup a{{font-size:.7rem;color:#1f4fa8;text-decoration:none;margin-left:1px}} .sub{{color:#5b6475;font-size:.85rem}} .nota{{color:#8a5a00}}
table{{border-collapse:collapse;font-size:13px;width:100%}} td{{padding:.3rem .5rem;border-bottom:1px solid #eef1f5;vertical-align:top}}
td:first-child{{font-weight:600;white-space:nowrap}} tr:target{{background:#fff7d6}} a{{color:#1f4fa8}}
ul{{margin:.2rem 0 .6rem;padding-left:1.2rem}} li{{margin:.25rem 0}} h3{{font-size:.9rem;margin:.8rem 0 .1rem;color:#3a4357}}
a.ir{{text-decoration:none;font-size:.85rem}} section.resumen{{border-left:4px solid #1f4fa8}} section.resumen li{{font-size:1.02rem}}</style></head><body>
<h1>Vigía · informe semanal</h1>
<p class="sub">Mercado del {hs['semana'][0]} al {hs['semana'][1]} (cierres diarios UTC) · noticias hasta {hs['noticias_hasta']} UTC ·
redactado por: {escape(redactor)} · {v['total'] - len(v['rechazadas'])} frases validadas, {len(v['rechazadas'])} rechazadas.
Cada frase enlaza a los hechos de los que sale; las cifras y las pruebas las calcula el sistema, no el redactor.
Es un resumen informativo de un sistema que opera en papel: no es asesoría de inversión.</p>{nota_html}
{''.join(cuerpo)}
<section><h2>Hechos y fuentes</h2><table>{filas}</table></section>{rech_html}
</body></html>"""


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(generar())

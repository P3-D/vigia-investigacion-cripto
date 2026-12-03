"""
Vigilancia de Vigía: comprueba que todo lo que debe ocurrir ocurre y detecta operaciones nuevas en papel.

comprobar() es una función pura (recibe el estado y las marcas de tiempo, devuelve {clave: mensaje}) para
poder probarla sin servidor. La bandeja la llama cada 5 minutos y avisa solo cuando un problema aparece o se
resuelve, no en cada comprobación.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config as C

GRACIA_CIERRE = timedelta(minutes=35)   # el cierre de D se procesa a las 00:05 UTC de D+1
MAX_SIN_BINANCE = 300                   # segundos sin mensajes del WebSocket
MAX_SIN_RSS = timedelta(hours=4)
HORA_CAPTURA = (2, 0)                   # a esta hora UTC la captura diaria ya debería haber terminado
MAX_SIN_COPIA = timedelta(days=2)
MIN_LIBRE_GB = 5.0
NOMBRE = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}


def cierre_esperado(ahora: datetime) -> date:
    return (ahora - GRACIA_CIERRE).date() - timedelta(days=1)


def comprobar(estado: dict | None, ahora: datetime, *, captura_ok: str | None, rss_ok: datetime | None,
              copia_ok: datetime | None, gdelt: dict | None = None, libre_gb: float | None = None) -> dict[str, str]:
    p: dict[str, str] = {}
    if estado is None:
        p["servidor"] = "El servidor de Vigía no responde."
    elif estado.get("listo"):
        esperado = cierre_esperado(ahora)
        ultimo = estado.get("ultimo_cierre")
        if ultimo is None or date.fromisoformat(ultimo) < esperado:
            p["cierre"] = (f"Falta procesar el cierre del {esperado:%d-%m} (último: {ultimo or 'ninguno'}). "
                           f"¿Estuvo el PC apagado o sin conexión a las 00:00 UTC?")
        con = estado.get("conexion") or {}
        hace = con.get("ultimo_mensaje_hace")
        if not con.get("binance") or (hace is not None and hace > MAX_SIN_BINANCE):
            p["binance"] = (f"Sin datos de Binance desde hace {hace / 60:.0f} min." if hace is not None
                            else "Sin conexión con Binance.")
    if (ahora.hour, ahora.minute) >= HORA_CAPTURA and captura_ok != ahora.strftime("%Y-%m-%d"):
        p["captura"] = "La captura diaria de contexto (derivados, GitHub, hackeos) no se ha completado hoy."
    if rss_ok is None or ahora - rss_ok > MAX_SIN_RSS:
        p["rss"] = ("Las noticias (RSS) no se capturan desde hace "
                    f"{(ahora - rss_ok).total_seconds() / 3600:.0f} h." if rss_ok else "Las noticias (RSS) aún no se han capturado.")
    if copia_ok is None or ahora - copia_ok > MAX_SIN_COPIA:
        p["copia"] = (f"Última copia de seguridad: {copia_ok:%d-%m %H:%M} UTC." if copia_ok
                      else "No hay ninguna copia de seguridad.")
    if gdelt and gdelt.get("pausa", 0) >= 86400:
        p["gdelt"] = "GDELT lleva más de un día bloqueando las consultas: el relleno histórico está detenido."
    if libre_gb is not None and libre_gb < MIN_LIBRE_GB:
        p["disco"] = f"Quedan {libre_gb:.1f} GB libres en el disco del proyecto."
    return p


def leer_gdelt(raiz: Path = C.RAIZ.parent) -> dict | None:
    ruta = raiz / "data" / "lago" / "gdelt_estado.json"
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def libre_gb(raiz: Path = C.RAIZ.parent) -> float:
    return shutil.disk_usage(raiz).free / 1e9


# ---------------- operaciones en papel ----------------
ESTADO = C.RAIZ.parent / "data" / "bandeja_estado.json"


def _leer_estado(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def operaciones_nuevas(db: Path = C.DB_PATH, ruta_estado: Path = ESTADO, modelo: str = "campeon") -> list[str]:
    """
    Operaciones del sistema oficial posteriores a la última vista (guardada en data/bandeja_estado.json, para
    no perder avisos si el icono estuvo cerrado). La primera vez solo toma nota, no avisa del pasado.
    """
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        filas = con.execute("SELECT id, fecha, symbol, lado, valor_usd, peso_antes, peso_despues, motivo "
                            "FROM operaciones WHERE modelo = ? ORDER BY id", (modelo,)).fetchall()
        maximo = con.execute("SELECT coalesce(max(id), 0) FROM operaciones").fetchone()[0]
    est = _leer_estado(ruta_estado)
    visto = est.get("ultima_operacion_id")
    nuevas = [] if visto is None else [f for f in filas if f[0] > visto]
    if visto != maximo:
        est["ultima_operacion_id"] = maximo
        ruta_estado.write_text(json.dumps(est), encoding="utf-8")
    return [f"{NOMBRE.get(s, s)}: {lado} por {f'{v:,.0f}'.replace(',', '.')} USD, peso {a:.0%} → {d:.0%} "
            f"({motivo}, cierre {fecha})" for _, fecha, s, lado, v, a, d, motivo in nuevas]

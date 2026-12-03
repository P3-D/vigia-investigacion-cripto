"""
Icono de Vigía en la bandeja del sistema (área de iconos ocultos de la barra de tareas).

  .venv\\Scripts\\pythonw.exe -m app.bandeja

- Arranca el servidor de Vigía en este mismo proceso (si no hay ya otro en el puerto 8000; en ese caso
  el icono solo sirve de acceso al que ya corre).
- Clic en el icono → abre el panel en el navegador. Clic derecho → menú.
- El texto al pasar el ratón muestra la exposición objetivo de BTC y ETH y el rendimiento en papel.
- Captura de contexto, con la hora real de descarga (así se acumula historia sin información posterior):
    cada hora   RSS de prensa, reguladores y protocolos (los RSS solo muestran las últimas noticias)
    cada 15 min una consulta a GDELT (relleno histórico a goteo; si GDELT bloquea, pausa de 1 h, 2 h…)
    cada día    pasadas las 00:15 UTC: derivados, GitHub, hackeos y la página de temas
    cada semana tras la captura del lunes: informe semanal de la semana lunes–domingo (contexto.informe)
- Copia de seguridad diaria (app/copias.py) y vigilancia cada 5 min (app/vigilancia.py): avisa cuando un
  problema aparece o se resuelve (cierre sin procesar, Binance sin datos, captura o RSS parados, sin copia,
  GDELT bloqueado, disco lleno) y cuando el sistema oficial hace una operación en papel.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import socket
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

import pystray
import uvicorn
from PIL import Image, ImageDraw

from . import config as C
from . import copias, registro, vigilancia

registro.preparar()
log = logging.getLogger("vigia.bandeja")

URL = f"http://{C.HOST}:{C.PUERTO}"
RAIZ = C.RAIZ.parent
INFORME_SEMANAL = RAIZ / "resultados" / "informe_semanal.html"
INFORMES = {"Informe semanal": INFORME_SEMANAL,
            "Noticias y temas (últimos 7 días)": RAIZ / "resultados" / "contexto_temas.html",
            "Pruebas de derivados (Fase 1)": RAIZ / "resultados" / "contexto_derivados.html",
            "Pruebas de texto y eventos (Fase 3)": RAIZ / "resultados" / "contexto_texto.html"}
PAGINA_TEMAS = INFORMES["Noticias y temas (últimos 7 días)"]
LOG = registro.LOG
COLORES = {"invertido": (38, 166, 91), "caja": (120, 130, 145), "arrancando": (214, 150, 30), "caido": (200, 60, 60)}


def _corto(texto: str, n: int = 250) -> str:
    """Windows corta los globos de aviso hacia los 256 caracteres."""
    return texto if len(texto) <= n else texto[: n - 1] + "…"


def puerto_ocupado() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((C.HOST, C.PUERTO)) == 0


def imagen(estado: str) -> Image.Image:
    """Icono 64×64: fondo redondeado con una línea de tendencia del color del estado."""
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(24, 30, 42, 255))
    color = COLORES.get(estado, COLORES["caja"]) + (255,)
    d.line([(12, 46), (24, 36), (33, 41), (51, 18)], fill=color, width=7, joint="curve")
    d.polygon([(52, 12), (54, 26), (42, 19)], fill=color)
    return im


def leer_estado() -> dict | None:
    try:
        with urllib.request.urlopen(f"{URL}/api/estado", timeout=5) as r:
            return json.load(r)
    except Exception:
        return None


def resumen(e: dict | None) -> tuple[str, str]:
    """(estado para el color, texto del icono; Windows corta en 127 caracteres)."""
    if e is None:
        return "caido", "Vigía · sin conexión con el servidor"
    if not e.get("listo"):
        return "arrancando", "Vigía · " + str(e.get("mensaje", "arrancando…"))[:100]
    of = e.get("oficial", {})
    partes = [f"{s[:3]} {d['objetivo']:.0%}" for s, d in of.items()]
    cart = e.get("carteras", {}).get("campeon")
    rend = f" · papel {cart['rendimiento']:+.1%}" if cart else ""
    invertido = any(d["objetivo"] > 0 for d in of.values())
    return ("invertido" if invertido else "caja"), f"Vigía · objetivo {' · '.join(partes)}{rend}"


class Bandeja:
    def __init__(self):
        self.servidor: uvicorn.Server | None = None
        self.hilo_servidor: threading.Thread | None = None
        self.parar = threading.Event()
        self.ultima_captura: str | None = None
        self.ultimo_rss = 0.0
        self.ultimo_intento = -1e9
        self.ultimo_gdelt = -1e9
        self.gdelt_activo = False
        self.capturando = False
        self.redactando = False
        self.rss_ok: datetime | None = None
        self.copiando = False
        self.intento_copia = -1e9
        self.copia_ok = copias.ultima()
        self.problemas: dict[str, str] = {}
        self.ultima_vigilancia = time.monotonic()  # primera comprobación a los 5 min de arrancar
        informes = pystray.Menu(*[
            pystray.MenuItem(nombre, (lambda r: lambda *_: webbrowser.open(r.as_uri()))(ruta),
                             enabled=(lambda r: lambda _: r.exists())(ruta))
            for nombre, ruta in INFORMES.items()])
        self.icono = pystray.Icon("vigia", imagen("arrancando"), "Vigía · arrancando…", menu=pystray.Menu(
            pystray.MenuItem("Abrir Vigía", self.abrir, default=True),
            pystray.MenuItem("Contexto", informes),
            pystray.MenuItem("Capturar datos de contexto ahora", self.capturar_ahora,
                             enabled=lambda _: not self.capturando),
            pystray.MenuItem("Generar informe semanal ahora", self.informe_ahora,
                             enabled=lambda _: not self.redactando),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Estado del sistema", self.mostrar_estado),
            pystray.MenuItem("Hacer copia de seguridad ahora", self.copia_ahora, enabled=lambda _: not self.copiando),
            pystray.MenuItem("Abrir carpeta de copias", lambda: os.startfile(copias.destino())
                             if copias.destino().exists() else None),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Abrir carpeta del proyecto", lambda: os.startfile(RAIZ)),
            pystray.MenuItem("Ver registro", lambda: os.startfile(LOG) if LOG.exists() else None),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Salir (detiene Vigía)", self.salir),
        ))

    # --- servidor ---
    def arrancar_servidor(self) -> None:
        if puerto_ocupado():
            log.info("Ya hay un Vigía en %s: el icono solo da acceso a él", URL)
            return
        from .servidor import crear_app
        self.servidor = uvicorn.Server(uvicorn.Config(crear_app(), host=C.HOST, port=C.PUERTO, log_level="info"))
        self.hilo_servidor = threading.Thread(target=self.servidor.run, name="servidor", daemon=True)
        self.hilo_servidor.start()
        log.info("Servidor de Vigía arrancado desde la bandeja en %s", URL)

    # --- acciones del menú ---
    def abrir(self, *_):
        webbrowser.open(URL)

    def capturar_ahora(self, *_):
        threading.Thread(target=self.capturar, args=(True,), daemon=True).start()

    def mostrar_estado(self, *_):
        self.vigilar(leer_estado(), avisar=False)
        copia = f"Última copia: {self.copia_ok:%d-%m %H:%M} UTC." if self.copia_ok else "Sin copias aún."
        if self.problemas:
            self.icono.notify(_corto(" · ".join(self.problemas.values()) + " " + copia), "Vigía · revisar")
        else:
            self.icono.notify(f"Todo en orden. {copia}", "Vigía · estado")

    def copia_ahora(self, *_):
        threading.Thread(target=self.copiar, args=(True,), name="copia", daemon=True).start()

    def copiar(self, avisar: bool = False) -> None:
        if self.copiando:
            return
        self.copiando = True
        self.icono.update_menu()
        try:
            ruta = copias.hacer_copia()
            self.copia_ok = copias.ultima()
            if avisar:
                self.icono.notify(f"Copia guardada en {ruta}", "Vigía · copia de seguridad")
        except Exception as e:
            log.exception("Fallo en la copia de seguridad")
            self.icono.notify(_corto(f"No se pudo hacer la copia de seguridad: {e}"), "Vigía · copia de seguridad")
        finally:
            self.copiando = False
            self.icono.update_menu()

    def vigilar(self, estado: dict | None, avisar: bool = True) -> None:
        """Avisa solo de lo que cambia: problemas nuevos, problemas resueltos y operaciones nuevas."""
        ahora = datetime.now(timezone.utc)
        nuevos = vigilancia.comprobar(estado, ahora, captura_ok=self.ultima_captura, rss_ok=self.rss_ok,
                                      copia_ok=self.copia_ok, gdelt=vigilancia.leer_gdelt(),
                                      libre_gb=vigilancia.libre_gb())
        aparecen = [m for k, m in nuevos.items() if k not in self.problemas]
        resueltos = [k for k in self.problemas if k not in nuevos]
        for m in aparecen:
            log.warning("Vigilancia: %s", m)
        for k in resueltos:
            log.info("Vigilancia: resuelto (%s)", k)
        self.problemas = nuevos
        if avisar and aparecen:
            self.icono.notify(_corto(" · ".join(aparecen)), "Vigía · revisar")
        elif avisar and resueltos and not nuevos:
            self.icono.notify("Todo vuelve a estar en orden.", "Vigía · estado")
        try:
            ops = vigilancia.operaciones_nuevas()
        except Exception:
            log.exception("No se pudieron leer las operaciones")
            ops = []
        for o in ops:
            log.info("Operación en papel: %s", o)
        if ops:
            self.icono.notify(_corto(" · ".join(ops)), "Vigía · operación en papel")

    def informe_ahora(self, *_):
        threading.Thread(target=self.informe, args=(False,), name="informe", daemon=True).start()

    def informe(self, solo_semana_cerrada: bool) -> None:
        """Semana cerrada (automático, una vez por semana) o los 7 días hasta el último cierre (menú)."""
        if self.redactando:
            return
        self.redactando = True
        self.icono.update_menu()
        try:
            from contexto import informe
            ruta = informe.semanal() if solo_semana_cerrada else informe.generar()
            if ruta is not None:
                log.info("Informe semanal: %s", ruta)
                self.icono.notify("Informe semanal listo (menú Contexto → Informe semanal).", "Vigía · informe")
                if not solo_semana_cerrada:
                    webbrowser.open(INFORME_SEMANAL.as_uri())
        except Exception as e:
            log.exception("Fallo al generar el informe semanal")
            if not solo_semana_cerrada:
                self.icono.notify(f"No se pudo generar el informe: {e}", "Vigía · informe")
        finally:
            self.redactando = False
            self.icono.update_menu()

    def salir(self, *_):
        self.parar.set()
        if self.servidor is not None:
            self.servidor.should_exit = True
            if self.hilo_servidor:
                self.hilo_servidor.join(timeout=10)
        self.icono.stop()

    # --- tareas de fondo ---
    def capturar(self, avisar: bool = False) -> None:
        if self.capturando:
            return
        self.capturando = True
        self.icono.update_menu()
        try:
            from contexto import derivados, temas, texto
            filas = derivados.actualizar()
            log.info("Captura de derivados: %s", filas)
            txt = texto.actualizar()
            self.ultimo_rss = time.monotonic()
            self.rss_ok = datetime.now(timezone.utc)
            log.info("Captura de texto: %s", txt)
            temas.informe_html(PAGINA_TEMAS)
            self.ultima_captura = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            threading.Thread(target=self.informe, args=(True,), name="informe", daemon=True).start()
            if avisar:
                nuevos = sum(v for v in txt["rss"].values())
                self.icono.notify(f"{sum(filas.values())} datos de derivados y {nuevos} noticias nuevas.", "Vigía · contexto")
        except Exception as e:
            log.exception("Fallo en la captura de contexto")
            if avisar:
                self.icono.notify(f"No se pudo capturar: {e}", "Vigía · contexto")
        finally:
            self.capturando = False
            self.icono.update_menu()

    def bucle(self) -> None:
        """Actualiza icono y texto cada 30 s; captura contexto una vez al día pasadas las 00:15 UTC."""
        while not self.parar.is_set():
            e = leer_estado()
            estado, texto = resumen(e)
            self.icono.icon = imagen(estado)
            if time.monotonic() - self.ultima_vigilancia > 300:
                self.ultima_vigilancia = time.monotonic()
                try:
                    self.vigilar(e)
                except Exception:
                    log.exception("Fallo en la vigilancia")
            if self.problemas:
                texto = f"⚠ {len(self.problemas)} aviso(s) · " + texto.removeprefix("Vigía · ")
            self.icono.title = texto[:127]
            ahora = datetime.now(timezone.utc)
            if (not self.copiando and (self.copia_ok is None or ahora - self.copia_ok > timedelta(hours=20))
                    and time.monotonic() - self.intento_copia > 3600):  # si falla, reintenta en una hora
                self.intento_copia = time.monotonic()
                threading.Thread(target=self.copiar, name="copia", daemon=True).start()
            hoy = ahora.strftime("%Y-%m-%d")
            if (self.ultima_captura != hoy and (ahora.hour, ahora.minute) >= (0, 15) and not self.capturando
                    and time.monotonic() - self.ultimo_intento > 3600):  # si falla, reintenta en una hora
                self.ultimo_intento = time.monotonic()
                threading.Thread(target=self.capturar, name="captura", daemon=True).start()
            elif time.monotonic() - self.ultimo_rss > 3600 and not self.capturando:
                self.capturar_rss()
            if time.monotonic() - self.ultimo_gdelt > 900 and not self.gdelt_activo:
                self.ultimo_gdelt = time.monotonic()
                threading.Thread(target=self.gotear_gdelt, name="gdelt", daemon=True).start()
            self.parar.wait(30)

    def gotear_gdelt(self) -> None:
        """Una consulta a GDELT cada 15 min (relleno histórico y días nuevos); GDELT castiga si se insiste."""
        self.gdelt_activo = True
        try:
            from contexto import gdelt
            r = gdelt.goteo()
            if not r.startswith("en pausa") and r != "al día":
                log.info("GDELT: %s", r)
        except Exception:
            log.exception("Fallo en el goteo de GDELT")
        finally:
            self.gdelt_activo = False

    def capturar_rss(self) -> None:
        self.ultimo_rss = time.monotonic()
        try:
            from contexto import texto
            log.info("RSS: %s", texto.capturar_rss())
            self.rss_ok = datetime.now(timezone.utc)
        except Exception:
            log.exception("Fallo al capturar RSS")

    def correr(self) -> None:
        def al_mostrar(icono):
            icono.visible = True
            self.arrancar_servidor()
            threading.Thread(target=self.bucle, name="bucle", daemon=True).start()
        self.icono.run(setup=al_mostrar)


def una_sola_copia() -> bool:
    """Mutex con nombre de Windows: impide dos iconos de Vigía a la vez."""
    global _MUTEX
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _MUTEX = k32.CreateMutexW(None, False, "Local\\VigiaDeTendenciaBandeja")  # vive mientras viva el proceso
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


_MUTEX = None


if __name__ == "__main__":
    if not una_sola_copia():
        log.info("Ya hay un icono de Vigía en la bandeja: no se abre otro")
        webbrowser.open(URL)
    else:
        Bandeja().correr()
        time.sleep(0.5)

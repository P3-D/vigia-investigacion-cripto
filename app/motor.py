"""
Motor en tiempo real.

Ciclo de vida:
  1. Sincroniza velas diarias (Binance) y tipos del Tesoro → SQLite.
  2. Simulación histórica desde 2018 con el mismo código que opera en vivo (contexto y entrenamiento
     del retador con toda la historia).
  3. Primer arranque: crea carteras en papel y entra al precio actual con las señales del último cierre.
     Arranques posteriores: recupera el estado y procesa los cierres que se perdieron mientras estaba apagado.
  4. En vivo: precios por WebSocket; cada pocos segundos calcula la señal provisional ("si cerrara ahora");
     al cierre diario (00:00 UTC) decide, opera en papel, entrena al retador y guarda todo.
"""
from __future__ import annotations

import asyncio
import bisect
import copy
import json
import logging
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import binance
from . import config as C
from .cartera import Cartera
from .db import DB
from .estrategia import HORIZONTES, NOMBRES, PREDICTORES, Aprendiz, calcular, predicciones, resumen_acierto

log = logging.getLogger("vigia.motor")
MODELOS = ("campeon", "retador", "mantener")


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hoy_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def dia_siguiente(fecha: str) -> str:
    return (datetime.strptime(fecha, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")


def metricas_curva(fechas: list[str], valores: list[float]) -> dict:
    v = pd.Series(valores, index=pd.to_datetime(fechas))
    if len(v) < 2:
        return {}
    r = v.pct_change().dropna()
    anios = max((v.index[-1] - v.index[0]).days, 1) / 365
    dd = float((v / v.cummax() - 1).min())
    return {"cagr": float((v.iloc[-1] / v.iloc[0]) ** (1 / anios) - 1), "max_dd": dd,
            "vol": float(r.std() * np.sqrt(365)), "total": float(v.iloc[-1] / v.iloc[0] - 1)}


class Motor:
    def __init__(self, db_path=C.DB_PATH, fuente=binance, simbolos=None):
        self.db = DB(db_path)
        self.fuente = fuente
        self.simbolos = simbolos or C.SIMBOLOS
        self.datos: dict[str, pd.DataFrame] = {}
        self.tablas: dict[str, pd.DataFrame] = {}
        self.tbill: dict[str, float] = {}
        self._meses: list[str] = []
        self.precios: dict[str, dict] = {}
        self.ws_ok = False
        self.ultimo_msg: float | None = None
        self.vivo: dict | None = None
        self.sim: dict | None = None
        self.oyentes = []
        self.lock = asyncio.Lock()
        self._prov_cache: tuple[float, dict] | None = None
        self._arr: dict[str, dict] = {}
        self.pred: dict[str, dict] = {}
        self._pred_cache: tuple[str, dict] | None = None

    # ------------------------------------------------------------------ datos
    def rf_dia(self, fecha: str) -> float:
        if not self._meses:
            return 0.0
        i = bisect.bisect_right(self._meses, fecha[:7]) - 1
        return self.tbill[self._meses[max(i, 0)]] / 365

    def sincronizar_datos(self) -> int:
        """Descarga lo que falte. Devuelve el número de velas nuevas."""
        tb = self.db.tbill()
        mes_reciente = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m")
        if not tb or max(tb) < mes_reciente:
            try:
                self.db.guardar_tbill(self.fuente.tbill_mensual())
            except Exception as e:  # el Tesoro puede fallar: se usa el último tipo conocido
                log.warning("No se pudo actualizar el tipo del Tesoro: %s", e)
        self.tbill = self.db.tbill()
        self._meses = sorted(self.tbill)
        nuevas = 0
        for s in self.simbolos:
            prev = self.db.velas(s)
            desde = C.HISTORIA_DESDE if prev.empty else dia_siguiente(prev.index[-1])
            if desde < hoy_utc():
                df = self.fuente.velas_diarias(s, desde)
                if len(df):
                    self.db.guardar_velas(s, df)
                    nuevas += len(df)
            self.datos[s] = self.db.velas(s)
            self.tablas[s] = calcular(self.datos[s].close)
            self.pred[s] = predicciones(self.datos[s].close, self.tablas[s].conjunto)
            self._preparar(s)
        return nuevas

    def _preparar(self, s: str) -> None:
        """Copia en arrays de numpy para que el paso diario (y la simulación) sea rápido."""
        t, d = self.tablas[s], self.datos[s]
        self._arr[s] = {"pos": {f: i for i, f in enumerate(d.index)}, "close": d.close.to_numpy(float),
                        "S": t[NOMBRES].to_numpy(float), "obj": t.objetivo.to_numpy(float),
                        "esc": t.escala.to_numpy(float), "conj": t.conjunto.to_numpy(float), "vol": t.vol.to_numpy(float)}

    def fechas_comunes(self) -> list[str]:
        idx = None
        for s in self.simbolos:
            idx = self.datos[s].index if idx is None else idx.intersection(self.datos[s].index)
        return sorted(idx)

    # ------------------------------------------------------------------ un día de la estrategia
    def _paso(self, fecha: str, carteras: dict, aprendices: dict, ops: list | None, motivo: str,
              ts: str | None = None, primer_dia=False) -> dict:
        """Procesa el cierre de `fecha`: entrena aprendices, decide y (si hay carteras) opera en papel."""
        rf = self.rf_dia(fecha)
        decision = {}
        for s in self.simbolos:
            a = self._arr[s]
            i = a["pos"][fecha]
            close = float(a["close"][i])
            if i > 0:
                aprendices[s].actualizar(a["S"][i - 1], close / a["close"][i - 1] - 1, rf)
            obj_c = 0.0 if np.isnan(a["obj"][i]) else float(a["obj"][i])
            e_r = aprendices[s].exposicion(a["S"][i])
            obj_r = 0.0 if (np.isnan(e_r) or np.isnan(a["esc"][i])) else e_r * float(a["esc"][i])
            decision[s] = {"precio": close, "objetivo": obj_c, "objetivo_reto": obj_r, "conjunto": float(a["conj"][i]),
                           "vol": float(a["vol"][i]), "escala": float(a["esc"][i]),
                           "senales": dict(zip(NOMBRES, a["S"][i].tolist()))}
        if carteras:
            if not primer_dia:
                for cart in carteras.values():
                    cart.devengar(rf)
            for s, dec in decision.items():
                for modelo, obj, umbral in (("campeon", dec["objetivo"], C.UMBRAL),
                                            ("retador", dec["objetivo_reto"], C.UMBRAL),
                                            ("mantener", 1.0, 0.5)):
                    op = carteras[modelo].rebalancear(s, obj, dec["precio"], umbral, C.COSTE)
                    if op and ops is not None:
                        ops.append({**op, "modelo": modelo, "fecha": fecha, "ts": ts or fecha, "motivo": motivo})
        return decision

    def simulacion_historica(self) -> dict:
        aprendices = {s: Aprendiz() for s in self.simbolos}
        carteras = {m: Cartera.nueva(m, C.CAPITAL_INICIAL, self.simbolos) for m in MODELOS}
        fechas, curvas, ops = [], {m: [] for m in MODELOS}, []
        primero = True
        for f in self.fechas_comunes():
            if f < C.INICIO_SIMULACION:
                self._paso(f, {}, aprendices, None, "")  # solo entrena al retador
                continue
            dec = self._paso(f, carteras, aprendices, ops, "simulación", primer_dia=primero)
            primero = False
            precios = {s: dec[s]["precio"] for s in self.simbolos}
            fechas.append(f)
            for m in MODELOS:
                curvas[m].append(carteras[m].valor(precios))
        return {"fechas": fechas, "curvas": curvas, "ops": ops, "aprendices": aprendices,
                "metricas": {m: metricas_curva(fechas, curvas[m]) for m in MODELOS},
                "costes": {m: carteras[m].costes for m in MODELOS}}

    # ------------------------------------------------------------------ estado en vivo
    def guardar_estado(self) -> None:
        v = self.vivo
        self.db.set("estado", {"inicio": v["inicio"], "ultimo_cierre": v["ultimo_cierre"],
                               "entrada_pendiente": v["entrada_pendiente"],
                               "carteras": {m: c.a_dict() for m, c in v["carteras"].items()},
                               "aprendices": {s: a.a_dict() for s, a in v["aprendices"].items()}})

    def _guardar_ops(self, ops: list[dict]) -> None:
        self.db.ejecutar(
            "INSERT INTO operaciones (ts, fecha, modelo, symbol, lado, valor_usd, precio, coste, peso_antes, "
            "peso_despues, motivo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(o["ts"], o["fecha"], o["modelo"], o["symbol"], o["lado"], o["valor_usd"], o["precio"], o["coste"],
              o["peso_antes"], o["peso_despues"], o["motivo"]) for o in ops], muchos=True)

    def _guardar_foto(self, clave_fecha: str, precios: dict[str, float]) -> None:
        filas = []
        for m, c in self.vivo["carteras"].items():
            det = {s: {"valor": mg.valor(precios[s]), "peso": mg.peso(precios[s]), "cantidad": mg.cantidad,
                       "caja": mg.caja} for s, mg in c.mangas.items()}
            filas.append((clave_fecha, m, c.valor(precios), json.dumps(det)))
        self.db.ejecutar("INSERT OR REPLACE INTO carteras VALUES (?, ?, ?, ?)", filas, muchos=True)

    def iniciar_estado(self) -> None:
        guardado = self.db.get("estado")
        fechas = self.fechas_comunes()
        if guardado is None:
            self.vivo = {"inicio": ahora_iso(), "ultimo_cierre": fechas[-1], "entrada_pendiente": True,
                         "carteras": {m: Cartera.nueva(m, C.CAPITAL_INICIAL, self.simbolos) for m in MODELOS},
                         "aprendices": copy.deepcopy(self.sim["aprendices"])}
            self.db.evento(ahora_iso(), "inicio",
                           f"Primer arranque. Retador entrenado con {self.sim['aprendices'][self.simbolos[0]].dias} días "
                           f"de historia. Carteras en papel de {C.CAPITAL_INICIAL:,.0f} USD.")
        else:
            self.vivo = {"inicio": guardado["inicio"], "ultimo_cierre": guardado["ultimo_cierre"],
                         "entrada_pendiente": guardado.get("entrada_pendiente", False),
                         "carteras": {m: Cartera.de_dict(c) for m, c in guardado["carteras"].items()},
                         "aprendices": {s: Aprendiz.de_dict(a) for s, a in guardado["aprendices"].items()}}
            self.db.evento(ahora_iso(), "reinicio", f"Estado recuperado. Último cierre procesado: {guardado['ultimo_cierre']}.")

    def entrada_inicial(self) -> None:
        """Primer arranque: posiciona las carteras al precio actual según la señal del último cierre."""
        v = self.vivo
        f = v["ultimo_cierre"]
        ts = ahora_iso()
        ops = []
        precios = {s: self.precios[s]["precio"] for s in self.simbolos}
        for s in self.simbolos:
            fila = self.tablas[s].loc[f]
            obj_c = 0.0 if pd.isna(fila.objetivo) else float(fila.objetivo)
            e_r = v["aprendices"][s].exposicion(fila[NOMBRES].to_numpy(float))
            obj_r = 0.0 if np.isnan(e_r) else e_r * float(fila.escala)
            for modelo, obj in (("campeon", obj_c), ("retador", obj_r), ("mantener", 1.0)):
                op = v["carteras"][modelo].rebalancear(s, obj, precios[s], 0.0, C.COSTE)
                if op:
                    ops.append({**op, "modelo": modelo, "fecha": hoy_utc(), "ts": ts, "motivo": "entrada inicial"})
        self._guardar_ops(ops)
        self._guardar_foto(ts, precios)
        v["entrada_pendiente"] = False
        self.guardar_estado()
        self.db.evento(ts, "operacion", f"Entrada inicial al precio de mercado: {len(ops)} operaciones en papel.")

    def ponerse_al_dia(self) -> list[str]:
        """Procesa todos los cierres posteriores al último procesado. Devuelve las fechas procesadas."""
        v = self.vivo
        hechas = []
        for f in self.fechas_comunes():
            if f <= v["ultimo_cierre"]:
                continue
            ts = ahora_iso()
            tarde = f < (datetime.now(timezone.utc) - timedelta(days=1, minutes=10)).strftime("%Y-%m-%d")
            ops: list = []
            dec = self._paso(f, v["carteras"], v["aprendices"], ops, "cierre recuperado" if tarde else "cierre diario", ts)
            precios = {s: d["precio"] for s, d in dec.items()}
            self._guardar_ops(ops)
            self._guardar_foto(f, precios)
            self.db.ejecutar(
                "INSERT OR REPLACE INTO decisiones VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(f, s, d["conjunto"], d["vol"], d["escala"], d["objetivo"], d["objetivo_reto"], json.dumps(d["senales"]))
                 for s, d in dec.items()], muchos=True)
            v["ultimo_cierre"] = f
            hechas.append(f)
            resumen = ", ".join(f"{s[:3]} {d['objetivo']:.0%}" for s, d in dec.items())
            self.db.evento(ts, "cierre", f"Cierre {f}{' (recuperado)' if tarde else ''}: objetivo {resumen}; "
                                         f"{len(ops)} operaciones en papel. Retador actualizado.")
        if hechas:
            self.guardar_estado()
        return hechas

    # ------------------------------------------------------------------ ciclo asíncrono
    async def iniciar(self) -> None:
        await asyncio.to_thread(self.sincronizar_datos)
        self.sim = await asyncio.to_thread(self.simulacion_historica)
        self.iniciar_estado()
        hechas = self.ponerse_al_dia()
        if hechas:
            log.info("Cierres recuperados: %s", hechas)
        self.precios = await asyncio.to_thread(self.fuente.precios_actuales, self.simbolos)
        if self.vivo["entrada_pendiente"]:
            self.entrada_inicial()
        log.info("Motor listo. Último cierre: %s", self.vivo["ultimo_cierre"])

    async def al_cerrar_dia(self) -> None:
        async with self.lock:
            if dia_siguiente(self.vivo["ultimo_cierre"]) >= hoy_utc():
                return  # ya procesado
            await asyncio.to_thread(self.sincronizar_datos)
            self.sim = await asyncio.to_thread(self.simulacion_historica)
            hechas = self.ponerse_al_dia()
            self._prov_cache = None
        if hechas:
            await self._notificar({"tipo": "cierre", "fechas": hechas})

    async def _notificar(self, evento: dict) -> None:
        for f in list(self.oyentes):
            try:
                await f(evento)
            except Exception as e:
                log.warning("Oyente falló: %s", e)

    async def _al_mensaje(self, m: dict) -> None:
        self.ultimo_msg = time.time()
        d = m.get("data", {})
        s = d.get("s")
        if s not in self.simbolos:
            return
        if d.get("e") == "24hrMiniTicker":
            c, o = float(d["c"]), float(d["o"])
            self.precios[s] = {"precio": c, "apertura_24h": o, "cambio_24h": c / o - 1, "ts": d["E"]}
        elif d.get("e") == "kline" and d["k"].get("x"):
            asyncio.create_task(self.al_cerrar_dia())

    async def _al_cambiar_ws(self, ok: bool) -> None:
        if ok != self.ws_ok:
            self.db.evento(ahora_iso(), "conexion", "Conectado a Binance en tiempo real" if ok else "Conexión con Binance perdida; reintentando")
        self.ws_ok = ok

    async def correr(self) -> None:
        streams = [f"{s.lower()}@miniTicker" for s in self.simbolos] + [f"{s.lower()}@kline_1d" for s in self.simbolos]
        await asyncio.gather(binance.escuchar(streams, self._al_mensaje, self._al_cambiar_ws), self._vigilante())

    async def _vigilante(self) -> None:
        """Red de seguridad: si se perdió el mensaje de cierre, lo detecta y procesa por REST."""
        while True:
            await asyncio.sleep(30)
            try:
                if self.vivo and dia_siguiente(self.vivo["ultimo_cierre"]) < hoy_utc():
                    await self.al_cerrar_dia()
                if not self.ws_ok or (self.ultimo_msg and time.time() - self.ultimo_msg > 60):
                    self.precios.update(await asyncio.to_thread(self.fuente.precios_actuales, self.simbolos))
            except Exception as e:
                log.warning("Vigilante: %s", e)

    # ------------------------------------------------------------------ vistas para la API
    def provisional(self) -> dict:
        """Señal 'si el día cerrara ahora' con el precio en vivo como cierre de hoy."""
        if self._prov_cache and time.time() - self._prov_cache[0] < 3:
            return self._prov_cache[1]
        out = {}
        hoy = hoy_utc()
        for s in self.simbolos:
            p = self.precios.get(s, {}).get("precio")
            if p is None:
                continue
            serie = self.datos[s].close.copy()
            serie.loc[hoy] = p
            t = calcular(serie).iloc[-1]
            apr = copy.deepcopy(self.vivo["aprendices"][s])
            apr.actualizar(self.tablas[s][NOMBRES].iloc[-1].to_numpy(float), p / serie.iloc[-2] - 1, self.rf_dia(hoy))
            e_r = apr.exposicion(t[NOMBRES].to_numpy(float))
            man = self.vivo["carteras"]["campeon"].mangas[s]
            peso = man.peso(p)
            obj = float(t.objetivo)
            accion = "comprar" if obj - peso >= C.UMBRAL else "vender" if (peso - obj >= C.UMBRAL or (obj == 0 and peso > 0)) else "mantener"
            out[s] = {"conjunto": float(t.conjunto), "vol": float(t.vol), "escala": float(t.escala), "objetivo": obj,
                      "objetivo_reto": float(e_r * t.escala), "senales": {n: int(t[n]) for n in NOMBRES},
                      "peso_actual": peso, "accion": accion}
        self._prov_cache = (time.time(), out)
        return out

    def estado(self) -> dict:
        v = self.vivo
        ahora = datetime.now(timezone.utc)
        manana = (ahora + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        precios = {s: self.precios[s]["precio"] for s in self.simbolos if s in self.precios}
        oficial = {}
        for s in self.simbolos:
            f = v["ultimo_cierre"]
            fila = self.tablas[s].loc[f]
            e_r = v["aprendices"][s].exposicion(fila[NOMBRES].to_numpy(float))
            oficial[s] = {"fecha": f, "conjunto": float(fila.conjunto), "vol": float(fila.vol), "escala": float(fila.escala),
                          "objetivo": float(fila.objetivo), "objetivo_reto": float(e_r * fila.escala),
                          "senales": {n: int(fila[n]) for n in NOMBRES}}
        carteras = {}
        if len(precios) == len(self.simbolos):
            for m, c in v["carteras"].items():
                valor = c.valor(precios)
                carteras[m] = {"valor": valor, "rendimiento": valor / C.CAPITAL_INICIAL - 1, "costes": c.costes,
                               "mangas": {s: {"valor": mg.valor(precios[s]), "peso": mg.peso(precios[s]),
                                              "cantidad": mg.cantidad, "caja": mg.caja} for s, mg in c.mangas.items()}}
        aprend = {s: {"dias": a.dias, "pesos": dict(zip(NOMBRES, a.pesos().round(4).tolist()))}
                  for s, a in v["aprendices"].items()}
        return {"ahora": ahora.isoformat(timespec="seconds"), "cierre_en_seg": int((manana - ahora).total_seconds()),
                "conexion": {"binance": self.ws_ok, "ultimo_mensaje_hace": None if self.ultimo_msg is None else round(time.time() - self.ultimo_msg, 1)},
                "precios": self.precios, "oficial": oficial, "provisional": self.provisional(), "carteras": carteras,
                "inicio": v["inicio"], "ultimo_cierre": v["ultimo_cierre"], "aprendizaje": aprend,
                "prediccion": self.prediccion(),
                "config": {"vol_objetivo": C.VOL_OBJETIVO, "umbral": C.UMBRAL, "coste": C.COSTE, "capital": C.CAPITAL_INICIAL}}

    def prediccion(self) -> dict:
        """Predicciones del último cierre (a 1, 7 y 30 días) y % de acierto por día/semana/mes/en vivo/global."""
        f = self.vivo["ultimo_cierre"]
        clave = f + self.vivo["inicio"]
        if self._pred_cache and self._pred_cache[0] == clave:
            return self._pred_cache[1]
        desde_vivo = self.vivo["inicio"][:10]
        out = {"fecha": f, "desde_vivo": desde_vivo, "global_desde": C.INICIO_SIMULACION, "activos": {}}
        for s in self.simbolos:
            hoy, acierto = {}, {}
            for k in PREDICTORES:
                hoy[k] = {}
                for h, n in HORIZONTES.items():
                    fila = self.pred[s][k][h].loc[f]
                    hoy[k][h] = {"pred": None if np.isnan(fila.pred) else ("sube" if fila.pred == 1 else "baja"),
                                 "p": float(fila.p), "confianza": float(fila.confianza),
                                 "resuelve": (pd.Timestamp(f) + pd.Timedelta(days=n)).strftime("%Y-%m-%d")}
                acierto[k] = resumen_acierto(self.pred[s][k], f, C.INICIO_SIMULACION, desde_vivo)
            out["activos"][s] = {"hoy": hoy, "acierto": acierto}
        self._pred_cache = (clave, out)
        return out

    def historial(self) -> dict:
        filas = self.db.consultar("SELECT fecha, modelo, valor FROM carteras ORDER BY fecha")
        vivo: dict[str, list] = {m: [] for m in MODELOS}
        for r in filas:
            vivo[r["modelo"]].append([r["fecha"], r["valor"]])
        ops = self.db.consultar("SELECT ts, fecha, modelo, symbol, lado, valor_usd, precio, coste, peso_antes, "
                                "peso_despues, motivo FROM operaciones ORDER BY id DESC LIMIT 300")
        eventos = self.db.consultar("SELECT ts, tipo, mensaje FROM eventos ORDER BY id DESC LIMIT 100")
        sim = self.sim
        return {"vivo": vivo, "operaciones": ops, "eventos": eventos,
                "simulacion": {"fechas": sim["fechas"], "curvas": sim["curvas"], "metricas": sim["metricas"],
                               "costes": sim["costes"],
                               "ops": [{k: o[k] for k in ("fecha", "modelo", "symbol", "lado", "valor_usd", "precio",
                                                          "peso_antes", "peso_despues")}
                                       for o in sim["ops"] if o["modelo"] == "campeon"]}}

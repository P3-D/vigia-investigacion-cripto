"""Servidor local: panel web, API REST y WebSocket con el estado en vivo."""
from __future__ import annotations

import asyncio
import logging
import math
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import binance
from . import config as C
from .motor import Motor

log = logging.getLogger("vigia.servidor")


def limpio(x):
    """JSON válido: NaN/inf → null y tipos de numpy → Python."""
    if isinstance(x, dict):
        return {str(k): limpio(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [limpio(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x


def crear_app(motor: Motor | None = None, en_vivo: bool = True) -> FastAPI:
    motor = motor or Motor()
    clientes: set[WebSocket] = set()
    estado_arranque = {"listo": False, "mensaje": "Descargando historial y preparando la estrategia…"}

    async def enviar_todos(msg: dict) -> None:
        datos = limpio(msg)
        for ws in list(clientes):
            try:
                await ws.send_json(datos)
            except Exception:
                clientes.discard(ws)

    async def al_evento(e: dict) -> None:
        await enviar_todos(e)

    async def arrancar() -> None:
        while True:
            try:
                await motor.iniciar()
                break
            except Exception as e:
                log.exception("Fallo al iniciar")
                estado_arranque["mensaje"] = f"No se pudo iniciar ({e}). Reintento en 30 s."
                await asyncio.sleep(30)
        estado_arranque["listo"] = True
        motor.oyentes.append(al_evento)
        await enviar_todos({"tipo": "listo"})
        if en_vivo:
            await motor.correr()

    async def bucle_estado() -> None:
        while True:
            await asyncio.sleep(2)
            if clientes and estado_arranque["listo"]:
                try:
                    await enviar_todos({"tipo": "estado", "datos": motor.estado()})
                except Exception as e:
                    log.warning("Estado: %s", e)

    @asynccontextmanager
    async def vida(app: FastAPI):
        tareas = [asyncio.create_task(arrancar()), asyncio.create_task(bucle_estado())]
        yield
        for t in tareas:
            t.cancel()

    app = FastAPI(title="Vigía de Tendencia", lifespan=vida)
    app.state.motor = motor
    app.mount("/static", StaticFiles(directory=C.ESTATICOS), name="static")

    @app.get("/")
    async def inicio():
        return FileResponse(C.ESTATICOS / "index.html")

    @app.get("/api/estado")
    async def api_estado():
        if not estado_arranque["listo"]:
            return JSONResponse({"listo": False, "mensaje": estado_arranque["mensaje"]})
        return limpio({"listo": True, **motor.estado()})

    @app.get("/api/historial")
    async def api_historial():
        if not estado_arranque["listo"]:
            raise HTTPException(503, estado_arranque["mensaje"])
        return limpio(motor.historial())

    @app.get("/api/velas")
    async def api_velas(symbol: str = Query(...), interval: str = Query("1d"), end: int | None = None,
                        limit: int = Query(500, ge=10, le=1000)):
        if symbol not in C.SIMBOLOS or interval not in C.INTERVALOS:
            raise HTTPException(400, "Símbolo o intervalo no permitido")
        try:
            k = await asyncio.to_thread(binance.klines, symbol, interval, end, None, limit)
        except Exception as e:
            raise HTTPException(502, f"Binance no respondió: {e}")
        return [{"time": r[0] // 1000, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
                 "close": float(r[4]), "volume": float(r[5])} for r in k]

    @app.websocket("/ws")
    async def ws(ws: WebSocket):
        await ws.accept()
        clientes.add(ws)
        try:
            if estado_arranque["listo"]:
                await ws.send_json(limpio({"tipo": "estado", "datos": motor.estado()}))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            clientes.discard(ws)

    return app

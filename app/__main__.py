"""
Arranque:  .venv\\Scripts\\python.exe -m app   →   http://127.0.0.1:8000
En segundo plano (sin ventana):  .venv\\Scripts\\pythonw.exe -m app
Con icono en la bandeja (lo usa el inicio automático de Windows):  .venv\\Scripts\\pythonw.exe -m app.bandeja
"""
import socket
import sys

import uvicorn

from . import config as C
from . import registro
from .servidor import crear_app

registro.preparar()


def puerto_ocupado() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((C.HOST, C.PUERTO)) == 0


if __name__ == "__main__":
    if puerto_ocupado():  # ya hay otro Vigía corriendo: no arrancar un segundo motor sobre la misma base de datos
        print(f"Vigía ya está corriendo en http://{C.HOST}:{C.PUERTO}. No se inicia otra copia.")
        sys.exit(0)
    print(f"Vigía de Tendencia → http://{C.HOST}:{C.PUERTO}  (Ctrl+C para detener)")
    uvicorn.run(crear_app(), host=C.HOST, port=C.PUERTO, log_level="info")

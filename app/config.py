"""Configuración del sistema. Los valores de la estrategia salen de la investigación (mejoras_backtest.py)."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
DB_PATH = RAIZ.parent / "data" / "vigia.db"
ESTATICOS = RAIZ / "static"

SIMBOLOS = ["BTCUSDT", "ETHUSDT"]
HISTORIA_DESDE = "2017-08-01"

# Estrategia campeona: conjunto de 20 señales + tamaño por volatilidad
N_SMA = [20, 30, 50, 75, 100, 125, 150, 175, 200, 225, 250, 300]
L_MOM = [20, 30, 60, 90, 120, 180, 250, 365]
VOL_VENTANA = 30          # días para la volatilidad realizada
VOL_OBJETIVO = 0.40       # volatilidad anual objetivo por activo
UMBRAL = 0.10             # solo se opera si el peso objetivo difiere ≥ 10 puntos del actual
COSTE = 0.0015            # comisión taker spot 0.10 % + deslizamiento 0.05 %

# Retador: pesos adaptativos (Hedge) — aprende cada día, opera solo en papel en paralelo
ETA_RETADOR = 1.0

# Cartera en papel
CAPITAL_INICIAL = 10_000.0  # repartido a partes iguales entre los símbolos
INICIO_SIMULACION = "2018-09-01"  # simulación histórica con el mismo motor, para contexto

# Binance (datos públicos, sin claves)
BINANCE_REST = "https://api.binance.com"
BINANCE_WS = "wss://stream.binance.com:9443/stream"
TESORO_API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/avg_interest_rates"
INTERVALOS = ["1m", "5m", "15m", "1h", "4h", "1d", "1w"]

HOST = "127.0.0.1"
PUERTO = 8000

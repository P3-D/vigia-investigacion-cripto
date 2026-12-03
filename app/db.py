"""Persistencia en SQLite: velas diarias, tipos del Tesoro, decisiones, carteras, operaciones y registro."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pandas as pd

ESQUEMA = """
CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS velas_1d (symbol TEXT, fecha TEXT, open REAL, high REAL, low REAL, close REAL,
                                     volume REAL, PRIMARY KEY (symbol, fecha));
CREATE TABLE IF NOT EXISTS tbill (mes TEXT PRIMARY KEY, tasa REAL);
CREATE TABLE IF NOT EXISTS decisiones (fecha TEXT, symbol TEXT, conjunto REAL, vol REAL, escala REAL,
                                       objetivo REAL, objetivo_reto REAL, senales TEXT, PRIMARY KEY (fecha, symbol));
CREATE TABLE IF NOT EXISTS carteras (fecha TEXT, modelo TEXT, valor REAL, detalle TEXT, PRIMARY KEY (fecha, modelo));
CREATE TABLE IF NOT EXISTS operaciones (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, fecha TEXT, modelo TEXT,
                                        symbol TEXT, lado TEXT, valor_usd REAL, precio REAL, coste REAL,
                                        peso_antes REAL, peso_despues REAL, motivo TEXT);
CREATE TABLE IF NOT EXISTS eventos (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, tipo TEXT, mensaje TEXT);
"""


class DB:
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.con.executescript(ESQUEMA)
            self.con.commit()

    def ejecutar(self, sql: str, params=(), muchos=False):
        with self.lock:
            cur = self.con.executemany(sql, params) if muchos else self.con.execute(sql, params)
            self.con.commit()
            return cur

    def consultar(self, sql: str, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, params).fetchall()]

    # --- meta ---
    def get(self, clave: str, defecto=None):
        r = self.consultar("SELECT valor FROM meta WHERE clave = ?", (clave,))
        return json.loads(r[0]["valor"]) if r else defecto

    def set(self, clave: str, valor) -> None:
        self.ejecutar("INSERT OR REPLACE INTO meta (clave, valor) VALUES (?, ?)", (clave, json.dumps(valor)))

    # --- velas ---
    def guardar_velas(self, symbol: str, df: pd.DataFrame) -> None:
        filas = [(symbol, f, r.open, r.high, r.low, r.close, r.volume) for f, r in df.iterrows()]
        self.ejecutar("INSERT OR REPLACE INTO velas_1d VALUES (?, ?, ?, ?, ?, ?, ?)", filas, muchos=True)

    def velas(self, symbol: str) -> pd.DataFrame:
        filas = self.consultar("SELECT fecha, open, high, low, close, volume FROM velas_1d WHERE symbol = ? "
                               "ORDER BY fecha", (symbol,))
        df = pd.DataFrame(filas, columns=["fecha", "open", "high", "low", "close", "volume"])
        return df.set_index("fecha")

    # --- tbill ---
    def guardar_tbill(self, tasas: dict[str, float]) -> None:
        self.ejecutar("INSERT OR REPLACE INTO tbill VALUES (?, ?)", list(tasas.items()), muchos=True)

    def tbill(self) -> dict[str, float]:
        return {r["mes"]: r["tasa"] for r in self.consultar("SELECT mes, tasa FROM tbill ORDER BY mes")}

    def evento(self, ts: str, tipo: str, mensaje: str) -> None:
        self.ejecutar("INSERT INTO eventos (ts, tipo, mensaje) VALUES (?, ?, ?)", (ts, tipo, mensaje))

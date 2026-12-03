"""
Pruebas del sistema en tiempo real (sin red: usan los CSV de data/).
    .venv\\Scripts\\python.exe -m pytest -q tests
"""
import asyncio
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
if not (RAIZ / "data" / "spot_1d_BTCUSDT.csv").exists():
    pytest.skip("faltan los CSV de data/: ejecuta antes `python descargar_datos.py`", allow_module_level=True)

import mejoras_backtest as MB  # noqa: E402
import tendencia_backtest as TB  # noqa: E402
from app import config as C  # noqa: E402
from app.cartera import Cartera  # noqa: E402
from app.estrategia import NOMBRES, Aprendiz, calcular, predicciones, resumen_acierto  # noqa: E402
from app.motor import Motor  # noqa: E402
from tests.fuente_local import FuenteLocal  # noqa: E402

SIMS = ["BTCUSDT", "ETHUSDT"]


@pytest.fixture(scope="module")
def investigacion():
    return {s: TB.cargar(s) for s in SIMS}


def test_estrategia_igual_que_investigacion(investigacion):
    """Señales, conjunto y peso objetivo idénticos a los validados en mejoras_backtest.py."""
    for s, d in investigacion.items():
        t = calcular(d.close)
        S = MB.senales(d.close)
        ref = S.mean(axis=1, skipna=False) * np.minimum(1, C.VOL_OBJETIVO / MB.vol_30d(d.close))
        assert np.allclose(t[NOMBRES].to_numpy(float), S.to_numpy(float), equal_nan=True)
        assert np.allclose(t.objetivo.to_numpy(), ref.to_numpy(), equal_nan=True)


def test_sin_mirar_al_futuro(investigacion):
    """La decisión de un día no cambia cuando se añaden datos posteriores."""
    c = investigacion["BTCUSDT"].close
    completo = calcular(c)
    for f in ["2019-03-15", "2020-03-12", "2021-11-10", "2022-06-18", "2024-03-14", c.index[-2]]:
        cortado = calcular(c.loc[:f]).iloc[-1]
        assert np.allclose(cortado.to_numpy(float), completo.loc[f].to_numpy(float), equal_nan=True), f


def test_predicciones_sin_mirar_al_futuro(investigacion):
    """La predicción de un día no cambia al añadir datos posteriores; el acierto se puntúa con el precio real."""
    c = investigacion["ETHUSDT"].close
    completo = predicciones(c, calcular(c).conjunto)
    for f in ["2020-03-12", "2022-06-18", "2024-03-14", c.index[-40]]:
        corto = c.loc[:f]
        cortado = predicciones(corto, calcular(corto).conjunto)
        for k in completo:
            for h in completo[k]:
                a, b = cortado[k][h].iloc[-1], completo[k][h].loc[f]
                assert a.pred == b.pred and np.isclose(a.p, b.p) and np.isnan(a.acierto), (k, h, f)
    d = completo["postura"]["7d"]
    i = d.index.get_loc(pd.Timestamp("2024-03-14"))
    sube = c.iloc[i + 7] > c.iloc[i]
    assert d.iloc[i].acierto == float(d.iloc[i].pred == sube) and d.iloc[i].resuelve == str(c.index[i + 7])[:10]
    r = resumen_acierto(completo["estadistica"], str(c.index[-1])[:10], "2018-09-01", None)
    g = r["1d"]["global"]
    assert g["n"] > 2500 and 0.4 < g["acierto"] < 0.6 and r["1d"]["vivo"]["n"] == 0 and r["1d"]["dia"]["n"] == 1


def test_aprendiz_igual_que_investigacion(investigacion):
    """El retador en línea reproduce exactamente los pesos Hedge calculados en bloque."""
    d = investigacion["ETHUSDT"]
    S = MB.senales(d.close)
    ref = MB.pesos_hedge(S, d, C.ETA_RETADOR)
    a = Aprendiz()
    Sv, close, rf = S.to_numpy(float), d.close.to_numpy(), d.rf.to_numpy()
    for i in range(1, len(d)):
        a.actualizar(Sv[i - 1], close[i] / close[i - 1] - 1, rf[i])
        if i in (500, 1500, len(d) - 1):
            assert np.allclose(a.pesos(), ref.iloc[i].to_numpy(), atol=1e-9), i


def test_cartera_contabilidad():
    c = Cartera.nueva("x", 10_000, ["BTCUSDT"])
    op = c.rebalancear("BTCUSDT", 0.5, 100.0, 0.1, 0.0015)
    assert op["lado"] == "compra" and abs(op["valor_usd"] - 5000) < 1e-6
    assert abs(c.valor({"BTCUSDT": 100.0}) - (10_000 - 5000 * 0.0015)) < 1e-6
    assert c.rebalancear("BTCUSDT", 0.55, 100.0, 0.1, 0.0015) is None  # por debajo del umbral
    c.rebalancear("BTCUSDT", 1.0, 100.0, 0.1, 0.0015)
    assert c.mangas["BTCUSDT"].caja >= -1e-9  # nunca se queda en negativo por la comisión
    c.rebalancear("BTCUSDT", 0.0, 120.0, 0.1, 0.0015)
    m = c.mangas["BTCUSDT"]
    assert m.cantidad == 0 and m.caja > 10_000  # salida total con ganancia


def test_simulacion_motor_cerca_de_investigacion(tmp_path):
    """El motor (cantidades reales, pesos que derivan) reproduce la investigación (pesos constantes) con poco error."""
    for s in SIMS:
        m = Motor(tmp_path / f"{s}.db", fuente=FuenteLocal(), simbolos=[s])
        m.sincronizar_datos()
        sim = m.simulacion_historica()
        d = TB.cargar(s)
        obj = calcular(d.close).objetivo
        r, _ = MB.simular_objetivo(d, obj, C.UMBRAL, C.INICIO_SIMULACION)
        ref = TB.metricas(r, d.rf)
        mm = sim["metricas"]["campeon"]
        assert abs(mm["cagr"] - ref["cagr"]) < 0.02, (s, mm["cagr"], ref["cagr"])
        assert abs(mm["max_dd"] - ref["max_dd"]) < 0.03, (s, mm["max_dd"], ref["max_dd"])


def test_reanudacion_tras_apagado(tmp_path):
    """Si el sistema estuvo apagado varios días, al volver procesa cada cierre perdido en orden."""
    db = tmp_path / "vigia.db"
    fechas = FuenteLocal().velas_diarias("BTCUSDT", "2017-01-01").index
    corte, fin = fechas[-6], fechas[-1]
    m1 = Motor(db, fuente=FuenteLocal(hasta=corte))
    asyncio.run(m1.iniciar())
    assert m1.vivo["ultimo_cierre"] == corte
    m2 = Motor(db, fuente=FuenteLocal(hasta=fin))
    asyncio.run(m2.iniciar())
    assert m2.vivo["ultimo_cierre"] == fin
    dec = m2.db.consultar("SELECT fecha, symbol, objetivo FROM decisiones ORDER BY fecha")
    assert [r["fecha"] for r in dec if r["symbol"] == "BTCUSDT"] == list(fechas[-5:])
    for r in dec:  # cada decisión guardada coincide con la estrategia calculada sobre la historia completa
        esperado = m2.tablas[r["symbol"]].loc[r["fecha"]].objetivo
        assert abs(r["objetivo"] - (0 if np.isnan(esperado) else esperado)) < 1e-12
    eventos = [e["tipo"] for e in m2.db.consultar("SELECT tipo FROM eventos")]
    assert eventos.count("cierre") == 5 and "reinicio" in eventos


def test_api_local(tmp_path):
    from fastapi.testclient import TestClient
    from app.servidor import crear_app

    app = crear_app(Motor(tmp_path / "api.db", fuente=FuenteLocal()), en_vivo=False)
    with TestClient(app) as cli:
        for _ in range(100):
            r = cli.get("/api/estado")
            if r.json().get("listo"):
                break
            time.sleep(0.2)
        assert r.status_code == 200
        e = r.json()
        assert e["listo"] and set(e["oficial"]) == set(SIMS) and set(e["carteras"]) == {"campeon", "retador", "mantener"}
        assert len(e["provisional"]["BTCUSDT"]["senales"]) == 20
        pa = e["prediccion"]["activos"]["BTCUSDT"]
        assert pa["hoy"]["postura"]["7d"]["pred"] in ("sube", "baja")
        assert pa["acierto"]["postura"]["30d"]["global"]["n"] > 2500
        h = cli.get("/api/historial").json()
        assert len(h["simulacion"]["fechas"]) > 2500 and h["eventos"]
        assert cli.get("/api/velas", params={"symbol": "DOGEUSDT"}).status_code == 400
        assert "Vigía de Tendencia" in cli.get("/").text
        with cli.websocket_connect("/ws") as ws:
            assert ws.receive_json()["tipo"] == "estado"

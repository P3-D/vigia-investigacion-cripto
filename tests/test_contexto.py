"""Pruebas sin red del lago bitemporal, el banco de pruebas y el icono de la bandeja."""
import numpy as np
import pandas as pd
import pytest

from contexto import lago
from contexto.mvp_derivados import vencimientos
from contexto.pruebas import bootstrap_mejora, holm, metricas, simular


def _fila(fecha, conocido, valor):
    return pd.DataFrame({"clave": ["X"], "fecha_evento": [pd.Timestamp(fecha)],
                         "conocido_en": [pd.Timestamp(conocido)], "variable": ["v"], "valor": [valor]})


def test_lago_no_mira_al_futuro_y_respeta_revisiones(tmp_path):
    lago.escribir("f", _fila("2024-01-01", "2024-01-02", 10.0), "relleno", raiz=tmp_path)
    # revisión del mismo dato publicada más tarde
    lago.escribir("f", _fila("2024-01-01", "2024-01-10", 99.0), "captura", raiz=tmp_path)
    lago.escribir("f", _fila("2024-01-05", "2024-01-06", 20.0), "captura", raiz=tmp_path)
    t = pd.DatetimeIndex(["2024-01-01 12:00", "2024-01-03", "2024-01-07", "2024-01-11"])
    s = lago.serie_punto_en_el_tiempo("f", "X", "v", t, raiz=tmp_path)
    assert np.isnan(s.iloc[0])          # aún no se conocía nada
    assert s.iloc[1] == 10.0            # primera versión
    assert s.iloc[2] == 20.0            # dato más reciente conocido
    assert s.iloc[3] == 20.0            # la revisión del 1-ene no cambia el dato más reciente
    a = lago.leer_a_fecha("f", "2024-01-03", raiz=tmp_path)
    assert a.valor.tolist() == [10.0]
    b = lago.leer_a_fecha("f", "2024-01-11", raiz=tmp_path)
    assert sorted(b.valor.tolist()) == [20.0, 99.0]  # la revisión ya conocida sustituye a la original


def test_lago_rechaza_datos_conocidos_antes_de_ocurrir(tmp_path):
    with pytest.raises(ValueError):
        lago.escribir("f", _fila("2024-01-05", "2024-01-01", 1.0), "relleno", raiz=tmp_path)


def test_simular_aplica_al_dia_siguiente_umbral_y_coste():
    ret = pd.Series([0.0, 0.10, 0.10, 0.10], index=pd.date_range("2024-01-01", periods=4))
    obj = pd.Series([1.0, 1.0, 1.05, 0.0], index=ret.index)
    r = simular(obj, ret, coste=0.01, umbral=0.10)
    assert np.isnan(r.iloc[0])
    assert r.iloc[1] == pytest.approx(0.10 - 0.01)  # posición de ayer, coste de entrar
    assert r.iloc[2] == pytest.approx(0.10)         # 1.05 no supera el umbral: no opera
    assert r.iloc[3] == pytest.approx(0.10)         # sale al cierre del día 3; coste al día siguiente


def test_ratio_invariante_a_escala_y_holm():
    rng = np.random.default_rng(1)
    r = pd.Series(rng.normal(0.001, 0.03, 1500))
    assert metricas(r)["ratio_cvar"] == pytest.approx(metricas(r * 0.5)["ratio_cvar"])
    assert bootstrap_mejora(r, r * 0.5, n=200)["mejora_ratio"] == pytest.approx(0, abs=1e-9)
    assert holm({"a": 0.01, "b": 0.02, "c": 0.5}) == {"a": True, "b": True, "c": False}
    assert holm({"a": 0.02, "b": 0.03}) == {"a": True, "b": True}    # 0,02 ≤ 0,05/2 y 0,03 ≤ 0,05
    assert holm({"a": 0.03, "b": 0.04}) == {"a": False, "b": False}  # 0,03 > 0,025: se para ahí


def test_vencimientos_trimestrales_son_ultimo_viernes():
    v = vencimientos(2024, 2024)
    assert [str(x.date()) for x in v] == ["2024-03-29", "2024-06-28", "2024-09-27", "2024-12-27"]
    assert all(x.weekday() == 4 and x.hour == 8 for x in v)


def test_resumen_de_bandeja():
    from app.bandeja import imagen, resumen
    assert resumen(None)[0] == "caido"
    assert resumen({"listo": False, "mensaje": "Descargando"})[0] == "arrancando"
    e = {"listo": True, "oficial": {"BTCUSDT": {"objetivo": 0.62}, "ETHUSDT": {"objetivo": 0.0}},
         "carteras": {"campeon": {"rendimiento": 0.051}}}
    estado, texto = resumen(e)
    assert estado == "invertido" and "BTC 62%" in texto and "+5.1%" in texto and len(texto) <= 127
    assert imagen("caja").size == (64, 64)

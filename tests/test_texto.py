"""Pruebas sin red de la ingesta de texto, el agrupamiento en historias y los temas."""
import numpy as np
import pandas as pd

from contexto import documentos, temas


def test_url_canonica_quita_seguimiento_y_fragmento():
    a = documentos.url_canonica("http://www.CoinDesk.com/a/b/?utm_source=rss&id=3#x")
    b = documentos.url_canonica("https://coindesk.com/a/b?id=3")
    assert a == b == "https://coindesk.com/a/b?id=3"


def test_documentos_primera_aparicion_y_sin_futuro(tmp_path):
    d1 = pd.DataFrame({"fuente": ["x"], "categoria": ["prensa_cripto"], "url": ["https://a.com/n1?utm_medium=rss"],
                       "titulo": ["<b>Hola</b> &amp; adiós"], "resumen": ["<p>texto</p>"], "publicado": ["2020-01-01"]})
    assert documentos.guardar(d1, "captura", raiz=tmp_path) == 1
    assert documentos.guardar(d1.assign(url="https://a.com/n1"), "captura", raiz=tmp_path) == 0  # mismo doc
    d = documentos.a_fecha(raiz=tmp_path)
    assert d.titulo.iloc[0] == "Hola & adiós" and d.resumen.iloc[0] == "texto"
    # la fecha declarada (2020) no cuenta: se conoció al capturarlo
    assert documentos.a_fecha("2021-01-01", raiz=tmp_path).empty


def test_clasificador_por_reglas():
    assert temas.clasificar("SEC sues exchange over unregistered securities") == ["regulacion"]
    assert "hackeo" in temas.clasificar("Bridge exploit drains $100M")
    assert "macro" in temas.clasificar("Bitcoin falls as Fed signals fewer rate cuts")
    assert temas.clasificar("Bitcoin price is flat today") == []


def test_historias_agrupan_solo_lo_parecido_y_reciente():
    t0 = pd.Timestamp("2026-01-01")
    docs = pd.DataFrame({"doc_id": list("abcd"), "titulo": ["", "", "", ""],
                         "conocido_en": [t0, t0 + pd.Timedelta(hours=5), t0 + pd.Timedelta(hours=6),
                                         t0 + pd.Timedelta(days=5)]})
    e1, e2 = np.array([1.0, 0.0]), np.array([0.0, 1.0])
    emb = np.vstack([e1, e1 * 0.99 + e2 * 0.01, e2, e1])
    emb = emb / np.linalg.norm(emb, axis=1, keepdims=True)
    h = temas.historias(docs, emb)
    assert h["a"] == h["b"]          # parecidos y en 72 h
    assert h["c"] != h["a"]          # distinto
    assert h["d"] != h["a"]          # parecido pero 5 días después: historia nueva


def test_crecimiento_detecta_un_pico():
    dias = pd.date_range("2026-01-01", periods=120, freq="D")
    filas = []
    for i, d in enumerate(dias):
        n_reg = 8 if i >= 113 else 1   # la última semana, mucho más de regulación
        filas += [{"dia": d, **{tm: tm == "regulacion" for tm in temas.TEMAS}}] * n_reg
        filas += [{"dia": d, **{tm: False for tm in temas.TEMAS}}] * 9
    c = temas.crecimiento(pd.DataFrame(filas))
    assert c[("regulacion", "z")].iloc[-1] > 2
    assert np.isnan(c[("hackeo", "z")].iloc[-1]) or abs(c[("hackeo", "z")].iloc[-1]) < 1e-9

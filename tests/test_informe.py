"""Pruebas del validador del informe semanal: lo que un LLM podría escribir mal y debe descartarse."""
from contexto import informe as I

HECHOS = {
    "MBTC": {"id": "MBTC", "texto": "BTC cerró el 02-12-2026 en 58.935 USD: −2,5 % en 7 días, −23,3 % en 30 días."},
    "DBTC": {"id": "DBTC", "texto": "Funding de BTC: +3,1 % anual en 7 días frente a +5,4 % en 90 días."},
    "SBTC": {"id": "SBTC", "texto": "Objetivo del sistema en BTC: 0 % (hace 7 días: 12 %)."},
    "Nhackeo1": {"id": "Nhackeo1", "texto": "Hackeo de un puente: 120 millones USD (3 fuentes)."},
    "PH4": {"id": "PH4", "texto": "H4 (volatilidad implícita para el tamaño): descartada; mejora del ratio −9 % en el periodo reservado."},
}


def errores(texto, *ids):
    return I.validar_frase({"texto": texto, "hechos": list(ids)}, HECHOS)


def test_frase_fiel_pasa():
    assert errores("BTC cerró el 02-12-2026 en 58.935 USD y cayó un 2,5 % en 7 días.", "MBTC") == []
    assert errores("El sistema pasó del 12 % al 0 % en BTC.", "SBTC") == []


def test_sin_citas_o_citas_inventadas():
    assert errores("BTC bajó.") == ["no cita ningún hecho"]
    assert "inexistentes" in errores("BTC bajó.", "MBTC", "X9")[0]


def test_cifra_inventada_o_redondeada():
    assert any("58.900" in e for e in errores("BTC cerró en 58.900 USD.", "MBTC"))
    assert any("2,4" in e for e in errores("BTC cayó un 2,4 % en 7 días.", "MBTC"))
    # cifra cierta pero de un hecho no citado
    assert any("3,1" in e for e in errores("El funding fue +3,1 % anual.", "MBTC"))


def test_fecha_cambiada():
    assert errores("BTC cerró el 02-11-2026 en 58.935 USD.", "MBTC")


def test_signo_y_sentido():
    assert any("signo" in e for e in errores("BTC +2,5 % en 7 días.", "MBTC"))
    assert any("subida" in e for e in errores("BTC subió un 2,5 % en 7 días.", "MBTC"))
    assert any("bajada" in e for e in errores("El funding bajó a 3,1 % anual.", "DBTC"))


def test_causas_predicciones_y_consejos():
    assert any("causa" in e for e in errores("BTC cayó un 2,5 % debido al hackeo de 120 millones USD.", "MBTC", "Nhackeo1"))
    assert any("causa" in e for e in errores("El hackeo provocó la caída de 2,5 %.", "MBTC", "Nhackeo1"))
    assert any("predicción" in e for e in errores("BTC probablemente seguirá bajando.", "MBTC"))
    assert any("predicción" in e for e in errores("Conviene reducir exposición.", "SBTC"))


def test_relacion_historica_solo_con_prueba_del_sistema():
    assert any("histórica" in e for e in errores("Históricamente el funding alto precede caídas.", "DBTC"))
    assert errores("En las pruebas del sistema, H4 empeora el ratio un −9 % en el periodo reservado: "
                   "históricamente no ayudó.", "PH4") == []


def test_validar_cuenta_y_lista_hechos_sin_citar():
    hs = {"hechos": list(HECHOS.values())}
    salida = {"secciones": [{"seccion": "mercado", "frases": [
        {"texto": "BTC cerró en 58.935 USD.", "hechos": ["MBTC"]},
        {"texto": "BTC cerró en 60.000 USD.", "hechos": ["MBTC"]}]}]}
    v = I.validar(salida, hs)
    assert v["total"] == 2 and len(v["rechazadas"]) == 1 and v["tasa_rechazo"] == 0.5
    assert set(v["hechos_sin_citar"]) == {"DBTC", "SBTC", "Nhackeo1", "PH4"}


def test_resumen_de_plantilla_pasa_el_validador():
    from contexto.hechos import pct
    m = {"r7": -0.0254, "r30": -0.233}
    e = {"r7": 0.031, "r30": -0.269}
    hs = {"hechos": [
        {"id": "MBTC", "seccion": "mercado", "datos": m,
         "texto": f"BTC cerró en 58.935 USD: {pct(m['r7'], signo=True)} en 7 días, {pct(m['r30'], signo=True)} en 30 días."},
        {"id": "METH", "seccion": "mercado", "datos": e,
         "texto": f"ETH cerró en 1.647 USD: {pct(e['r7'], signo=True)} en 7 días, {pct(e['r30'], signo=True)} en 30 días."},
        {"id": "SBTC", "seccion": "sistema", "datos": {"objetivo": 0.0, "objetivo_7d": 0.12},
         "texto": "Vigía tiene como objetivo 0 % de BTC; hace 7 días el objetivo era 12 %."},
        {"id": "SETH", "seccion": "sistema", "datos": {"objetivo": 0.03, "objetivo_7d": 0.0},
         "texto": "Vigía tiene como objetivo 3 % de ETH; hace 7 días el objetivo era 0 %."},
        {"id": "SOPS", "seccion": "sistema", "datos": {"n": 2}, "texto": "Vigía hizo 2 operaciones en papel en la semana: …"},
        {"id": "Nregulacion", "seccion": "noticias", "datos": {"historias": 28}, "texto": "Regulación: 28 historias en la semana."},
        {"id": "Nmacro", "seccion": "noticias", "datos": {"historias": 7}, "texto": "Macro: 7 historias en la semana."},
        {"id": "E1", "seccion": "eventos", "datos": {}, "texto": "Hackeo: POTS Money (5.7 M USD), el 29-11-2026."},
    ]}
    res = I.resumen_plantilla(hs)
    assert len(res) == 3
    assert "+3,1 %" in res[0]["texto"] and "Regulación (28)" in res[2]["texto"]
    v = I.validar({"secciones": [{"seccion": "resumen", "frases": res}]}, hs)
    assert v["rechazadas"] == [], v["rechazadas"]


def test_grupos_de_noticias_y_pruebas():
    assert I.grupo("Nregulacion2") == I.grupo("Nregulacion") == "Regulación"
    assert I.grupo("NREG3").startswith("Notas oficiales") and I.grupo("EV2").startswith("Versiones")
    assert I.grupo("E1").startswith("Hackeos") and I.grupo("P0BTC").startswith("Backtest")
    assert I.grupo("PH4").startswith("Pruebas") and I.grupo("MBTC") == ""


def test_plantilla_siempre_valida():
    hs = {"hechos": [{**h, "seccion": s} for h, s in zip(HECHOS.values(),
                                                          ["mercado", "derivados", "sistema", "noticias", "pruebas"])]}
    v = I.validar(I.redactar_plantilla(hs), hs)
    assert v["rechazadas"] == [] and v["hechos_sin_citar"] == []

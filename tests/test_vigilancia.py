"""Pruebas sin red de la vigilancia y de las copias de seguridad."""
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, timezone

from app import copias, vigilancia as V

AHORA = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
SANO = {"listo": True, "ultimo_cierre": "2026-12-02", "conexion": {"binance": True, "ultimo_mensaje_hace": 1.0}}
BIEN = dict(captura_ok="2026-12-03", rss_ok=AHORA - timedelta(hours=1), copia_ok=AHORA - timedelta(hours=3),
            gdelt={"pausa": 3600}, libre_gb=500.0)


def test_todo_en_orden():
    assert V.comprobar(SANO, AHORA, **BIEN) == {}


def test_cierre_esperado_respeta_la_gracia():
    assert str(V.cierre_esperado(datetime(2026, 12, 3, 0, 20, tzinfo=timezone.utc))) == "2026-12-01"
    assert str(V.cierre_esperado(datetime(2026, 12, 3, 0, 40, tzinfo=timezone.utc))) == "2026-12-02"


def test_detecta_cada_problema():
    p = V.comprobar({**SANO, "ultimo_cierre": "2026-12-01", "conexion": {"binance": True, "ultimo_mensaje_hace": 900}},
                    AHORA, captura_ok="2026-12-02", rss_ok=AHORA - timedelta(hours=5),
                    copia_ok=AHORA - timedelta(days=3), gdelt={"pausa": 86400}, libre_gb=2.0)
    assert set(p) == {"cierre", "binance", "captura", "rss", "copia", "gdelt", "disco"}
    assert V.comprobar(None, AHORA, **BIEN) == {"servidor": "El servidor de Vigía no responde."}


def test_arrancando_no_avisa_del_cierre():
    assert "cierre" not in V.comprobar({"listo": False}, AHORA, **BIEN)


def test_captura_no_se_exige_antes_de_las_2_utc():
    temprano = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)
    assert "captura" not in V.comprobar(SANO, temprano, **{**BIEN, "captura_ok": "2026-12-02"})


def _db(ruta, filas):
    with closing(sqlite3.connect(ruta)) as c:
        c.execute("CREATE TABLE IF NOT EXISTS operaciones (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, fecha TEXT, "
                  "modelo TEXT, symbol TEXT, lado TEXT, valor_usd REAL, precio REAL, coste REAL, peso_antes REAL, "
                  "peso_despues REAL, motivo TEXT)")
        for f in filas:
            c.execute("INSERT INTO operaciones (fecha, modelo, symbol, lado, valor_usd, peso_antes, peso_despues, motivo) "
                      "VALUES (?,?,?,?,?,?,?,?)", f)
        c.commit()


def test_operaciones_nuevas_solo_avisa_de_lo_nuevo(tmp_path):
    db, est = tmp_path / "v.db", tmp_path / "estado.json"
    _db(db, [("2026-12-01", "campeon", "BTCUSDT", "compra", 1000.0, 0.0, 0.2, "entrada")])
    assert V.operaciones_nuevas(db, est) == []          # primera vez: solo toma nota
    _db(db, [("2026-12-02", "mantener", "ETHUSDT", "compra", 5000.0, 0.0, 1.0, "x"),
             ("2026-12-02", "campeon", "ETHUSDT", "venta", 1234.5, 0.3, 0.0, "salida")])
    nuevas = V.operaciones_nuevas(db, est)
    assert nuevas == ["ETH: venta por 1.234 USD, peso 30% → 0% (salida, cierre 2026-12-02)"]
    assert V.operaciones_nuevas(db, est) == []


def test_copia_completa_coherente_y_rotacion(tmp_path):
    raiz, dest = tmp_path / "proyecto", tmp_path / "copias"
    (raiz / "data" / "lago").mkdir(parents=True)
    (raiz / "data" / "modelos").mkdir()
    (raiz / ".venv").mkdir()
    (raiz / "data" / "lago" / "a.parquet").write_bytes(b"x")
    (raiz / "data" / "modelos" / "grande.bin").write_bytes(b"x")
    (raiz / ".venv" / "python.exe").write_bytes(b"x")
    (raiz / "LEEME.md").write_text("hola", encoding="utf-8")
    db = raiz / "data" / "vigia.db"
    _db(db, [("2026-12-01", "campeon", "BTCUSDT", "compra", 1.0, 0.0, 0.2, "e")])
    z = copias.hacer_copia(dest, raiz=raiz, db=db)
    nombres = set(zipfile.ZipFile(z).namelist())
    assert {"data/lago/a.parquet", "LEEME.md", "data/vigia.db"} <= nombres
    assert not any(n.startswith((".venv", "data/modelos")) for n in nombres)
    assert copias.ultima(dest) is not None
    # rotación: 40 copias de dos meses → quedan las 30 últimas más la primera de cada mes
    for i in range(40):
        d = datetime(2026, 10, 20) + timedelta(days=i)
        (dest / f"vigia-{d:%Y%m%d}-0000.zip").write_bytes(b"")
    z.unlink()
    copias.rotar(dest)
    quedan = [p.name for p in copias.copias(dest)]
    assert len(quedan) == 31 and "vigia-20261020-0000.zip" in quedan and "vigia-20261101-0000.zip" in quedan

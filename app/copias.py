"""
Copias de seguridad de Vigía: un ZIP diario con todo lo que no se puede volver a descargar.

  - data/vigia.db, copiada con la API de copia de SQLite (coherente aunque el servidor esté escribiendo)
    y comprobada con PRAGMA integrity_check
  - data/lago/ (capturas en vivo con su hora real: si se pierden, se pierden para siempre)
  - el código, las hipótesis registradas y su historial de ejecuciones, resultados y documentación

No se copia lo que se puede reconstruir: .venv, data/modelos (modelo de embeddings), cachés.

Destino: variable de entorno VIGIA_COPIAS; si no, D:/Vigia-copias (otro disco físico que C:), y si no
existe D:, la carpeta copias/ del proyecto. Se guardan las últimas 30 copias y, además, la primera de cada mes.

Restaurar: descomprimir el ZIP sobre una carpeta vacía y volver a crear el entorno (.venv).
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import config as C

log = logging.getLogger("vigia.copias")
RAIZ = C.RAIZ.parent
EXCLUIR_CARPETAS = {".venv", "__pycache__", ".pytest_cache", ".claude", "copias"}
EXCLUIR_RUTAS = {Path("data") / "modelos"}
EXCLUIR_ARCHIVOS = {"vigia.db", "vigia.db-journal", "vigia.db-wal", "vigia.db-shm"}
CONSERVAR = 30


def destino() -> Path:
    if os.environ.get("VIGIA_COPIAS"):
        return Path(os.environ["VIGIA_COPIAS"])
    if Path("D:/").exists():
        return Path("D:/Vigia-copias")
    return RAIZ / "copias"


def _archivos(raiz: Path):
    for carpeta, subcarpetas, archivos in os.walk(raiz):
        rel = Path(carpeta).relative_to(raiz)
        subcarpetas[:] = [s for s in subcarpetas
                          if s not in EXCLUIR_CARPETAS and (rel / s) not in EXCLUIR_RUTAS]
        for a in archivos:
            if rel == Path("data") and a in EXCLUIR_ARCHIVOS:
                continue
            yield Path(carpeta) / a, rel / a


def copiar_db(origen: Path, destino_db: Path) -> None:
    # closing(): el «with» de sqlite3 no cierra la conexión, y en Windows un archivo abierto no se puede borrar
    with closing(sqlite3.connect(f"file:{origen}?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(destino_db)) as dst:
        src.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        raise RuntimeError(f"la copia de la base no pasa integrity_check: {ok}")


def hacer_copia(dest: Path | None = None, raiz: Path = RAIZ, db: Path = C.DB_PATH) -> Path:
    dest = dest or destino()
    dest.mkdir(parents=True, exist_ok=True)
    sello = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    final = dest / f"vigia-{sello}.zip"
    parcial = final.with_suffix(".zip.parcial")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = Path(tmp) / "vigia.db"
        if db.exists():
            copiar_db(db, tmp_db)
        with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for ruta, rel in _archivos(raiz):
                try:
                    z.write(ruta, rel.as_posix())
                except (PermissionError, FileNotFoundError):  # p. ej. el registro rotando
                    log.warning("No se pudo copiar %s", rel)
            if tmp_db.exists():
                z.write(tmp_db, "data/vigia.db")
    with zipfile.ZipFile(parcial) as z:
        malo = z.testzip()
        if malo:
            raise RuntimeError(f"ZIP dañado en {malo}")
    parcial.replace(final)
    rotar(dest)
    log.info("Copia de seguridad: %s (%.1f MB)", final, final.stat().st_size / 1e6)
    return final


def copias(dest: Path | None = None) -> list[Path]:
    dest = dest or destino()
    return sorted(dest.glob("vigia-*.zip")) if dest.exists() else []


def rotar(dest: Path, conservar: int = CONSERVAR) -> list[Path]:
    """Borra las copias antiguas salvo las últimas `conservar` y la primera de cada mes."""
    todas = copias(dest)
    primeras = {}
    for p in todas:
        primeras.setdefault(p.name[6:12], p)  # vigia-AAAAMM...
    borrar = [p for p in todas[:-conservar] if p not in primeras.values()] if len(todas) > conservar else []
    for p in borrar:
        p.unlink()
    return borrar


def ultima(dest: Path | None = None) -> datetime | None:
    c = copias(dest)
    if not c:
        return None
    return datetime.strptime(c[-1].stem[6:], "%Y%m%d-%H%M").replace(tzinfo=timezone.utc)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(hacer_copia())

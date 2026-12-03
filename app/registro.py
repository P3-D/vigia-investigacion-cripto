"""Registro común: con pythonw (sin consola) todo va a data/vigia.log."""
import logging
import sys

from . import config as C

LOG = C.DB_PATH.parent / "vigia.log"


def preparar() -> None:
    if sys.stdout is None or sys.stderr is None:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 5_000_000:
            LOG.replace(LOG.with_suffix(".log.1"))
        sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

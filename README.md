# Vigía · plataforma de investigación cripto

Plataforma local y de código abierto para investigar estrategias cuantitativas sobre BTC y ETH con disciplina
estadística: datos con la fecha en que se conocieron (sin mirar al futuro), hipótesis registradas antes de ver
los resultados, periodo reservado fuera de muestra y corrección por pruebas múltiples.

Incluye **Vigía de Tendencia**, un sistema que sigue en tiempo real una estrategia de tendencia y la opera
**solo en papel**: sin órdenes reales, sin claves de exchange, solo datos públicos.

> Es un proyecto de investigación y aprendizaje, no asesoría de inversión ni una recomendación de compra o
> venta. Los resultados son simulaciones: el pasado no garantiza el futuro.

## Qué se encontró

| Línea de investigación | Resultado |
|---|---|
| Carry de funding (largo spot + corto perpetuo) | El funding se comprimió (BTC ~31 % anual en 2021 → ~3,5 %): hoy rinde ~2–4 %, como la caja. Descartado como estrategia principal. |
| Tendencia diaria (conjunto de 20 señales) | Reduce la caída máxima ~30 puntos (BTC −77 % → −47 %) con Sharpe algo mayor. Elegir «el mejor parámetro» no funciona fuera de muestra. Evidencia contra el azar moderada (p ≈ 0,02–0,06). |
| Tamaño por volatilidad (objetivo 40 %) | Adoptado. Cartera 50/50 simulada 2018-09 → 2026-12: 33,5 % anual con caída máxima −29 %, frente a 26,5 % y −77 % de comprar y mantener. |
| Pesos adaptativos (Hedge) | Peor fuera de muestra: solo corre en paralelo como retador. |
| Dirección diaria | La postura acierta ~52 %: no predice la dirección; su valor está en limitar caídas. |
| Contexto de derivados (H1–H4: funding, interés abierto, prima trimestral, volatilidad implícita) | Las 4 hipótesis descartadas en el periodo reservado (2025-06 → 2026-12). |
| Eventos y noticias (H5: hackeos ≥ 100 M USD) | Descartada. H6–H7 (picos de noticias en GDELT) pendientes de datos. |

Las hipótesis, sus criterios y cada ejecución están en `hipotesis/`; los informes, en `resultados/`.

## Instalación

Requiere Python 3.12+ (desarrollado en Windows; el icono de la bandeja y `autoarranque.ps1` son de Windows).

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe descargar_datos.py   # datos históricos públicos (Binance, Tesoro de EE. UU.)
```

Los datos no se incluyen en el repositorio: se descargan de fuentes públicas o los captura la propia app
(con su hora real de captura) en `data/`.

## Arrancar

```powershell
.venv\Scripts\python.exe -m app
```

Abre http://127.0.0.1:8000. La primera vez descarga el historial (unos segundos) y crea `data/vigia.db`.
Si lo apagas y lo vuelves a encender, recupera su estado y procesa los cierres que se perdió.

## Icono en la bandeja del sistema

Con el inicio automático, Vigía arranca con un icono en el área de **iconos ocultos** de la barra de tareas
(la flecha ˄ junto al reloj; puedes arrastrarlo a la barra para tenerlo siempre a la vista).

- **Clic**: abre el panel. **Clic derecho**: Contexto (informe semanal, noticias y temas, pruebas de derivados
  y de texto), capturar datos de contexto ahora, generar informe semanal ahora, carpeta, registro, salir.
- **Color**: verde = alguna posición abierta; gris = todo en caja; ámbar = arrancando; rojo = servidor caído.
- **Al pasar el ratón**: exposición objetivo de BTC y ETH y rendimiento en papel.
- **Captura de contexto** en `data/lago/`, con la hora real de descarga: RSS cada hora; una consulta a GDELT
  cada 15 min (si bloquea, pausa de 1 h, 2 h, 4 h…); derivados, GitHub, hackeos y la página de temas cada
  día pasadas las 00:15 UTC; el informe de la semana lunes–domingo, en la primera captura tras cerrar la semana.

A mano: `.venv\Scripts\pythonw.exe -m app.bandeja`

### Vigilancia, avisos y copias de seguridad

- **Avisos** (globo de Windows, solo cuando algo aparece o se resuelve; el texto del icono muestra «⚠ n aviso(s)»):
  cierre diario sin procesar (p. ej. el PC apagado a las 00:00 UTC), Binance sin datos más de 5 min,
  captura diaria sin completar a las 02:00 UTC, RSS parados más de 4 h, sin copia de seguridad en 2 días,
  GDELT bloqueando más de un día, menos de 5 GB libres. Menú **Estado del sistema** para verlo a demanda.
- **Operaciones en papel**: aviso cada vez que el sistema oficial compra o vende (lo último visto queda en
  `data/bandeja_estado.json`, así que tampoco se pierde si el icono estaba cerrado).
- **Copia de seguridad diaria** (`app/copias.py`): un ZIP con la base (copiada con la API de SQLite y comprobada),
  el lago, el código, las hipótesis y los resultados; sin `.venv` ni el modelo de embeddings (~4 MB).
  Destino: `D:\Vigia-copias` (otro disco físico que C:) o la variable de entorno `VIGIA_COPIAS`. Se guardan las
  30 últimas y la primera de cada mes. A mano: `.venv\Scripts\python.exe -m app.copias`.
  Restaurar: descomprimir en una carpeta vacía y recrear el entorno.

## Inicio automático con Windows

```powershell
.\autoarranque.ps1 instalar   # arranca solo al iniciar sesión, con icono en la bandeja (registro en data\vigia.log)
.\autoarranque.ps1 estado     # ¿instalado? ¿corriendo?
.\autoarranque.ps1 detener    # lo para hasta el próximo inicio de sesión
.\autoarranque.ps1 quitar     # deja de arrancar solo
```

Solo puede correr una copia a la vez: si ya hay una en el puerto 8000, otra no arranca.
Decide al cierre de las 00:00 UTC: para un seguimiento fiel, el PC debe estar encendido y sin suspender a esa hora.

## Qué decide y por qué

| Pieza | Regla | Origen |
|---|---|---|
| Señal | Conjunto de 20 señales: precio > media de 20–300 días y retorno > 0 en 20–365 días | `tendencia_backtest.py` |
| Tamaño | Peso = conjunto × min(1, 40 % / volatilidad de 30 días) | `mejoras_backtest.py` |
| Operar | Solo si el peso cambia ≥ 10 puntos (o para salir del todo), al cierre de las 00:00 UTC | `mejoras_backtest.py` |
| Costes | 0,15 % por operación (comisión + deslizamiento); la caja rinde el tipo del Tesoro de EE. UU. | |
| Retador | Pesos adaptativos (Hedge) sobre las 20 señales, reentrenados cada día; opera en paralelo, no decide | `mejoras_backtest.py` |

Simulación 2018-09 → 2026-12 con el mismo motor (cartera 50 % BTC / 50 % ETH):
campeón 33,5 % anual con caída máxima −29 %; comprar y mantener 26,5 % con −77 %.
Es una simulación: el pasado no garantiza el futuro.

## Predicción y acierto

El panel muestra qué predice el sistema a 1 día, 1 semana y 1 mes, y qué porcentaje acertó, agrupado por
la fecha en que se resolvió cada predicción: último cierre, 7 días, 30 días, en vivo y global (desde 2018).

- **Postura de la estrategia**: sube si al menos la mitad de las 20 señales son alcistas.
- **Probabilidad estadística**: frecuencia histórica de subida cuando las señales estaban en el mismo
  tramo que hoy, estimada solo con resultados ya conocidos (se reentrena con cada cierre).
- Referencias: «siempre sube» (acierto ingenuo) y acierto *ponderado* por el tamaño del movimiento.

Histórico 2018–2026: la postura acierta ~52 % (ponderado 54–59 %); la estadística ~50 %. La estrategia no
adivina la dirección diaria: gana porque acierta más en los movimientos grandes y limita las caídas.

## Estructura

- `app/estrategia.py` – señales, tamaño por volatilidad y aprendiz (funciones puras)
- `app/cartera.py` – cartera en papel con cantidades, caja y comisiones
- `app/motor.py` – sincronización, simulación, cierres diarios, recuperación, señal provisional
- `app/binance.py` – datos públicos de Binance (REST y WebSocket) y tipos del Tesoro
- `app/servidor.py` – API local (`/api/estado`, `/api/historial`, `/api/velas`) y WebSocket `/ws`
- `app/bandeja.py` – icono en la bandeja: arranca el servidor, abre el panel y captura el contexto diario
- `app/static/` – panel web (gráfico de velas en vivo con TradingView Lightweight Charts)
- `tests/` – pruebas sin red: paridad con la investigación, sin mirar al futuro, reanudación, API

```powershell
.venv\Scripts\python.exe -m pytest -q tests
```

## Contexto (módulos en evaluación)

Capas que solo podrían **reducir** la exposición y que solo se adoptan si superan unos criterios fijados antes
de ver los resultados (`hipotesis/*.yaml`; cada ejecución queda en `hipotesis/ejecuciones.jsonl`).

- `contexto/lago.py` – lago Parquet + DuckDB con dos fechas por dato: cuándo ocurrió y cuándo se conoció.
  Las consultas «a fecha de decisión» nunca ven datos publicados o revisados después.
- `contexto/derivados.py` – funding, interés abierto, prima del perpetuo, futuro trimestral (Binance) y DVOL
  (Deribit), todo público. `.venv\Scripts\python.exe -m contexto.derivados` descarga lo nuevo.
- `contexto/pruebas.py` – simulación con costes y umbral, ratio retorno/|CVaR 5 %|, bootstrap por bloques, Holm.
- `contexto/mvp_derivados.py` – evalúa H1–H4 → `resultados/contexto_derivados.html`.
- `contexto/evaluacion.py` – simulación, criterios registrados e informe HTML comunes a todas las fases.
- `contexto/documentos.py` – almacén de textos: un documento por URL canónica, fecha de primera aparición,
  solo título + resumen + enlace (nunca el artículo completo).
- `contexto/texto.py` – 13 RSS (prensa cripto, SEC, CFTC, ESMA, Fed, blogs de Ethereum y Bitcoin Core),
  versiones de GitHub y hackeos de DeFiLlama. Los RSS no tienen historia: se acumula desde 2026-12-02.
- `contexto/gdelt.py` – volumen diario de noticias por tema desde 2017 (GDELT, gratis). GDELT bloquea la IP
  (HTTP 429) durante horas si se le insiste: el relleno va a goteo desde el icono y es reanudable.
  Estado de la pausa en `data/lago/gdelt_estado.json`.
- `contexto/temas.py` – clasificador por reglas (v1), agrupación en historias con embeddings locales
  (bge-small, en `data/modelos/`), crecimiento de cada tema (7 frente a 90 días) y la página
  `resultados/contexto_temas.html`.
- `contexto/mvp_texto.py` – evalúa H5–H7 (hackeos y picos de noticias) → `resultados/contexto_texto.html`.
- `contexto/hechos.py` + `contexto/informe.py` – informe semanal (ver abajo).

### Informe semanal (Fase 2)

`resultados/informe_semanal.html` (copias en `resultados/informes/`, con el JSON de hechos, la salida bruta del
redactor y la validación). Flujo:

1. **Hechos** (`hechos.py`): el sistema calcula cada cifra y le da un identificador (MBTC, SETH, DBTC, Nhackeo1,
   E1, PH4…), con su fuente y enlace. Mercado y derivados: lo conocido al cierre de la semana. Noticias: los
   7 días hasta el cierre (o hasta ahora, si se genera a mano), solo historias y notas oficiales que mencionan
   cripto en título o resumen (`temas.es_cripto`). Las únicas relaciones históricas disponibles son las pruebas
   del propio sistema (hechos P…).
   Arriba va un resumen de 3 frases (mercado, posición, contexto) que combina varios hechos y pasa por el
   mismo validador; noticias y pruebas se muestran en listas por tema, con enlace directo a cada fuente.
2. **Redacción**: el LLM solo convierte los hechos en prosa, con salida JSON estructurada (cada frase lista los
   hechos que cita). Variable `VIGIA_LLM`: `auto` (por defecto: Claude si hay credenciales, si no Ollama si está
   en marcha, si no plantilla), `claude`, `ollama` o `plantilla` (sin LLM, siempre disponible).
3. **Validador** (sin LLM): descarta cada frase sin citas o con citas inexistentes, con cifras o fechas que no
   están en los hechos citados, con el signo cambiado («subió» con una cifra negativa), con lenguaje causal
   («debido a», «provocó», «impulsado por»…), predicciones o consejos, o con «históricamente/suele» sin citar
   una prueba P. Si descarta más del 25 %, el informe se hace por plantilla y se listan las frases rechazadas.

`.venv\Scripts\python.exe -m contexto.informe` genera el de los 7 días hasta el último cierre.

**Fase 1 (derivados), 2026-12-02: las 4 hipótesis descartadas.** Funding alto y prima trimestral alta no se
activaron ni una vez en el periodo reservado (2025-06 → 2026-12); el interés abierto mejoró allí pero no en
desarrollo y sin significación (p = 0,26); el tamaño con volatilidad implícita mejoró en desarrollo y empeoró
en el reservado. El conjunto de tendencia sigue sin cambios.

**Fase 3 (texto y eventos), 2026-12-03:** H5 (hackeo ≥ 100 M USD en los 7 días previos, DeFiLlama)
**descartada**: −3 % en desarrollo, +5,6 % sin significación en el reservado (p = 0,5). H6 y H7 (picos de
noticias regulatorias y de hackeos en GDELT) esperan a que termine el relleno de GDELT; entonces:
`.venv\Scripts\python.exe -m contexto.mvp_texto`. Las noticias capturadas sirven hoy como contexto
informativo (página «Noticias y temas»), no como filtro.

## Investigación previa

- `carry_backtest.py` – carry de funding (hoy rinde ~2–4 %: descartado como estrategia principal)
- `tendencia_backtest.py` – 40 reglas de tendencia, fuera de muestra, prueba contra el azar
- `mejoras_backtest.py` – tamaño por volatilidad (adoptado) y pesos adaptativos (solo como retador)
- `resultados/` – salidas y gráficos

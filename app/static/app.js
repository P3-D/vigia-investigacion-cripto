(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const LC = window.LightweightCharts;
  const NOMBRE = { BTCUSDT: "BTC", ETHUSDT: "ETH" };
  const SIMBOLOS = ["BTCUSDT", "ETHUSDT"];
  const SEG = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800 };
  const MODELOS = [
    { id: "campeon", nombre: "Campeón (decide)", color: "--s1" },
    { id: "retador", nombre: "Retador (aprende)", color: "--s2" },
    { id: "mantener", nombre: "Comprar y mantener", color: "--s3" },
  ];
  const num = (x, d = 2) => (x == null || !isFinite(x)) ? "—" : x.toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d });
  const pct = (x, d = 1, signo = false) => (x == null || !isFinite(x)) ? "—" : (signo && x > 0 ? "+" : "") + (x * 100).toFixed(d).replace(".", ",") + " %";
  const usd = (x) => num(x, 0) + " $";
  const txt = (tag, cls, t) => { const e = document.createElement(tag); if (cls) e.className = cls; if (t != null) e.textContent = t; return e; };

  let estado = null, historial = null;
  let simbolo = "BTCUSDT", intervalo = "1d", curvaModo = "vivo";
  let cuenta = null, predictor = "postura";

  /* ================= arranque ================= */
  async function arrancar() {
    try {
      const r = await fetch("/api/estado");
      const j = await r.json();
      if (!j.listo) { $("arranque-msg").textContent = j.mensaje; setTimeout(arrancar, 2500); return; }
      estado = j;
      $("arranque").hidden = true;
      $("principal").hidden = false;
      crearGrafico();
      crearGraficoCartera();
      await cargarHistorial();
      renderEstado();
      await cargarVelas();
      conectarMotor();
    } catch (e) {
      $("arranque-msg").textContent = "No hay conexión con el motor local. Arráncalo con: .venv\\Scripts\\python.exe -m app";
      setTimeout(arrancar, 3000);
    }
  }

  function conectarMotor() {
    const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.tipo === "estado") { estado = m.datos; renderEstado(); }
      else if (m.tipo === "cierre" || m.tipo === "listo") cargarHistorial().then(() => { pintarMarcadores(); renderCurvas(); });
    };
    ws.onclose = () => { setConexion("mal", "Motor local desconectado"); setTimeout(conectarMotor, 3000); };
  }

  async function cargarHistorial() {
    const r = await fetch("/api/historial");
    if (r.ok) historial = await r.json();
    renderOps(); renderEventos(); renderCurvas();
  }

  /* ================= gráfico de velas ================= */
  let chart, sVelas, sVol, sM50, sM200, velas = [], wsVelas = null, cargando = false, sinMas = false, clave = "";

  function opcionesBase() {
    return {
      autoSize: true,
      layout: { background: { type: "solid", color: css("--surface") }, textColor: css("--muted"), fontFamily: "IBM Plex Mono, Consolas, monospace", fontSize: 11 },
      grid: { vertLines: { color: css("--line") }, horzLines: { color: css("--line") } },
      rightPriceScale: { borderColor: css("--axis") },
      timeScale: { borderColor: css("--axis"), timeVisible: true, secondsVisible: false, rightOffset: 6 },
      crosshair: { mode: LC.CrosshairMode.Normal },
      localization: { locale: "es-ES" },
    };
  }

  function crearGrafico() {
    chart = LC.createChart($("grafico"), opcionesBase());
    sVelas = chart.addCandlestickSeries({ upColor: css("--up"), downColor: css("--down"), borderVisible: false,
      wickUpColor: css("--up"), wickDownColor: css("--down") });
    sVol = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol", lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    const linea = (color) => chart.addLineSeries({ color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    sM50 = linea(css("--s1")); sM200 = linea(css("--s2"));
    chart.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (r && r.from < 30) cargarAntiguas(); });
    chart.subscribeCrosshairMove(leyenda);
  }

  const volColor = (v) => (v.close >= v.open ? css("--up") : css("--down")) + "55";

  async function cargarVelas() {
    clave = simbolo + intervalo;
    const miClave = clave;
    if (wsVelas) { wsVelas.onclose = null; wsVelas.close(); wsVelas = null; }
    sinMas = false;
    const r = await fetch(`/api/velas?symbol=${simbolo}&interval=${intervalo}&limit=1000`);
    if (!r.ok || miClave !== clave) return;
    velas = await r.json();
    pintarVelas();
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, velas.length - 160), to: velas.length + 6 });
    pintarMarcadores();
    leyenda(null);
    suscribirVelas();
  }

  function pintarVelas() {
    sVelas.setData(velas.map(({ time, open, high, low, close }) => ({ time, open, high, low, close })));
    sVol.setData(velas.map((v) => ({ time: v.time, value: v.volume, color: volColor(v) })));
    pintarMedias();
  }

  function media(n, hasta) {
    const out = [];
    let s = 0;
    for (let i = 0; i < hasta; i++) {
      s += velas[i].close;
      if (i >= n) s -= velas[i - n].close;
      if (i >= n - 1) out.push({ time: velas[i].time, value: s / n });
    }
    return out;
  }
  function pintarMedias() {
    const ver = $("ver-medias").checked;
    sM50.setData(ver ? media(50, velas.length) : []);
    sM200.setData(ver ? media(200, velas.length) : []);
  }
  function mediaUltima(n) {
    if (velas.length < n) return null;
    let s = 0;
    for (let i = velas.length - n; i < velas.length; i++) s += velas[i].close;
    return { time: velas[velas.length - 1].time, value: s / n };
  }

  async function cargarAntiguas() {
    if (cargando || sinMas || !velas.length) return;
    cargando = true;
    const miClave = clave;
    try {
      const r = await fetch(`/api/velas?symbol=${simbolo}&interval=${intervalo}&end=${velas[0].time * 1000 - 1}&limit=1000`);
      const mas = r.ok ? await r.json() : [];
      if (miClave !== clave) return;
      const nuevas = mas.filter((v) => v.time < velas[0].time);
      if (nuevas.length === 0) { sinMas = true; return; }
      const rango = chart.timeScale().getVisibleLogicalRange();
      velas = nuevas.concat(velas);
      pintarVelas();
      pintarMarcadores();
      if (rango) chart.timeScale().setVisibleLogicalRange({ from: rango.from + nuevas.length, to: rango.to + nuevas.length });
    } finally { cargando = false; }
  }

  function suscribirVelas() {
    const miClave = clave;
    const ws = new WebSocket(`wss://stream.binance.com:9443/ws/${simbolo.toLowerCase()}@kline_${intervalo}`);
    wsVelas = ws;
    ws.onmessage = (ev) => {
      if (miClave !== clave) return;
      const k = JSON.parse(ev.data).k;
      const v = { time: k.t / 1000, open: +k.o, high: +k.h, low: +k.l, close: +k.c, volume: +k.v };
      const ult = velas[velas.length - 1];
      if (ult && ult.time === v.time) velas[velas.length - 1] = v;
      else if (!ult || v.time > ult.time) velas.push(v);
      else return;
      sVelas.update({ time: v.time, open: v.open, high: v.high, low: v.low, close: v.close });
      sVol.update({ time: v.time, value: v.volume, color: volColor(v) });
      if ($("ver-medias").checked) {
        const a = mediaUltima(50), b = mediaUltima(200);
        if (a) sM50.update(a);
        if (b) sM200.update(b);
      }
      $("vela-live").textContent = "● en vivo · " + new Date().toLocaleTimeString("es-ES");
      if (!ultimaLeyenda) leyenda(null);
    };
    ws.onclose = () => { if (wsVelas === ws) { $("vela-live").textContent = "reconectando…"; setTimeout(() => { if (wsVelas === ws) suscribirVelas(); }, 3000); } };
  }

  let ultimaLeyenda = null;
  function leyenda(p) {
    let v = null;
    if (p && p.time != null) { v = velas.find((x) => x.time === p.time); ultimaLeyenda = v; }
    else { ultimaLeyenda = null; v = velas[velas.length - 1]; }
    const box = $("leyenda"); box.textContent = "";
    if (!v) return;
    const dec = v.close < 100 ? 3 : 2;
    const cambio = v.close / v.open - 1;
    box.append(txt("span", null, NOMBRE[simbolo] + "/USDT " + intervalo.toUpperCase()));
    for (const [l, x] of [["A", v.open], ["Máx", v.high], ["Mín", v.low], ["C", v.close]]) {
      const s = txt("span", null, l + " "); s.append(txt("b", null, num(x, dec))); box.append(s);
    }
    box.append(txt("span", cambio >= 0 ? "up" : "down", pct(cambio, 2, true)));
    if ($("ver-medias").checked) {
      const i = velas.indexOf(v);
      for (const [n, color] of [[50, "--s1"], [200, "--s2"]]) {
        if (i >= n - 1) {
          let s = 0; for (let j = i - n + 1; j <= i; j++) s += velas[j].close;
          const e = txt("span", null, "Media " + n + " "); e.style.color = css(color); e.append(txt("b", null, num(s / n, dec))); box.append(e);
        }
      }
    }
  }

  function ajustarTiempo(t) {
    if (intervalo === "1w") { const d = Math.floor(t / 86400); return (d - ((d + 3) % 7)) * 86400; }
    return t - (t % SEG[intervalo]);
  }

  function pintarMarcadores() {
    if (!sVelas) return;
    if (!$("ver-ops").checked || !historial || !estado) { sVelas.setMarkers([]); return; }
    const inicio = Date.parse(estado.inicio) / 1000;
    const tiempos = new Set(velas.map((v) => v.time));
    const ops = historial.simulacion.ops
      .map((o) => ({ ...o, t: Date.parse(o.fecha + "T00:00:00Z") / 1000, vivo: false }))
      .filter((o) => o.t < inicio - 86400)
      .concat(historial.operaciones.filter((o) => o.modelo === "campeon")
        .map((o) => ({ ...o, t: (o.motivo === "entrada inicial" ? Date.parse(o.ts) : Date.parse(o.fecha + "T00:00:00Z")) / 1000, vivo: true })))
      .filter((o) => o.symbol === simbolo);
    const marcas = [];
    for (const o of ops) {
      const t = ajustarTiempo(o.t);
      if (!tiempos.has(t)) continue;
      const compra = o.lado === "compra";
      marcas.push({ time: t, position: compra ? "belowBar" : "aboveBar", color: compra ? css("--up") : css("--down"),
        shape: compra ? "arrowUp" : "arrowDown", text: (o.vivo ? "● " : "") + Math.round(o.peso_despues * 100) + "%" });
    }
    marcas.sort((a, b) => a.time - b.time);
    sVelas.setMarkers(marcas);
  }

  /* ================= estado en vivo ================= */
  function setConexion(cls, texto) {
    const p = $("conexion"); p.className = "pill " + cls; p.lastElementChild.textContent = texto;
  }

  function renderEstado() {
    if (!estado) return;
    // Precios
    const tk = $("tickers"); tk.textContent = "";
    for (const s of SIMBOLOS) {
      const p = estado.precios[s]; if (!p) continue;
      const d = txt("div", "tk");
      d.append(txt("span", null, NOMBRE[s] + " / USDT"), txt("b", null, num(p.precio, 2)), txt("small", p.cambio_24h >= 0 ? "up" : "down", pct(p.cambio_24h, 2, true) + " 24 h"));
      tk.append(d);
    }
    const c = estado.conexion;
    if (c.binance) setConexion("ok", "Binance en vivo");
    else setConexion("mal", "Reconectando con Binance…");
    cuenta = estado.cierre_en_seg;
    renderSenales();
    renderKpis();
    renderPesos();
    renderPrediccion();
    actualizarPuntoVivo();
  }

  function renderSenales() {
    const box = $("senales"); box.textContent = "";
    for (const s of SIMBOLOS) {
      const of = estado.oficial[s], pr = estado.provisional[s] || null, man = estado.carteras.campeon?.mangas[s];
      const card = txt("div", "activo");
      const h = txt("div", "activo-h"); h.append(txt("b", null, NOMBRE[s]), txt("span", null, num(estado.precios[s]?.precio, 2) + " $"));
      const par = txt("div", "par");
      const d1 = txt("div", "dato"); d1.append(txt("span", "l", "Exposición objetivo"), txt("span", "v", pct(of.objetivo, 0)), txt("span", "s", "decidida al cierre " + of.fecha));
      const d2 = txt("div", "dato"); d2.append(txt("span", "l", "Peso en la cartera"), txt("span", "v", pct(man?.peso, 0)), txt("span", "s", man ? usd(man.valor) : "—"));
      par.append(d1, d2);
      const n = Object.values(of.senales).filter((x) => x === 1).length;
      const exp = txt("div", "dato");
      exp.append(txt("span", "l", `${n} de 20 señales compradas · conjunto ${pct(of.conjunto, 0)} × escala ${num(of.escala, 2)} (vol. 30 d ${pct(of.vol, 0)})`));
      const barra = txt("div", "barra"); const bi = document.createElement("i"); bi.style.width = Math.round((of.objetivo || 0) * 100) + "%"; barra.append(bi);
      exp.append(barra);
      const chips = txt("div", "chips");
      const fuente = pr ? pr.senales : of.senales;
      for (const [k, v] of Object.entries(fuente)) {
        const ch = txt("span", "chip" + (v === 1 ? " on" : "") + (pr && pr.senales[k] !== of.senales[k] ? " cambio" : ""), k);
        ch.title = (k.startsWith("m") ? `Precio sobre su media de ${k.slice(1)} días` : `Retorno positivo en ${k.slice(1)} días`) + (v === 1 ? ": sí" : ": no");
        chips.append(ch);
      }
      const prov = txt("div", "provisional");
      if (pr) {
        const f1 = txt("div", "fila"); f1.append(txt("span", null, "Si el día cerrara ahora"));
        const b = txt("b", null, pct(pr.objetivo, 0)); f1.append(b);
        const f2 = txt("div", "fila"); f2.append(txt("span", null, "Acción prevista del campeón"));
        const pill = txt("span", "pill " + (pr.accion === "mantener" ? "" : pr.accion)); pill.append(txt("i", "dot"), document.createTextNode(pr.accion === "mantener" ? "Sin cambios" : pr.accion === "comprar" ? "Comprar" : "Vender"));
        f2.append(pill);
        const f3 = txt("div", "fila"); f3.append(txt("span", null, "El retador propondría"), txt("b", null, pct(pr.objetivo_reto, 0)));
        prov.append(f1, f2, f3, txt("p", "nota", "Los recuadros punteados son señales que cambiarían respecto al último cierre."));
      }
      card.append(h, par, exp, chips, prov);
      box.append(card);
    }
  }

  /* ================= cartera ================= */
  let chartC, seriesC = {};
  function crearGraficoCartera() {
    chartC = LC.createChart($("grafico-cartera"), { ...opcionesBase(), timeScale: { borderColor: css("--axis"), timeVisible: false } });
    for (const m of MODELOS) seriesC[m.id] = chartC.addLineSeries({ color: css(m.color), lineWidth: 2, priceLineVisible: false, lastValueVisible: true });
    const lg = $("leyenda-c");
    for (const m of MODELOS) { const s = txt("span"); const k = txt("i", "key"); k.style.background = css(m.color); s.append(k, document.createTextNode(m.nombre)); lg.append(s); }
  }

  function puntosVivo(m) {
    const pts = (historial?.vivo[m] || []).map(([f, v]) => ({ time: Math.floor((f.length === 10 ? Date.parse(f + "T00:00:00Z") + 86400000 : Date.parse(f)) / 1000), value: v }));
    pts.sort((a, b) => a.time - b.time);
    return pts.filter((p, i) => i === 0 || p.time > pts[i - 1].time);
  }

  function renderCurvas() {
    if (!chartC || !historial) return;
    for (const m of MODELOS) {
      if (curvaModo === "sim") {
        const sim = historial.simulacion;
        seriesC[m.id].setData(sim.fechas.map((f, i) => ({ time: Date.parse(f + "T00:00:00Z") / 1000 + 86400, value: sim.curvas[m.id][i] })));
      } else seriesC[m.id].setData(puntosVivo(m.id));
    }
    chartC.timeScale().fitContent();
    renderKpis();
    actualizarPuntoVivo();
  }

  function actualizarPuntoVivo() {
    if (curvaModo !== "vivo" || !estado?.carteras || !historial) return;
    const t = Math.floor(Date.now() / 1000);
    for (const m of MODELOS) {
      const pts = puntosVivo(m.id), c = estado.carteras[m.id];
      if (!c) continue;
      if (!pts.length || t > pts[pts.length - 1].time) {
        try { seriesC[m.id].update({ time: t, value: c.valor }); } catch (e) { /* punto anterior más reciente */ }
      }
    }
  }

  function renderKpis() {
    const box = $("kpis"); box.textContent = "";
    if (!estado) return;
    for (const m of MODELOS) {
      const k = txt("div", "kpi");
      const t = txt("span", "t"); const key = txt("i", "key"); key.style.background = css(m.color); t.append(key, document.createTextNode(m.nombre));
      if (curvaModo === "sim" && historial) {
        const mt = historial.simulacion.metricas[m.id] || {};
        k.append(t, txt("span", "v", pct(mt.cagr, 1) + " anual"), txt("span", "s", `caída máx. ${pct(mt.max_dd, 0)} · vol. ${pct(mt.vol, 0)} · costes ${usd(historial.simulacion.costes[m.id])}`));
      } else {
        const c = estado.carteras[m.id]; if (!c) continue;
        k.append(t, txt("span", "v", usd(c.valor)), txt("span", "s " + (c.rendimiento >= 0 ? "up" : "down"), `${pct(c.rendimiento, 2, true)} desde el inicio · costes ${num(c.costes, 2)} $`));
      }
      box.append(k);
    }
    const ini = estado.inicio ? new Date(estado.inicio).toLocaleString("es-ES") : "";
    $("nota-cartera").textContent = curvaModo === "sim"
      ? "Misma lógica y mismos costes que en vivo, aplicada desde septiembre de 2018 con 10.000 USD (mitad BTC, mitad ETH). Es una simulación: el pasado no garantiza el futuro."
      : `En vivo desde ${ini}. Capital en papel de 10.000 USD, mitad para BTC y mitad para ETH; la caja rinde el tipo de las letras del Tesoro.`;
  }

  /* ================= predicción y acierto ================= */
  const H_NOMBRE = { "1d": "1 día", "7d": "1 semana", "30d": "1 mes" };
  const VENTANAS = [["dia", "Último cierre"], ["semana", "7 días"], ["mes", "30 días"], ["vivo", "En vivo"], ["global", "Global"]];
  const fechaCorta = (f) => { const [a, m, d] = f.split("-"); return `${d}/${m}/${a.slice(2)}`; };
  let firmaPred = "";
  function renderPrediccion() {
    const pr = estado.prediccion; if (!pr) return;
    const firma = predictor + pr.fecha + pr.desde_vivo;
    if (firma === firmaPred) return;
    firmaPred = firma;
    $("pred-explica").textContent = predictor === "postura"
      ? `Lo que «opina» la estrategia al cierre del ${fechaCorta(pr.fecha)}: sube si al menos la mitad de sus 20 señales son alcistas. La cifra es el acuerdo entre señales (100 % = todas coinciden).`
      : `Probabilidad de subida según cómo se comportó el precio, en el pasado ya conocido, cuando las señales estaban en el mismo tramo que hoy. Se recalcula con cada cierre nuevo.`;
    const box = $("pred-activos"); box.textContent = "";
    for (const s of SIMBOLOS) {
      const a = pr.activos[s]; if (!a) continue;
      const cont = txt("div", "pred-activo");
      cont.append(txt("h3", null, NOMBRE[s]));
      const hoy = txt("div", "pred-hoy");
      for (const h of Object.keys(H_NOMBRE)) {
        const p = a.hoy[predictor][h];
        const t = txt("div", "ph");
        const sube = p.pred === "sube";
        const v = txt("span", "v " + (p.pred ? (sube ? "up" : "down") : ""), p.pred ? (sube ? "↑ Sube" : "↓ Baja") : "—");
        const conf = predictor === "postura" ? `acuerdo ${pct(p.confianza, 0)}` : `prob. ${pct(sube ? p.p : 1 - p.p, 0)}`;
        t.append(txt("span", "l", "En " + H_NOMBRE[h]), v, txt("span", "s", `${conf} · vence ${fechaCorta(p.resuelve)}`));
        hoy.append(t);
      }
      cont.append(hoy);
      const tb = txt("table", "tabla-acierto");
      const hr = tb.createTHead().insertRow();
      hr.append(txt("th", null, "Acierto"));
      for (const [, n] of VENTANAS) hr.append(txt("th", null, n));
      const body = tb.createTBody();
      for (const h of Object.keys(H_NOMBRE)) {
        const r = body.insertRow();
        r.insertCell().textContent = "a " + H_NOMBRE[h];
        for (const [w] of VENTANAS) {
          const c = a.acierto[predictor][h][w];
          const td = r.insertCell();
          if (!c || !c.n) { td.className = "vacio"; td.append(txt("b", null, "—"), txt("small", null, w === "vivo" ? "aún sin resolver" : "sin datos")); continue; }
          if (c.acierto > c.siempre_sube) td.className = "mejor";
          const principal = c.n === 1 ? (c.acierto === 1 ? "✓ acertó" : "✗ falló") : pct(c.acierto, 0);
          const sub = w === "global" ? `ref. ${pct(c.siempre_sube, 0)} · pond. ${pct(c.ponderado, 0)}` : (c.n === 1 ? "1 predicción" : `${c.aciertos} de ${c.n}`);
          td.append(txt("b", null, principal), txt("small", null, sub));
          td.title = `${c.aciertos} aciertos de ${c.n} predicciones resueltas desde ${c.desde}\n` +
            `Siempre «sube» habría acertado: ${pct(c.siempre_sube, 1)}\n` +
            `Acierto ponderado por tamaño del movimiento: ${pct(c.ponderado, 1)}`;
        }
      }
      const envoltura = txt("div", "tbl"); envoltura.append(tb);
      cont.append(envoltura);
      box.append(cont);
    }
  }

  /* ================= aprendizaje ================= */
  let firmaPesos = "";
  function renderPesos() {
    const ap = estado.aprendizaje;
    const firma = JSON.stringify(ap);
    if (firma === firmaPesos) return;
    firmaPesos = firma;
    const box = $("pesos"); box.textContent = "";
    for (const s of SIMBOLOS) {
      const a = ap[s];
      const cont = txt("div");
      const h = txt("h3", null, NOMBRE[s]); h.append(txt("span", null, `${a.dias.toLocaleString("es-ES")} días de entrenamiento`));
      cont.append(h);
      const pares = Object.entries(a.pesos).sort((x, y) => y[1] - x[1]);
      const max = Math.max(0.1, ...pares.map((p) => p[1]));
      for (const [k, w] of pares) {
        const f = txt("div", "pfila");
        const bar = txt("div", "pbar"); const i = document.createElement("i"); i.style.width = (w / max * 100) + "%";
        const u = document.createElement("u"); u.style.left = (0.05 / max * 100) + "%"; u.title = "Peso igual (5 %)";
        bar.append(i, u);
        f.append(txt("span", null, k), bar, txt("span", null, pct(w, 1)));
        f.title = (k.startsWith("m") ? `Precio sobre su media de ${k.slice(1)} días` : `Retorno positivo en ${k.slice(1)} días`);
        cont.append(f);
      }
      box.append(cont);
    }
    box.append(txt("p", "nota", "La línea vertical marca el peso igual (5 %) que usa el campeón."));
  }

  /* ================= operaciones y registro ================= */
  function renderOps() {
    const t = $("tabla-ops"); t.textContent = "";
    const ops = historial?.operaciones || [];
    $("ops-n").textContent = ops.length ? `${ops.length} operaciones en vivo` : "Aún no hay operaciones en vivo";
    const hr = t.createTHead().insertRow();
    for (const h of ["Fecha", "Modelo", "Activo", "Lado", "Valor", "Precio", "Peso", "Coste", "Motivo"]) hr.append(txt("th", null, h));
    const b = t.createTBody();
    for (const o of ops) {
      const r = b.insertRow();
      const c = (v, cls) => { const td = r.insertCell(); td.textContent = v; if (cls) td.className = cls; };
      c(o.motivo === "entrada inicial" ? new Date(o.ts).toLocaleString("es-ES") : o.fecha);
      c({ campeon: "Campeón", retador: "Retador", mantener: "Mantener" }[o.modelo] || o.modelo);
      c(NOMBRE[o.symbol] || o.symbol);
      c(o.lado === "compra" ? "Compra" : "Venta", o.lado === "compra" ? "up" : "down");
      c(usd(o.valor_usd)); c(num(o.precio, 2)); c(`${pct(o.peso_antes, 0)} → ${pct(o.peso_despues, 0)}`); c(num(o.coste, 2)); c(o.motivo);
    }
  }

  function renderEventos() {
    const ul = $("eventos"); ul.textContent = "";
    for (const e of historial?.eventos || []) {
      const li = txt("li", e.tipo);
      li.append(txt("time", null, new Date(e.ts).toLocaleString("es-ES")), txt("span", null, e.mensaje));
      ul.append(li);
    }
  }

  /* ================= controles ================= */
  function seg(id, onSel) {
    $(id).addEventListener("click", (ev) => {
      const b = ev.target.closest("button"); if (!b) return;
      $(id).querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      onSel(b.dataset.v);
    });
  }
  seg("sel-simbolo", (v) => { simbolo = v; cargarVelas(); });
  seg("sel-intervalo", (v) => { intervalo = v; cargarVelas(); });
  seg("sel-curva", (v) => { curvaModo = v; renderCurvas(); });
  seg("sel-predictor", (v) => { predictor = v; firmaPred = ""; renderPrediccion(); });
  $("ver-medias").addEventListener("change", () => { pintarMedias(); leyenda(null); });
  $("ver-ops").addEventListener("change", pintarMarcadores);

  setInterval(() => {
    if (cuenta == null) return;
    cuenta = Math.max(0, cuenta - 1);
    const h = String(Math.floor(cuenta / 3600)).padStart(2, "0"), m = String(Math.floor(cuenta / 60) % 60).padStart(2, "0"), s = String(cuenta % 60).padStart(2, "0");
    $("cuenta").textContent = `${h}:${m}:${s}`;
  }, 1000);

  if (!LC) { $("arranque-msg").textContent = "No se pudo cargar la librería de gráficos (se necesita conexión a internet)."; return; }
  arrancar();
})();

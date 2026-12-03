/*
 * Motor de seguimiento de tendencia (solo largo o en caja). Port 1:1 de tendencia_backtest.py.
 * Datos: { fecha[], close[] } por símbolo y { tbill: { "YYYY-MM": tasa_anual_decimal } }.
 */
(function (root) {
  "use strict";

  const N_SMA = [20, 30, 50, 75, 100, 125, 150, 175, 200, 225, 250, 300];
  const L_MOM = [20, 30, 60, 90, 120, 180, 250, 365];

  function mediaMovil(c, n) {
    const out = new Array(c.length).fill(NaN);
    let s = 0;
    for (let i = 0; i < c.length; i++) {
      s += c[i];
      if (i >= n) s -= c[i - n];
      if (i >= n - 1) out[i] = s / n;
    }
    return out;
  }

  function senalSma(c, n, banda) {
    const m = mediaMovil(c, n);
    const w = new Array(c.length).fill(NaN);
    if (!banda) {
      for (let i = 0; i < c.length; i++) if (!Number.isNaN(m[i])) w[i] = c[i] > m[i] ? 1 : 0;
      return w;
    }
    let pos = 0;
    for (let i = 0; i < c.length; i++) {
      if (Number.isNaN(m[i])) continue;
      if (pos === 0 && c[i] > m[i] * (1 + banda)) pos = 1;
      else if (pos === 1 && c[i] < m[i] * (1 - banda)) pos = 0;
      w[i] = pos;
    }
    return w;
  }

  function senalCruce(c, f, s) {
    const mf = mediaMovil(c, f), ms = mediaMovil(c, s);
    return c.map((_, i) => (Number.isNaN(ms[i]) ? NaN : mf[i] > ms[i] ? 1 : 0));
  }

  function senalMom(c, L) {
    return c.map((x, i) => (i < L ? NaN : x / c[i - L] - 1 > 0 ? 1 : 0));
  }

  function senalConjunto(c) {
    const sen = N_SMA.map((n) => senalSma(c, n, 0)).concat(L_MOM.map((L) => senalMom(c, L)));
    return c.map((_, i) => {
      let s = 0;
      for (const x of sen) { if (Number.isNaN(x[i])) return NaN; s += x[i]; }
      return s / sen.length;
    });
  }

  function senal(c, regla) {
    switch (regla.tipo) {
      case "sma": return senalSma(c, regla.n, regla.banda || 0);
      case "cruce": return senalCruce(c, regla.f, regla.s);
      case "mom": return senalMom(c, regla.L);
      case "conjunto": return senalConjunto(c);
      case "bh": return c.map(() => 1);
      default: throw new Error("Regla desconocida");
    }
  }

  function retrasar(w, lag) {
    if (!lag) return w;
    return w.map((_, i) => (i < lag ? NaN : w[i - lag]));
  }

  function rfDiario(fecha, tbill) {
    const meses = Object.keys(tbill).sort();
    const out = new Array(fecha.length);
    let ult = null;
    for (let i = 0; i < fecha.length; i++) {
      const k = fecha[i].slice(0, 7);
      if (k in tbill) ult = tbill[k];
      out[i] = ult;
    }
    const primero = out.find((x) => x != null) ?? tbill[meses[0]];
    return out.map((x) => (x == null ? primero : x) / 365);
  }

  function rango(fecha, inicio, fin) {
    let a = 0, b = fecha.length;
    if (inicio) while (a < b && fecha[a] < inicio) a++;
    if (fin) while (b > a && fecha[b - 1] > fin) b--;
    return [a, b];
  }

  /* Rendimientos diarios netos en [inicio, fin]. w: señal en todo el historial. */
  function backtest(close, rf, w, a, b, coste) {
    const n = b - a, r = new Array(n);
    let prev = 0;
    for (let k = 0; k < n; k++) {
      const i = a + k;
      const wi = Number.isNaN(w[i]) ? 0 : w[i];
      const giro = Math.abs(wi - prev);
      const ret = close[i] / close[i - 1] - 1;
      r[k] = k === 0 ? -coste * giro : prev * ret + (1 - prev) * rf[i] - coste * giro;
      prev = wi;
    }
    return r;
  }

  function metricas(r, rfSlice, wSlice) {
    const n = r.length, anios = n / 365;
    let eq = 1, pico = 1, dd = 0, sm = 0;
    const exc = new Array(n);
    for (let i = 0; i < n; i++) {
      eq *= 1 + r[i];
      pico = Math.max(pico, eq);
      dd = Math.min(dd, eq / pico - 1);
      exc[i] = r[i] - rfSlice[i];
      sm += exc[i];
    }
    const me = sm / n;
    let v = 0, vr = 0, mr = 0;
    for (let i = 0; i < n; i++) mr += r[i];
    mr /= n;
    for (let i = 0; i < n; i++) { v += (exc[i] - me) ** 2; vr += (r[i] - mr) ** 2; }
    const sd = Math.sqrt(v / (n - 1));
    const cagr = Math.pow(eq, 1 / anios) - 1;
    const out = { cagr, vol: Math.sqrt(vr / (n - 1)) * Math.sqrt(365), sharpe: sd > 0 ? (me / sd) * Math.sqrt(365) : NaN,
                  max_dd: dd, calmar: dd < 0 ? cagr / Math.abs(dd) : NaN, final: eq };
    if (wSlice) {
      let e = 0, g = 0;
      for (let i = 0; i < n; i++) {
        const wi = Number.isNaN(wSlice[i]) ? 0 : wSlice[i];
        e += wi;
        if (i > 0) g += Math.abs(wi - (Number.isNaN(wSlice[i - 1]) ? 0 : wSlice[i - 1]));
      }
      out.exposicion = e / n;
      out.giro_anio = g / anios;
    }
    return out;
  }

  function equity(r) {
    const out = new Array(r.length);
    let e = 1;
    for (let i = 0; i < r.length; i++) { e *= 1 + r[i]; out[i] = e; }
    return out;
  }

  function anual(fecha, r) {
    const out = [];
    let acc = 1;
    for (let i = 0; i < r.length; i++) {
      acc *= 1 + r[i];
      if (i === r.length - 1 || fecha[i + 1].slice(0, 4) !== fecha[i].slice(0, 4)) {
        out.push({ anio: +fecha[i].slice(0, 4), retorno: acc - 1 });
        acc = 1;
      }
    }
    return out;
  }

  /* Ejecuta una regla sobre un activo o una cartera 50/50 (rebalanceo diario). */
  function ejecutar(datos, activo, regla, p) {
    const syms = activo === "cartera" ? ["BTCUSDT", "ETHUSDT"] : [activo];
    const base = datos.simbolos[syms[0]];
    const rf = rfDiario(base.fecha, datos.tbill);
    const [a, b] = rango(base.fecha, p.inicio, p.fin);
    if (b - a < 30) throw new Error("Periodo demasiado corto");
    const piezas = syms.map((s) => {
      const d = datos.simbolos[s];
      const w = retrasar(senal(d.close, regla), p.retraso || 0);
      const one = d.close.map(() => 1);
      return {
        r: backtest(d.close, rf, w, a, b, p.coste),
        bh: backtest(d.close, rf, one, a, b, p.coste),
        w: w.slice(a, b),
      };
    });
    const mezcla = (k) => piezas[0][k].map((_, i) => piezas.reduce((s, x) => s + x[k][i], 0) / piezas.length);
    const r = piezas.length === 1 ? piezas[0].r : mezcla("r");
    const bh = piezas.length === 1 ? piezas[0].bh : mezcla("bh");
    const w = piezas.length === 1 ? piezas[0].w : mezcla("w");
    const rfS = rf.slice(a, b);
    if (p.sinCaja) {
      // La caja no rinde: se resta el rendimiento de la caja de la parte no invertida
      for (let i = 1; i < r.length; i++) {
        const wPrev = Number.isNaN(w[i - 1]) ? 0 : w[i - 1];
        r[i] -= (1 - wPrev) * rfS[i];
      }
    }
    const fecha = base.fecha.slice(a, b);
    const ret = syms.map((s) => { const c = datos.simbolos[s].close; return fecha.map((_, k) => c[a + k] / c[a + k - 1] - 1); });
    return { fecha, r, bh, w, rf: rfS, m: metricas(r, rfS, w), mbh: metricas(bh, rfS, null),
             azar: { ret, ws: piezas.map((x) => x.w), rfEf: p.sinCaja ? rfS.map(() => 0) : rfS, coste: p.coste } };
  }

  /* Prueba contra el azar: desplaza circularmente el calendario de posiciones. */
  function pruebaAzar(res, nSim, semilla) {
    let s = semilla >>> 0 || 7;
    const rnd = () => { s = (s + 0x6d2b79f5) >>> 0; let t = s; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    const N = res.r.length, real = res.m.sharpe;
    const { ret, rfEf, coste } = res.azar;
    const ws = res.azar.ws.map((w) => w.map((x) => (Number.isNaN(x) ? 0 : x)));
    let mayores = 0;
    const sims = [];
    const r = new Array(N);
    for (let k = 0; k < nSim; k++) {
      const off = 60 + Math.floor(rnd() * (N - 120));
      r.fill(0);
      ws.forEach((w, j) => {  // mismo desplazamiento para todos los activos de la cartera
        let prev = 0;
        for (let i = 0; i < N; i++) {
          const wi = w[(i - off + N) % N];
          const giro = Math.abs(wi - prev);
          r[i] += (i === 0 ? -coste * giro : prev * ret[j][i] + (1 - prev) * rfEf[i] - coste * giro) / ws.length;
          prev = wi;
        }
      });
      const sh = metricas(r, res.rf, null).sharpe;
      sims.push(sh);
      if (sh >= real) mayores++;
    }
    sims.sort((x, y) => x - y);
    return { p: mayores / nSim, mediana: sims[Math.floor(nSim / 2)], real };
  }

  const api = { N_SMA, L_MOM, mediaMovil, senal, senalSma, senalCruce, senalMom, senalConjunto,
                retrasar, rfDiario, rango, backtest, metricas, equity, anual, ejecutar, pruebaAzar };
  root.TendenciaSim = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);

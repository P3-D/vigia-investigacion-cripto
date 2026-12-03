/*
 * Motor de simulación del carry de funding delta-neutral.
 * Port 1:1 de simular() en carry_backtest.py (mismos supuestos). Funciona en navegador y en Node.
 * Datos de entrada por símbolo: { fecha[], high[], close[], fu[], fr[], n[] } (una fila por día UTC).
 */
(function (root) {
  "use strict";

  const DEFAULTS = {
    capital: 10000,
    apalancamiento: 3,
    fee_spot: 0.001,
    fee_perp: 0.0005,
    slippage: 0.0002,
    mmr: 0.004,
    banda: 0.1,
    modo: "siempre",
    lookback: 7,
    umbral_entrada: 0.05,
    umbral_salida: 0.0,
    rend_caja: 0.0,
    inicio: null,
    fin: null,
  };

  function recortar(d, inicio, fin) {
    let a = 0, b = d.fecha.length;
    if (inicio) while (a < b && d.fecha[a] < inicio) a++;
    if (fin) while (b > a && d.fecha[b - 1] > fin) b--;
    const out = {};
    for (const k of Object.keys(d)) out[k] = d[k].slice(a, b);
    return out;
  }

  function mediaMovil(x, n) {
    const out = new Array(x.length).fill(NaN);
    let s = 0;
    for (let i = 0; i < x.length; i++) {
      s += x[i];
      if (i >= n) s -= x[i - n];
      if (i >= n - 1) out[i] = s / n;
    }
    return out;
  }

  function simular(datos, params) {
    const p = Object.assign({}, DEFAULTS, params || {});
    const d = recortar(datos, p.inicio, p.fin);
    const N_DIAS = d.fecha.length;
    if (N_DIAS < 2) throw new Error("Rango de fechas demasiado corto");

    const L = p.apalancamiento;
    const costeLado = p.fee_spot + p.fee_perp + 2 * p.slippage;
    const senal = mediaMovil(d.fr, p.lookback).map((v) => v * 365);

    let caja = p.capital, qty = 0, colat = 0, ps = 0, enPos = false;
    const c = { liquidaciones: 0, rebalanceos: 0, entradas: 0, salidas: 0, costes: 0,
                funding_cobrado: 0, funding_pagado: 0, dias_dentro: 0 };
    const eq = new Array(N_DIAS);
    const eventos = [];

    function entrar(E, P) {
      const coste = (E * L) / (1 + L) * costeLado;
      E -= coste;
      const N = (E * L) / (1 + L);
      qty = N / P; colat = N / L; ps = P;
      c.costes += coste;
    }

    for (let i = 0; i < N_DIAS; i++) {
      const high = d.high[i], close = d.close[i];
      if (enPos) {
        c.dias_dentro++;
        const pLiq = (colat + qty * ps) / (qty * (1 + p.mmr));
        if (high >= pLiq) {
          c.liquidaciones++;
          eventos.push({ fecha: d.fecha[i], tipo: "liquidacion", precio: pLiq });
          caja = qty * pLiq;
          qty = colat = ps = 0; enPos = false;
          entrar(caja, pLiq);
          enPos = true;
        } else {
          const ingreso = qty * d.fu[i];
          colat += ingreso;
          if (ingreso >= 0) c.funding_cobrado += ingreso; else c.funding_pagado += ingreso;
          if (Math.abs(close / ps - 1) > p.banda) {
            let E = colat + qty * ps;
            const qObj = (E * L) / (1 + L) / close;
            const coste = Math.abs(qObj - qty) * close * costeLado;
            c.costes += coste; c.rebalanceos++;
            E -= coste;
            const N = (E * L) / (1 + L);
            qty = N / close; colat = N / L; ps = close;
          }
        }
      } else {
        caja *= 1 + p.rend_caja / 365;
      }

      let quiero;
      if (p.modo === "siempre") quiero = true;
      else {
        const s = senal[i];
        if (Number.isNaN(s)) quiero = false;
        else if (enPos) quiero = s >= p.umbral_salida;
        else quiero = s > p.umbral_entrada;
      }

      if (enPos && !quiero) {
        const coste = qty * close * costeLado;
        c.costes += coste;
        caja = colat + qty * ps - coste;
        qty = colat = ps = 0; enPos = false;
        c.salidas++;
        eventos.push({ fecha: d.fecha[i], tipo: "salida", precio: close });
      } else if (!enPos && quiero) {
        entrar(caja, close);
        caja = 0; enPos = true;
        c.entradas++;
        eventos.push({ fecha: d.fecha[i], tipo: "entrada", precio: close });
      }
      eq[i] = enPos ? colat + qty * ps : caja;
    }

    return { fecha: d.fecha, equity: eq, eventos, metricas: metricas(d.fecha, eq, c, p),
             anual: retornosAnuales(d.fecha, eq) };
  }

  function dias(a, b) {
    return Math.round((Date.parse(b) - Date.parse(a)) / 86400000) || 1;
  }

  function metricas(fecha, eq, c, p) {
    const n = eq.length, fin = eq[n - 1];
    let pico = -Infinity, dd = 0;
    const r = [];
    for (let i = 0; i < n; i++) {
      pico = Math.max(pico, eq[i]);
      dd = Math.min(dd, eq[i] / pico - 1);
      if (i > 0) r.push(eq[i] / eq[i - 1] - 1);
    }
    const m = r.reduce((a, b) => a + b, 0) / r.length;
    const varz = r.reduce((a, b) => a + (b - m) ** 2, 0) / (r.length - 1);
    return {
      desde: fecha[0], hasta: fecha[n - 1], capital_final: fin,
      retorno_total: fin / p.capital - 1,
      cagr: Math.pow(fin / p.capital, 365 / dias(fecha[0], fecha[n - 1])) - 1,
      max_drawdown: dd, volatilidad_anual: Math.sqrt(varz) * Math.sqrt(365),
      pct_tiempo_dentro: c.dias_dentro / n,
      liquidaciones: c.liquidaciones, rebalanceos: c.rebalanceos, entradas: c.entradas,
      salidas: c.salidas, costes: c.costes, funding_cobrado: c.funding_cobrado,
      funding_pagado: c.funding_pagado,
    };
  }

  function retornosAnuales(fecha, eq) {
    const out = [];
    let base = eq[0];
    for (let i = 0; i < fecha.length; i++) {
      const anio = fecha[i].slice(0, 4);
      const ultimo = i === fecha.length - 1 || fecha[i + 1].slice(0, 4) !== anio;
      if (ultimo) { out.push({ anio: +anio, retorno: eq[i] / base - 1 }); base = eq[i]; }
    }
    return out;
  }

  /* Funding bruto por año (sin estrategia): media por evento × 1095 eventos/año. */
  function fundingAnual(d) {
    const acc = {};
    for (let i = 0; i < d.fecha.length; i++) {
      const a = d.fecha[i].slice(0, 4);
      acc[a] = acc[a] || { s: 0, n: 0 };
      acc[a].s += d.fr[i]; acc[a].n += d.n[i];
    }
    return Object.keys(acc).map((a) => ({ anio: +a, funding: (acc[a].s / acc[a].n) * 1095 }));
  }

  function fundingReciente(d, nDias) {
    let s = 0, n = 0;
    for (let i = Math.max(0, d.fecha.length - nDias); i < d.fecha.length; i++) { s += d.fr[i]; n += d.n[i]; }
    return (s / n) * 1095;
  }

  const api = { DEFAULTS, simular, mediaMovil, fundingAnual, fundingReciente };
  root.CarrySim = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);

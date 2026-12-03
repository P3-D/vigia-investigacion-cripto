// Compara el motor JS de tendencia con Python (resultados/tendencia_ref.json). Uso: node web/test_paridad_tendencia.js
const fs = require("fs");
const path = require("path");
const sim = require("./tendencia_sim.js");

const datos = JSON.parse(fs.readFileSync(path.join(__dirname, "tendencia_data.json"), "utf8"));
const ref = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "resultados", "tendencia_ref.json"), "utf8"));

let fallos = 0;
for (const c of ref) {
  const res = sim.ejecutar(datos, c.activo, c.regla, { inicio: c.inicio, retraso: c.retraso, coste: 0.0015 });
  for (const k of ["cagr", "sharpe", "max_dd", "exposicion", "giro_anio"]) {
    const ok = Math.abs(res.m[k] - c[k]) <= 1e-6 * Math.max(1, Math.abs(c[k]));
    if (!ok) fallos++;
    if (!ok || k === "sharpe") console.log(`${ok ? "OK  " : "FALLO"} ${c.activo} ${JSON.stringify(c.regla).padEnd(36)} ${k.padEnd(10)} js=${res.m[k].toFixed(6)} py=${c[k].toFixed(6)}`);
  }
}
const azar = sim.pruebaAzar(sim.ejecutar(datos, "ETHUSDT", { tipo: "conjunto" }, { inicio: "2018-09-01", coste: 0.0015 }), 500, 7);
console.log(`Prueba contra el azar (ETH conjunto, 500 sim): Sharpe ${azar.real.toFixed(2)}, mediana azar ${azar.mediana.toFixed(2)}, p = ${azar.p.toFixed(3)}  (Python: p = 0.022)`);
console.log(fallos ? `\n${fallos} diferencias` : "\nParidad JS/Python correcta");
process.exit(fallos ? 1 : 0);

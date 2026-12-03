// Compara el motor JS con los resultados de Python (resultados/carry_resumen.json).
// Uso: node web/test_paridad.js
const fs = require("fs");
const path = require("path");
const sim = require("./carry_sim.js");

const datos = JSON.parse(fs.readFileSync(path.join(__dirname, "carry_data.json"), "utf8"));
const py = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "resultados", "carry_resumen.json"), "utf8"));

let fallos = 0;
for (const [clave, m] of Object.entries(py)) {
  const [sym, modo] = clave.split(" ");
  const js = sim.simular(datos.simbolos[sym], { modo }).metricas;
  const checks = [
    ["cagr", js.cagr, m.cagr, 1e-4],
    ["max_drawdown", js.max_drawdown, m.max_drawdown, 1e-4],
    ["capital_final", js.capital_final / 1e4, m.capital_final / 1e4, 1e-4],
    ["liquidaciones", js.liquidaciones, m.liquidaciones, 0],
    ["rebalanceos", js.rebalanceos, m.rebalanceos, 0],
    ["entradas", js.entradas, m.entradas, 0],
  ];
  for (const [k, a, b, tol] of checks) {
    const ok = Math.abs(a - b) <= tol;
    if (!ok) fallos++;
    console.log(`${ok ? "OK  " : "FALLO"} ${clave.padEnd(18)} ${k.padEnd(14)} js=${a.toFixed(6)} py=${b.toFixed(6)}`);
  }
}
console.log(fallos ? `\n${fallos} diferencias` : "\nParidad JS/Python correcta");
process.exit(fallos ? 1 : 0);

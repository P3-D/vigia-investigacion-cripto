"""Cartera en papel: cantidades reales de cada moneda, caja en USD que rinde el tipo del Tesoro y comisiones."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class Manga:
    """Parte de la cartera dedicada a un activo."""
    caja: float
    cantidad: float = 0.0

    def valor(self, precio: float) -> float:
        return self.caja + self.cantidad * precio

    def peso(self, precio: float) -> float:
        v = self.valor(precio)
        return self.cantidad * precio / v if v > 0 else 0.0


@dataclass
class Cartera:
    nombre: str
    mangas: dict[str, Manga] = field(default_factory=dict)
    costes: float = 0.0

    @classmethod
    def nueva(cls, nombre: str, capital: float, simbolos: list[str]) -> "Cartera":
        return cls(nombre, {s: Manga(capital / len(simbolos)) for s in simbolos})

    def devengar(self, rf_diario: float) -> None:
        for m in self.mangas.values():
            if m.caja > 0:
                m.caja *= 1 + rf_diario

    def valor(self, precios: dict[str, float]) -> float:
        return sum(m.valor(precios[s]) for s, m in self.mangas.items())

    def rebalancear(self, simbolo: str, peso_obj: float, precio: float, umbral: float, coste: float) -> dict | None:
        """Lleva la manga al peso objetivo si el cambio supera el umbral (o si hay que salir del todo)."""
        m = self.mangas[simbolo]
        w = m.peso(precio)
        salir = peso_obj == 0 and m.cantidad > 0
        if not salir and abs(peso_obj - w) < umbral:
            return None
        valor = m.valor(precio)
        delta = peso_obj * valor - m.cantidad * precio  # USD a comprar (+) o vender (−)
        if delta > 0:
            delta = min(delta, max(0.0, m.caja) / (1 + coste))  # la comisión también sale de la caja
        if abs(delta) < 1e-9:
            return None
        c = abs(delta) * coste
        m.cantidad += delta / precio
        m.caja -= delta + c
        if peso_obj == 0:
            m.cantidad = 0.0
        self.costes += c
        return {"symbol": simbolo, "lado": "compra" if delta > 0 else "venta", "valor_usd": abs(delta),
                "precio": precio, "coste": c, "peso_antes": w, "peso_despues": m.peso(precio)}

    def a_dict(self) -> dict:
        return {"nombre": self.nombre, "costes": self.costes, "mangas": {s: asdict(m) for s, m in self.mangas.items()}}

    @classmethod
    def de_dict(cls, d: dict) -> "Cartera":
        return cls(d["nombre"], {s: Manga(**m) for s, m in d["mangas"].items()}, d.get("costes", 0.0))

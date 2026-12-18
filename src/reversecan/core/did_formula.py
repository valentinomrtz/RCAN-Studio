"""Fórmula de un DID de fabricante (UDS 0x22) a partir de valores que anota el usuario (fase 5).

Versión ligera de DP-Reverser (Yu et al.): allí se leen los valores de la pantalla de la herramienta
de diagnóstico con OCR y se buscan fórmulas por programación genética; aquí el usuario anota unos
pocos valores («la herramienta decía 87 °C») y se prueban las interpretaciones habituales de los
bytes, de la más simple a la más compleja, con un ajuste lineal valor = factor · x + offset:

1. un byte (A, B, …);
2. 16 bits big endian / little endian, sin y con signo (256·A + B, …);
3. 24 y 32 bits big endian / little endian;
4. combinación lineal de todos los bytes (cubre fórmulas como A + B/256 o 2·A − 3·B).

Se elige la más simple cuyo error sea despreciable frente al redondeo de la pantalla.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .meaning import fit_linear

LETTERS = "ABCDEFGHIJKLMNOP"


@dataclass(frozen=True)
class DidFormula:
    expression: str  # p. ej. «256·A + B»
    scale: float
    offset: float
    rms: float
    points: int
    alternatives: int  # otras interpretaciones igual de simples que también encajan
    weights: tuple[float, ...] = ()  # solo para la combinación lineal

    def text(self) -> str:
        expr = self.expression if self.scale == 1 else (
            f"{self.scale:g}·{self.expression}" if len(self.expression) == 1 else f"{self.scale:g}·({self.expression})")
        if self.offset:
            expr += f" {'+' if self.offset > 0 else '−'} {abs(self.offset):g}"
        return f"valor = {expr}"

    @property
    def provisional(self) -> bool:
        """Con 2 puntos cualquier interpretación lineal encaja: hace falta un tercero distinto."""
        return self.points < 3 or self.alternatives > 0

    def apply(self, data: bytes) -> float:
        return self.scale * _evaluate(self, data) + self.offset


def _interpretations(n: int) -> list[tuple[int, str, object]]:
    """(complejidad, expresión, función bytes → número)."""
    out: list[tuple[int, str, object]] = []
    for i in range(n):
        out.append((1, LETTERS[i], lambda d, i=i: d[i]))
    for i in range(n - 1):
        a, b = LETTERS[i], LETTERS[i + 1]
        out.append((2, f"256·{a} + {b}", lambda d, i=i: (d[i] << 8) | d[i + 1]))
        out.append((2, f"256·{b} + {a}", lambda d, i=i: (d[i + 1] << 8) | d[i]))
        out.append((3, f"s16({a}{b})", lambda d, i=i: int.from_bytes(bytes(d[i : i + 2]), "big", signed=True)))
        out.append((3, f"s16({b}{a})", lambda d, i=i: int.from_bytes(bytes(d[i : i + 2]), "little", signed=True)))
    for width in (3, 4):
        for i in range(n - width + 1):
            letters = LETTERS[i : i + width]
            out.append((4, f"u{8 * width}({letters})", lambda d, i=i, w=width: int.from_bytes(bytes(d[i : i + w]), "big")))
            out.append((4, f"u{8 * width}({letters[::-1]})",
                        lambda d, i=i, w=width: int.from_bytes(bytes(d[i : i + w]), "little")))
    return out


def _evaluate(f: DidFormula, data: bytes) -> float:
    if f.weights:
        return float(np.dot(f.weights, list(data[: len(f.weights)])))
    for _, expr, fn in _interpretations(len(data)):
        if expr == f.expression:
            return float(fn(data))
    raise ValueError(f"La fórmula {f.expression} no se puede aplicar a {len(data)} bytes")


def _clean(a: float, b: float) -> tuple[float, float]:
    """Quita el ruido de coma flotante (−40.000000000000014 → −40)."""
    return float(f"{a:.12g}"), float(f"{b:.12g}")


def fit_did(samples: Sequence[tuple[bytes, float]], resolution: float | None = None) -> DidFormula | None:
    """Fórmula más simple que reproduce los valores anotados (``resolution``: redondeo de la pantalla)."""
    samples = [(bytes(d), float(v)) for d, v in samples if d]
    if len(samples) < 2:
        return None
    n = min(len(d) for d, _ in samples)
    data = [d[:n] for d, _ in samples]
    y = np.array([v for _, v in samples])
    if np.ptp(y) == 0:
        return None
    if resolution is None:  # decimales con que se anotaron los valores → redondeo de la pantalla
        decimals = max(len(f"{v:g}".split(".")[1]) if "." in f"{v:g}" else 0 for v in y)
        resolution = 10.0 ** -decimals
    tol = 0.6 * resolution + 1e-9 * float(np.abs(y).max())
    fits: list[tuple[int, float, DidFormula]] = []
    for complexity, expr, fn in _interpretations(n):
        x = np.array([fn(d) for d in data], dtype=float)
        if np.ptp(x) == 0:
            continue
        a, b = _clean(*fit_linear(x, y))
        err = np.abs(y - (a * x + b))
        if err.max() <= tol:
            fits.append((complexity, float(np.sqrt(np.mean(err**2))), DidFormula(expr, a, b, 0.0, len(y), 0)))
    if not fits and len(y) >= n + 2:  # combinación lineal de todos los bytes
        X = np.column_stack([np.array([list(d) for d in data], dtype=float), np.ones(len(y))])
        coef, *_ = np.linalg.lstsq(X, y, rcond=None)
        err = np.abs(y - X @ coef)
        if err.max() <= tol:
            w = tuple(float(c) for c in coef[:-1])
            expr = " + ".join(f"{c:g}·{LETTERS[i]}" for i, c in enumerate(w) if abs(c) > 1e-12) or "0"
            fits.append((5, float(np.sqrt(np.mean(err**2))), DidFormula(expr, 1.0, float(coef[-1]), 0.0, len(y), 0, w)))
    if not fits:
        return None
    fits.sort(key=lambda f: (f[0], f[1]))
    best_c, best_rms, best = fits[0]
    same = sum(1 for c, _, _ in fits[1:] if c == best_c)
    return DidFormula(best.expression, best.scale, best.offset, best_rms, best.points, same, best.weights)


# ----------------------------------------------------------------------------- anotaciones del usuario
class DidNotes:
    """Valores anotados por el usuario para cada DID de cada ECU, y su fórmula. Se guardan en el proyecto."""

    def __init__(self) -> None:
        self.samples: dict[tuple, list[tuple[bytes, float]]] = {}  # (clave de respuesta, did) → [(bytes, valor)]
        self.names: dict[tuple, str] = {}
        self.units: dict[tuple, str] = {}

    def add(self, key, did: int, data: bytes, value: float, name: str = "", unit: str = "") -> DidFormula | None:
        k = (key, did)
        self.samples.setdefault(k, []).append((bytes(data), float(value)))
        if name:
            self.names[k] = name
        if unit:
            self.units[k] = unit
        return self.formula(key, did)

    def formula(self, key, did: int) -> DidFormula | None:
        return fit_did(self.samples.get((key, did), []))

    def label(self, key, did: int) -> str:
        k = (key, did)
        name = self.names.get(k) or f"DID 0x{did:04X}"
        unit = self.units.get(k, "")
        return f"UDS · {name}" + (f" ({unit})" if unit else "")

    def describe(self) -> list[str]:
        from .frame import format_id

        out = []
        for (key, did), samples in sorted(self.samples.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            f = self.formula(key, did)
            head = f"{format_id(*key)} · {self.label(key, did).removeprefix('UDS · ')}: "
            if f is None:
                out.append(head + f"{len(samples)} valor(es) anotados; ninguna fórmula simple encaja todavía")
            else:
                note = " — provisional: anota otro valor distinto" if f.provisional else ""
                out.append(head + f"{f.text()} ({f.points} valores){note}")
        return out

    def clear(self) -> None:
        self.samples.clear()
        self.names.clear()
        self.units.clear()

    def to_json(self) -> list[dict]:
        from .project import key_to_text

        return [{"id": key_to_text(key), "did": did, "name": self.names.get((key, did), ""),
                 "unit": self.units.get((key, did), ""), "samples": [[d.hex(), v] for d, v in samples]}
                for (key, did), samples in self.samples.items()]

    @classmethod
    def from_json(cls, data) -> DidNotes:
        from .project import key_from_text

        notes = cls()
        for item in data or []:
            try:
                key = key_from_text(str(item["id"]))
                did = int(item["did"])
                for hexdata, value in item.get("samples", []):
                    notes.add(key, did, bytes.fromhex(str(hexdata)), float(value))
                notes.names[(key, did)] = str(item.get("name", ""))
                notes.units[(key, did)] = str(item.get("unit", ""))
            except (KeyError, TypeError, ValueError):
                continue  # entrada corrupta: se ignora sin perder el resto
        return notes

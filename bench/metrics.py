"""Métricas del banco, siguiendo CAN-D (Verma et al., IEEE TVT 2021, sec. V).

- **Fronteras** (F1, precisión, cobertura): por cada posición se decide si termina un tramo de señal.
  - ``f+``: se puntúan todas las posiciones que cambian y están cubiertas por la referencia.
  - ``f-``: igual, pero sin los cortes «obvios», los que lindan con un bit constante o con el final
    del payload. Es la medida más exigente y la que se usa para comparar.
- **Señales exactas**: señales de referencia cuyos bits observables (los que cambian alguna vez)
  coinciden exactamente con los de una señal detectada. Los MSB que nunca cambian no son observables
  y no penalizan, como en LibreCAN.
- **Error de señal**: error absoluto medio normalizado entre la señal de referencia y la detectada
  que contiene su LSB, tras el mejor ajuste lineal (escala y offset se resuelven en la fase 3).
  0 = la señal detectada sirve como medida; 1 = no se parece.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .truth import MessageTruth, SignalLayout, boundary_positions, constant_positions, decode


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: Counts) -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0


@dataclass
class MessageScore:
    f_plus: Counts = field(default_factory=Counts)
    f_minus: Counts = field(default_factory=Counts)
    signals_total: int = 0  # señales de referencia observables
    signals_exact: int = 0
    errors: list[float] = field(default_factory=list)


def _labels(layouts: list[SignalLayout], width: int) -> np.ndarray:
    lab = np.zeros(width, dtype=bool)
    for lay in layouts:
        for p in boundary_positions(lay):
            if 0 <= p < width:
                lab[p] = True
    return lab


def _signal_error(bits: np.ndarray, truth: SignalLayout, pred: SignalLayout | None) -> float:
    gt = decode(bits, truth).astype(float)
    span = gt.max() - gt.min()
    if span == 0:
        return 0.0
    if pred is None:
        return 1.0
    x = decode(bits, pred).astype(float)
    if x.max() == x.min():
        return 1.0
    a, b = np.polyfit(x, gt, 1)
    return float(min(1.0, np.mean(np.abs(gt - (a * x + b))) / span))


def _same_values(bits: np.ndarray, truth: SignalLayout, pred: SignalLayout) -> bool:
    """El signo solo cuenta si cambia los valores: un MSB que nunca vale 1 se lee igual con o sin él."""
    if pred.signed == truth.signed or truth.length < 2:
        return True
    flipped = SignalLayout(truth.name, truth.positions, truth.little_endian, pred.signed)
    return bool(np.array_equal(decode(bits, truth), decode(bits, flipped)))


def score_message(bits: np.ndarray, truth: MessageTruth, predicted: list[SignalLayout]) -> MessageScore:
    width = bits.shape[1]
    const = constant_positions(bits)
    covered = np.zeros(width, dtype=bool)
    for lay in truth.signals:
        covered[list(lay.positions)] = True
    scored = covered & ~const

    gt = _labels(truth.signals, width)
    pr = _labels(predicted, width)
    # Un corte es «obvio» si el bit siguiente (en orden MSB-first) es constante o es el final del payload.
    nxt_const = np.append(const[1:], True)
    obvious = gt & nxt_const

    s = MessageScore()
    for counts, mask in ((s.f_plus, scored), (s.f_minus, scored & ~obvious)):
        counts.tp = int(np.sum(gt & pr & mask))
        counts.fp = int(np.sum(~gt & pr & mask))
        counts.fn = int(np.sum(gt & ~pr & mask))

    owner = {p: lay for lay in predicted for p in lay.positions}
    for lay in truth.signals:
        observable = [p for p in lay.positions if not const[p]]
        if not observable:
            continue
        s.signals_total += 1
        pred = owner.get(lay.lsb) or owner.get(observable[-1])
        if pred is not None:
            pred_obs = {p for p in pred.positions if not const[p]}
            if pred_obs == set(observable) and _same_values(bits, lay, pred):
                s.signals_exact += 1
        s.errors.append(_signal_error(bits, lay, pred))
    return s


@dataclass
class Summary:
    f_plus: Counts = field(default_factory=Counts)
    f_minus: Counts = field(default_factory=Counts)
    signals_total: int = 0
    signals_exact: int = 0
    errors: list[float] = field(default_factory=list)
    messages: int = 0

    def add(self, s: MessageScore) -> None:
        self.f_plus.add(s.f_plus)
        self.f_minus.add(s.f_minus)
        self.signals_total += s.signals_total
        self.signals_exact += s.signals_exact
        self.errors.extend(s.errors)
        self.messages += 1

    def as_dict(self) -> dict:
        return {
            "messages": self.messages,
            "f1_plus": round(self.f_plus.f1, 4),
            "f1_minus": round(self.f_minus.f1, 4),
            "precision_minus": round(self.f_minus.precision, 4),
            "recall_minus": round(self.f_minus.recall, 4),
            "cuts_minus": self.f_minus.tp + self.f_minus.fn,  # cortes no obvios en la referencia
            "signals": self.signals_total,
            "exact": self.signals_exact,
            "exact_rate": round(self.signals_exact / self.signals_total, 4) if self.signals_total else 0.0,
            "signal_error": round(float(np.mean(self.errors)), 4) if self.errors else 0.0,
        }

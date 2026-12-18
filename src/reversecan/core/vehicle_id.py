"""Reconocer el vehículo: qué DBC del catálogo opendbc encaja con la captura (fase 4).

El catálogo (``reversecan/data/opendbc.zip``, generado por ``scripts/build_opendbc_catalog.py``) trae
los DBC de opendbc (MIT) y, para cada uno, sus mensajes (ID, longitud y, si lo tiene, el contador).

Puntuación de cada DBC frente a la captura:

- **Cobertura:** fracción de los IDs capturados que el DBC define con la misma longitud. Es lo que
  hace openpilot con sus *fingerprints* (ID → DLC), pero tolerante: un DBC rara vez define todos los
  IDs de un bus.
- **Contadores:** en los mensajes coincidentes que el DBC dice que llevan contador, se comprueba que
  ese campo avance de verdad +1 en el tráfico. Distingue DBC que comparten IDs (marcas distintas que
  usan 0x1A0, por ejemplo).
- **Bits explicados:** en los mensajes coincidentes, fracción de los bits que cambian en la captura que
  caen dentro de alguna señal del DBC. Un DBC ajeno que solo comparte el número de ID deja muchos
  bits sin explicar.
- **Desempate:** Jaccard entre los IDs capturados y los del DBC (prefiere el DBC más ajustado).

Sin dependencias de Qt.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import numpy as np

from .frame import MessageKey

MIN_FRAMES = 5  # IDs con menos tramas no cuentan (ruido, tramas sueltas)
COUNTER_STEP_OK = 0.9
MIN_COVERAGE = 0.3  # por debajo, «ningún DBC encaja»
MIN_MATCHED = 5  # IDs coincidentes mínimos para dar un veredicto


@dataclass(frozen=True)
class CatalogMessage:
    name: str
    length: int
    counter: tuple[int, int, bool] | None  # (start DBC, longitud, little endian)
    bits: int = 0  # máscara de bits cubiertos por señales: bit (8·byte + bit) con bit 0 = LSB


@dataclass
class VehicleMatch:
    dbc: str
    brand: str
    matched: int  # IDs capturados definidos con la misma longitud
    seen: int  # IDs capturados que cuentan
    defined: int  # mensajes del DBC
    dlc_mismatch: int
    counters_checked: int
    counters_ok: int
    bits_changing: int = 0  # bits que cambian en los mensajes coincidentes
    bits_explained: int = 0  # … de ellos, dentro de alguna señal del DBC

    @property
    def coverage(self) -> float:
        return self.matched / self.seen if self.seen else 0.0

    @property
    def jaccard(self) -> float:
        union = self.seen + self.defined - self.matched
        return self.matched / union if union else 0.0

    @property
    def counter_factor(self) -> float:
        return (1 + self.counters_ok) / (1 + self.counters_checked)

    @property
    def explained(self) -> float:
        return self.bits_explained / self.bits_changing if self.bits_changing else 1.0

    @property
    def score(self) -> float:
        return self.coverage * self.explained * self.counter_factor


# ----------------------------------------------------------------------------- catálogo
def _catalog_path():
    return resources.files("reversecan.data").joinpath("opendbc.zip")


@lru_cache(maxsize=1)
def load_catalog() -> tuple[str, dict[str, tuple[str, dict[MessageKey, CatalogMessage]]]]:
    """(origen, {fichero: (marca, {clave: mensaje})})."""
    with _catalog_path().open("rb") as f, zipfile.ZipFile(f) as zf:
        raw = json.loads(zf.read("catalog.json"))
    out = {}
    for name, entry in raw["dbc"].items():
        msgs = {}
        for k, m in entry["messages"].items():
            v = int(k)
            key = (v & 0x1FFFFFFF, bool(v & 0x80000000))
            msgs[key] = CatalogMessage(m["n"], m["l"], tuple(m["c"]) if "c" in m else None, int(m.get("b", "0"), 16))
        out[name] = (entry["brand"], msgs)
    return raw["source"], out


def dbc_text(name: str) -> str:
    with _catalog_path().open("rb") as f, zipfile.ZipFile(f) as zf:
        return zf.read(f"dbc/{name}").decode("utf-8")


def catalog_license() -> str:
    with _catalog_path().open("rb") as f, zipfile.ZipFile(f) as zf:
        return zf.read("LICENSE-opendbc").decode("utf-8", errors="replace")


# ----------------------------------------------------------------------------- contadores
def _counter_bits(start: int, length: int, little_endian: bool) -> list[int]:
    """Posiciones MSB-first (8·byte + 7 − bit) del contador, de MSB a LSB."""
    from .dbc import signal_bit_positions

    pos = signal_bit_positions(start, length, "little_endian" if little_endian else "big_endian")
    msb_first = [8 * b + (7 - bit) for b, bit in pos]
    # Intel: signal_bit_positions va de LSB a MSB; Motorola: de MSB a LSB.
    return msb_first[::-1] if little_endian else msb_first


def counter_advances(payloads: np.ndarray, spec: tuple[int, int, bool]) -> bool:
    """¿El campo avanza +1 (mod 2ⁿ) en casi todas las tramas en que cambia, y cambia a menudo?"""
    start, length, le = spec
    if payloads.shape[0] < 16:
        return False
    bits = np.unpackbits(np.ascontiguousarray(payloads, dtype=np.uint8), axis=1)
    pos = _counter_bits(start, length, le)
    if max(pos) >= bits.shape[1]:
        return False
    v = bits[:, pos].astype(np.int64) @ (1 << np.arange(length - 1, -1, -1, dtype=np.int64))
    steps = (v[1:] - v[:-1]) % (1 << length)
    moving = steps != 0
    if moving.mean() < 0.5:
        return False
    return bool(np.mean(steps[moving] == 1) >= COUNTER_STEP_OK)


# ----------------------------------------------------------------------------- puntuación
@dataclass(frozen=True)
class Observed:
    dlc: int | None  # None = desconocido (p. ej. logs que no lo guardan): no se compara
    count: int
    payloads: np.ndarray | None  # tramas recientes (n, dlc) para contadores y bits que cambian
    changing: int = -1  # máscara de bits que cambian en toda la captura (8·byte + bit); -1 = usar payloads


def observations_from_store(store, recent: int = 200) -> dict[MessageKey, Observed]:
    out = {}
    for key, stats in store.messages.items():
        hist = [d for _, d in list(stats.history)[-recent:] if len(d) == stats.dlc]
        pl = np.frombuffer(b"".join(hist), dtype=np.uint8).reshape(len(hist), -1) if hist and stats.dlc else None
        changing = 0
        for byte in range(stats.dlc):
            for bit in range(8):
                if stats.bit_flips[8 * byte + bit]:
                    changing |= 1 << (8 * byte + bit)
        out[key] = Observed(stats.dlc, stats.count, pl, changing)
    return out


def _changing_mask(o: Observed) -> int:
    if o.changing >= 0:
        return o.changing
    if o.payloads is None or len(o.payloads) < 2:
        return 0
    flips = np.any(o.payloads[1:] != o.payloads[:-1], axis=0)
    diff = np.bitwise_or.reduce(o.payloads[1:] ^ o.payloads[:-1], axis=0) if flips.any() else np.zeros(1, np.uint8)
    mask = 0
    for byte, v in enumerate(diff.tolist()):
        mask |= int(v) << (8 * byte)
    return mask


def identify(observed: dict[MessageKey, Observed], limit: int = 10) -> list[VehicleMatch]:
    """DBC del catálogo ordenados por lo bien que explican la captura."""
    _, catalog = load_catalog()
    seen = {k: o for k, o in observed.items() if o.count >= MIN_FRAMES}
    if not seen:
        return []
    counter_cache: dict[tuple, bool] = {}
    mask_cache: dict[MessageKey, int] = {}
    out = []
    for name, (brand, msgs) in catalog.items():
        common = seen.keys() & msgs.keys()
        if not common:
            continue
        matched = mismatch = checked = ok = changing = explained = 0
        for k in common:
            o, m = seen[k], msgs[k]
            if o.dlc is not None and o.dlc != m.length:
                mismatch += 1
                continue
            matched += 1
            if k not in mask_cache:
                mask_cache[k] = _changing_mask(o)
            ch = mask_cache[k]
            changing += ch.bit_count()
            explained += (ch & m.bits).bit_count()
            if m.counter is not None and o.payloads is not None:
                ck = (k, m.counter)
                if ck not in counter_cache:
                    counter_cache[ck] = counter_advances(o.payloads, m.counter)
                checked += 1
                ok += counter_cache[ck]
        out.append(VehicleMatch(name, brand, matched, len(seen), len(msgs), mismatch, checked, ok, changing, explained))
    out.sort(key=lambda m: (m.score, m.jaccard), reverse=True)
    return out[:limit] if limit else out


def is_match(matches: list[VehicleMatch]) -> bool:
    """¿Hay un DBC que encaje lo bastante como para proponerlo?"""
    if not matches:
        return False
    best = matches[0]
    return best.matched >= MIN_MATCHED and best.coverage >= MIN_COVERAGE and best.explained >= 0.6


# Marcas del mismo grupo/plataforma en opendbc (el nombre del fichero lleva la marca comercial).
FAMILY = {"acura": "honda", "lexus": "toyota", "cadillac": "gm", "chevrolet": "gm", "buick": "gm",
          "kia": "hyundai", "genesis": "hyundai", "audi": "vw", "skoda": "vw", "seat": "vw"}
NEAR = 0.9  # DBC con ≥ 90 % de la mejor puntuación: «casi igual de probables»


def family(brand: str) -> str:
    return FAMILY.get(brand, brand)


def brand_margin(matches: list[VehicleMatch]) -> float:
    """Puntuación de la mejor marca / la de la mejor de otra marca (∞ si no hay otra)."""
    if not matches:
        return 0.0
    fam = family(matches[0].brand)
    other = max((m.score for m in matches if family(m.brand) != fam), default=0.0)
    return matches[0].score / other if other > 0 else float("inf")


def near_matches(matches: list[VehicleMatch]) -> list[VehicleMatch]:
    """La mejor y las de su misma marca que quedan casi igual (≥ ``NEAR`` × su puntuación)."""
    if not matches:
        return []
    best = matches[0]
    return [m for m in matches if family(m.brand) == family(best.brand) and m.score >= NEAR * best.score]


def verdict(matches: list[VehicleMatch]) -> str:
    """Frase para el usuario: marca, DBC más probable y alternativas cercanas."""
    if not is_match(matches):
        return "Ningún DBC del catálogo encaja con esta captura."
    best = matches[0]
    margin = brand_margin(matches)
    brand = family(best.brand).upper() if len(family(best.brand)) <= 3 else family(best.brand).capitalize()
    sure = "clara" if margin >= 1.5 else "probable"
    text = (f"Marca {sure}: {brand}. DBC más probable: {best.dbc}, que define {best.matched} de los {best.seen} IDs "
            f"de la captura y explica el {best.explained:.0%} de sus bits que cambian")
    if best.counters_checked:
        text += f" ({best.counters_ok} de {best.counters_checked} contadores correctos)"
    text += "."
    near = near_matches(matches)[1:]
    if near:
        text += (" Otros DBC de la misma marca encajan casi igual: " + ", ".join(m.dbc for m in near[:4])
                 + ". Si alguna señal no cuadra, prueba el siguiente.")
    return text

"""Banco de la fase 4: ¿reconoce la app el coche de cada captura? (``python -m bench.vehicle``)."""

from __future__ import annotations

import sys
import time

import numpy as np

from bench.sources import DATASETS, comma2k19_trace, simulator_trace
from reversecan.core.vehicle_id import Observed, brand_margin, identify, is_match, verdict

EXPECTED = {"rav4": "toyota_nodsu_pt.dbc", "civic": "honda_civic_touring_2016_can.dbc", "sim": None}


def observations(trace, seconds: float | None = None) -> dict:
    t, a, d = trace.t, trace.address, trace.data
    if seconds is not None:
        keep = t <= t[0] + seconds
        t, a, d = t[keep], a[keep], d[keep]
    out = {}
    for arb in np.unique(a):
        m = a == arb
        # comma2k19 no guarda el DLC (los bytes finales a cero se pierden): DLC desconocido.
        pl = d[m]
        changing = 0
        diff = np.bitwise_or.reduce(pl[1:] ^ pl[:-1], axis=0) if len(pl) > 1 else np.zeros(8, np.uint8)
        for byte, v in enumerate(diff.tolist()):
            changing |= int(v) << (8 * byte)
        out[(int(arb), arb > 0x7FF)] = Observed(None, int(m.sum()), pl[-200:], changing)
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("| Captura | Duración | Esperado | 1.º | Puntuación | Posición del esperado | Margen de marca | Veredicto |")
    print("|---|---:|---|---|---:|---:|---:|---|")
    for name in ("rav4", "civic", "sim"):
        trace = simulator_trace(120)[0] if name == "sim" else comma2k19_trace(DATASETS[name], 20, log=lambda *a: None)
        for secs in (10, 60, None):
            t0 = time.perf_counter()
            ms = identify(observations(trace, secs), limit=0)
            names = [m.dbc for m in ms]
            exp = EXPECTED[name]
            pos = names.index(exp) + 1 if exp in names else "—"
            top = ms[0] if ms and is_match(ms) else None
            print(f"| {name} | {'todo' if secs is None else f'{secs} s'} | {exp or 'ninguno'} | "
                  f"{top.dbc if top else '—'} | {top.score if top else 0:.2f} | {pos} | "
                  f"{brand_margin(ms) if top else 0:.1f}× | {verdict(ms)} "
                  f"({time.perf_counter() - t0:.2f} s) |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

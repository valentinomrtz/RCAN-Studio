"""Banco de la fase 6: ¿agrupa la app los IDs por ECU? (``python -m bench.ecu_map``).

Referencia: el emisor de cada mensaje en el DBC de opendbc (se ignoran «XXX» y los IDs sin DBC). Es
una referencia imperfecta: opendbc a veces agrupa varias unidades bajo un nombre (p. ej. «PCM») y
los gateways (CGW en Toyota) reenvían mensajes de otras ECUs. Se mide por parejas de IDs con emisor
conocido: precisión = parejas agrupadas que comparten emisor; cobertura = parejas con el mismo
emisor que acaban juntas.
"""

from __future__ import annotations

import sys
import time
from itertools import combinations

import numpy as np

from bench.sources import DATASETS, comma2k19_trace, load_dbc
from reversecan.core.ecu_map import estimate_from_timestamps, group, is_periodic


def longest_span(trace):
    gaps = np.nonzero(np.diff(trace.t) > 1.0)[0]
    bounds = np.concatenate([[0], gaps + 1, [trace.t.size]])
    j = int(np.argmax(np.diff(bounds)))
    return trace.t[bounds[j] : bounds[j + 1]], trace.address[bounds[j] : bounds[j + 1]]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    for name in ("civic", "rav4"):
        ds = DATASETS[name]
        trace, db = comma2k19_trace(ds, 20, log=lambda *a: None), load_dbc(ds)
        t, a = longest_span(trace)
        t0 = time.perf_counter()
        est = []
        for arb in np.unique(a):
            ts = t[a == arb]
            if is_periodic(ts):
                e = estimate_from_timestamps(int(arb), ts)
                if e is not None:
                    est.append(e)
        groups = group(est)
        dt = time.perf_counter() - t0
        sender = {}
        for e in est:
            try:
                s = db.get_message_by_frame_id(e.key).senders[0]
            except KeyError:
                continue
            if s != "XXX":
                sender[e.key] = s
        gid = {k: i for i, g in enumerate(groups) for k in g.keys}
        pairs = list(combinations(sorted(sender), 2))
        same_s = [p for p in pairs if sender[p[0]] == sender[p[1]]]
        same_g = [p for p in pairs if gid[p[0]] == gid[p[1]]]
        tp = sum(1 for p in same_g if sender[p[0]] == sender[p[1]])
        print(f"\n### {ds.description} — {(t[-1] - t[0]) / 60:.0f} min, {len(est)} IDs periódicos, "
              f"{len(groups)} grupos ({dt:.1f} s)")
        print(f"Parejas con emisor conocido: {len(pairs)}. Precisión {tp}/{len(same_g)}, cobertura {tp}/{len(same_s)}.\n")
        print("| Grupo | Deriva (ppm) | IDs (emisor según el DBC) |")
        print("|---:|---:|---|")
        for i, g in enumerate(groups):
            ids = ", ".join(f"{k:03X}" + (f" {sender[k]}" if k in sender else "") for k in g.keys)
            print(f"| {i + 1} | {g.skew_ppm:+.1f} | {ids} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

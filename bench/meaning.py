"""Banco de la fase 3a: ¿encuentra la app qué señal es la velocidad, la guiñada…, dada una referencia?

```powershell
python -m bench.meaning --dataset rav4 --segments 20
```

Para cada referencia independiente del CAN (velocidad GPS, giróscopo, acelerómetro):
1. Se buscan las señales del DBC real que mejor la representan («aceptables»: |r| ≥ 0,9 × la mejor, y
   la mejor ≥ 0,5; si ninguna llega, la magnitud no está en el bus y no se puntúa).
2. Se ordenan las candidatas de cada método y se mira si la 1.ª (o alguna de las 3 primeras) coincide
   con una aceptable (mismo ID y ≥ 50 % de bits observables en común).
3. Se repite con el reloj de la referencia desplazado ``--shift`` s para medir la estimación del desfase.
"""

from __future__ import annotations

import argparse
import sys
import time

import numpy as np

from bench.sources import DATASETS, comma2k19_references, comma2k19_trace, load_dbc
from bench.truth import bits_of, constant_positions, truth_from_dbc
from reversecan.core.autodbc import BitStatistics, ProposedSignal, propose
from reversecan.core.meaning import Candidate, candidates_from_payloads, decode_raw, estimate_offset, rank

FINE = 1.0


def truth_candidates(trace, truth) -> list[Candidate]:
    out = []
    for arb, mt in truth.items():
        m = trace.address == arb
        if not m.any():
            continue
        pl, t = trace.data[m][:, : mt.dlc], trace.t[m]
        for lay in mt.signals:
            s = ProposedSignal(lay.positions, lay.little_endian, lay.signed)
            x = decode_raw(pl, s)
            if lay.length >= 2 and np.ptp(x) > 0:
                out.append(Candidate(f"{mt.name}.{lay.name}", arb, t, x, signal=s, name=lay.name))
    return out


def proposed_candidates(trace) -> list[Candidate]:
    out = []
    for arb in trace.ids():
        m = trace.address == arb
        pl, t = trace.data[m], trace.t[m]
        st = BitStatistics(64)
        st.update(pl)
        if st.constant.all():
            continue
        out += candidates_from_payloads(arb, t, pl, propose(st, pl[-4000:]), f"{arb:03X}")
    return out


def byte_candidates(trace) -> list[Candidate]:
    """Lo que ya hace el buscador por correlación: byte, u16 Intel y u16 Motorola en cada posición."""
    out = []
    for arb in trace.ids():
        m = trace.address == arb
        d, t = trace.data[m].astype(np.int64), trace.t[m]
        for i in range(8):
            fields = [("byte", d[:, i], tuple(range(8 * i, 8 * i + 8)))]
            if i < 7:
                fields.append(("u16le", d[:, i] | (d[:, i + 1] << 8), tuple(range(8 * i, 8 * i + 16))))
                fields.append(("u16be", (d[:, i] << 8) | d[:, i + 1], tuple(range(8 * i, 8 * i + 16))))
            for name, x, pos in fields:
                if np.ptp(x) > 0:
                    out.append(Candidate(f"{arb:03X} {name}[{i}]", arb, t, x.astype(float),
                                         signal=ProposedSignal(pos, name == "u16le")))
    return out


def _hit(c: Candidate, accept: list[Candidate], const_by_id: dict) -> bool:
    const = const_by_id[c.key]
    obs = {p for p in c.signal.positions if not const[p]}
    for a in accept:
        if a.key != c.key:
            continue
        aobs = {p for p in a.signal.positions if not const[p]}
        if aobs and len(obs & aobs) >= 0.5 * max(len(obs), len(aobs)):
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dataset", default="rav4", choices=[k for k in DATASETS if k != "sim"])
    ap.add_argument("--segments", type=int, default=20)
    ap.add_argument("--shift", type=float, default=42.3, help="desfase artificial del reloj de la referencia (s)")
    args = ap.parse_args(argv)
    ds = DATASETS[args.dataset]
    trace = comma2k19_trace(ds, args.segments, log=print)
    refs = comma2k19_references(ds, args.segments, log=print)
    truth = truth_from_dbc(load_dbc(ds))
    const_by_id = {arb: constant_positions(bits_of(trace.data[trace.address == arb])) for arb in trace.ids()}
    t0 = time.perf_counter()
    methods = {"bytes": byte_candidates(trace), "propuesta": proposed_candidates(trace)}
    tc = truth_candidates(trace, truth)
    print(f"{ds.description}: {len(tc)} señales del DBC, "
          + ", ".join(f"{k} {len(v)}" for k, v in methods.items()) + f" candidatas ({time.perf_counter() - t0:.1f} s)\n")
    print("| Referencia | Mejor señal del DBC | r | Método | 1.ª candidata | r | R² | Acierto 1.ª / top-3 | Desfase estimado |")
    print("|---|---|---:|---|---|---:|---:|---|---:|")
    totals = {k: [0, 0, 0, 0] for k in methods}
    for ref, (rt, ry) in refs.items():
        tm = rank(tc, rt, ry, 0.0, FINE, min_r=0.0, limit=0)
        if not tm or abs(tm[0].r) < 0.5:
            print(f"| {ref} | (no está en el bus: {tm[0].candidate.label if tm else '—'} r={tm[0].r if tm else 0:+.2f}) | | | | | | | |")
            continue
        accept = [m.candidate for m in tm if abs(m.r) >= 0.9 * abs(tm[0].r)]
        for name, cands in methods.items():
            t1 = time.perf_counter()
            off, _ = estimate_offset(cands, rt + args.shift, ry, max_offset=120.0)
            ms = rank(cands, rt + args.shift, ry, off, FINE, limit=3)
            dt = time.perf_counter() - t1
            h1 = bool(ms) and _hit(ms[0].candidate, accept, const_by_id)
            h3 = any(_hit(m.candidate, accept, const_by_id) for m in ms)
            # La 1.ª representa la referencia mejor que cualquier señal del DBC: campo que falta en el DBC.
            beyond = bool(ms) and not h1 and abs(ms[0].r) > abs(tm[0].r) + 0.05
            tot = totals[name]
            tot[0] += 1
            tot[1] += h1
            tot[2] += h3
            tot[3] += beyond
            top = ms[0] if ms else None
            print(f"| {ref} | {tm[0].candidate.label} | {tm[0].r:+.2f} | {name} | "
                  f"{top.candidate.label if top else '—'} | {top.r if top else 0:+.2f} | {top.r2 if top else 0:.2f} | "
                  f"{'✓' if h1 else ('fuera del DBC' if beyond else '✗')} / {'✓' if h3 else '✗'} | {off - args.shift:+.1f} s ({dt:.1f} s) |")
    print()
    for name, (n, h1, h3, beyond) in totals.items():
        print(f"{name}: acierto 1.ª {h1}/{n}, top-3 {h3}/{n}, mejor que el DBC {beyond}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

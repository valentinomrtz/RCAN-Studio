"""Ejecuta el banco y muestra una tabla de resultados.

Ejemplos::

    python -m bench.run --dataset sim
    python -m bench.run --dataset rav4 --segments 20
    python -m bench.run --dataset rav4 --segments 20 --convergence

Los resultados se guardan también en JSON en la caché (``bench/sources.cache_dir()/results``).
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from .detectors import DETECTORS
from .metrics import Summary, score_message
from .sources import DATASETS, cache_dir, comma2k19_trace, load_dbc, simulator_trace
from .truth import bits_of, constant_positions, truth_from_dbc

CONVERGENCE_STEPS = (100, 300, 1_000, 3_000, 10_000, 30_000, 100_000)


def evaluate(trace, truth, detectors: list[str], limit: int | None = None) -> dict[str, dict]:
    summaries = {name: Summary() for name in detectors}
    present = set(trace.ids())
    for arb_id, mt in sorted(truth.items()):
        if arb_id not in present:
            continue
        payload = trace.payloads(arb_id, mt.dlc, limit)
        if payload.shape[0] < 2:
            continue
        bits = bits_of(payload)
        if constant_positions(bits).all():
            continue  # ID que no cambia nunca: no hay nada que detectar
        for name in detectors:
            summaries[name].add(score_message(bits, mt, DETECTORS[name](bits)))
    return {name: s.as_dict() for name, s in summaries.items()}


def _table(results: dict[str, dict]) -> str:
    head = "| Detector | IDs | F1 f+ | F1 f− | Prec. f− | Cob. f− | Cortes f− | Señales exactas | Error de señal |"
    rows = [head, "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, r in results.items():
        rows.append(
            f"| {name} | {r['messages']} | {r['f1_plus']:.3f} | {r['f1_minus']:.3f} | {r['precision_minus']:.3f} | "
            f"{r['recall_minus']:.3f} | {r['cuts_minus']} | {r['exact']}/{r['signals']} ({r['exact_rate']:.1%}) | {r['signal_error']:.3f} |"
        )
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Banco de pruebas de detección automática de señales CAN")
    ap.add_argument("--dataset", choices=["sim", *DATASETS], default="sim")
    ap.add_argument("--segments", type=int, default=20, help="minutos de comma2k19 (1 segmento = 1 min)")
    ap.add_argument("--seconds", type=float, default=300, help="duración del tráfico simulado")
    ap.add_argument("--detectors", default=",".join(DETECTORS), help="lista separada por comas")
    ap.add_argument("--convergence", action="store_true", help="repite con las primeras N tramas por ID")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    detectors = [d.strip() for d in args.detectors.split(",") if d.strip()]

    t0 = time.perf_counter()
    if args.dataset == "sim":
        trace, db = simulator_trace(args.seconds)
    else:
        ds = DATASETS[args.dataset]
        db = load_dbc(ds)
        trace = comma2k19_trace(ds, args.segments)
    truth = truth_from_dbc(db)
    shared = len(set(trace.ids()) & set(truth))
    print(f"\n{trace.source}: {len(trace.t):,} tramas, {len(trace.ids())} IDs, {shared} con referencia en el DBC "
          f"({time.perf_counter() - t0:.1f} s de carga)\n")

    report: dict = {"dataset": args.dataset, "source": trace.source, "frames": len(trace.t), "full": {}}
    report["full"] = evaluate(trace, truth, detectors)
    print(_table(report["full"]))

    if args.convergence:
        report["convergence"] = {}
        print("\nConvergencia (F1 f− · señales exactas) según las primeras N tramas de cada ID:\n")
        print("| N | " + " | ".join(detectors) + " |")
        print("|---:|" + "---:|" * len(detectors))
        for n in CONVERGENCE_STEPS:
            res = evaluate(trace, truth, detectors, limit=n)
            report["convergence"][n] = res
            cells = [f"{res[d]['f1_minus']:.3f} · {res[d]['exact_rate']:.0%}" for d in detectors]
            print(f"| {n:,} | " + " | ".join(cells) + " |")

    out = cache_dir() / "results" / f"{args.dataset}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nResultados: {out}  ({time.perf_counter() - t0:.1f} s en total)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

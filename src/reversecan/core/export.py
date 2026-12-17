"""Exportación de señales decodificadas con el DBC a CSV (para Excel, pandas, MATLAB…)."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

from .dbc import SignalDatabase
from .frame import CanFrame, format_id


def export_signals_csv(
    frames: Iterable[CanFrame],
    db: SignalDatabase,
    path: str | Path,
    wide: bool = False,
    t0: float | None = None,
) -> int:
    """Escribe las señales decodificadas. Devuelve el nº de filas de datos.

    - Formato largo (por defecto): ``tiempo_s, id, mensaje, señal, valor, unidad, texto`` — una fila por
      señal y trama; robusto con muchas señales a distinto ritmo.
    - Formato ancho (``wide=True``): una columna por señal (``MENSAJE.Señal [unidad]``) y una fila por
      trama; cada fila repite el último valor conocido de las demás señales (retención de orden cero).
    """
    frames = list(frames)
    if t0 is None:
        t0 = frames[0].timestamp if frames else 0.0
    path = Path(path)
    rows = 0
    with path.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel detecta UTF-8
        writer = csv.writer(fh)
        if not wide:
            writer.writerow(["tiempo_s", "id", "mensaje", "senal", "valor", "unidad", "texto"])
            for f in frames:
                decoded = db.decode(f.key, f.data)
                if not decoded:
                    continue
                name = db.message_name(f.key)
                for sig in decoded:
                    text = sig.value if isinstance(sig.value, str) else ""
                    value = "" if sig.raw_numeric is None else f"{sig.raw_numeric:.10g}"
                    writer.writerow([f"{f.timestamp - t0:.6f}", format_id(*f.key), name, sig.name, value, sig.unit, text])
                    rows += 1
            return rows
        columns: dict[str, int] = {}
        last: list[str] = []
        pending: list[tuple[float, list[str]]] = []
        for f in frames:
            decoded = db.decode(f.key, f.data)
            if not decoded:
                continue
            name = db.message_name(f.key)
            for sig in decoded:
                col = f"{name}.{sig.name}" + (f" [{sig.unit}]" if sig.unit else "")
                if col not in columns:
                    columns[col] = len(columns)
                    last.append("")
                last[columns[col]] = "" if sig.raw_numeric is None else f"{sig.raw_numeric:.10g}"
            pending.append((f.timestamp - t0, list(last)))
        writer.writerow(["tiempo_s", *columns])
        for ts, values in pending:
            writer.writerow([f"{ts:.6f}", *values, *[""] * (len(columns) - len(values))])
            rows += 1
    return rows

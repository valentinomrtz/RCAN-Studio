"""Comprueba en el coche si un ELM327 sirve para leer el CAN y guarda la captura y un informe.

    python scripts/elm327_check.py                 lista los puertos
    python scripts/elm327_check.py COM9            escucha pasiva (no transmite)
    python scripts/elm327_check.py COM9 --obd      además, lecturas OBD-II normales (sí transmite)

El informe (.txt) y la captura (.asc) se abren después con RCAN Studio (Ctrl+O).
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from reversecan.core.diag import OBD_PIDS
from reversecan.core.elm327 import Elm327Bus, list_serial_ports
from reversecan.core.frame import CanFrame, format_id
from reversecan.core.sources import Recorder, SessionMetadata

OBD_READ_PIDS = (0x0C, 0x0D, 0x05, 0x11)  # rpm, velocidad, refrigerante, acelerador


def to_frame(msg) -> CanFrame:
    return CanFrame(msg.timestamp, msg.arbitration_id, bytes(msg.data), msg.is_extended_id, is_rx=msg.is_rx)


def listen(bus: Elm327Bus, seconds: float) -> tuple[list[CanFrame], int]:
    frames, errors = [], 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        msg = bus.recv(timeout=0.2)
        if msg is None or msg.is_remote_frame:
            continue
        if msg.is_error_frame:
            errors += 1
        else:
            frames.append(to_frame(msg))
    return frames, errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("puerto", nargs="?")
    ap.add_argument("--segundos", type=float, default=15)
    ap.add_argument("--velocidad", type=int, default=500, choices=(125, 250, 500), help="kbit/s")
    ap.add_argument("--obd", action="store_true", help="envía lecturas OBD-II de rpm, velocidad, etc.")
    ap.add_argument("--salida", type=Path, default=Path.home() / "Desktop" / "RCAN-pruebas-ELM327")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if not args.puerto:
        for p in list_serial_ports():
            print(f"{p.device:6} {p.description}")
        return 0

    report: list[str] = []

    def say(text: str = "") -> None:
        print(text, flush=True)
        report.append(text)

    args.salida.mkdir(parents=True, exist_ok=True)
    base = args.salida / f"elm327_{datetime.now():%Y-%m-%d_%H-%M-%S}"
    captured: list[CanFrame] = []
    code = 1
    try:
        code = run(args, say, captured)
    except KeyboardInterrupt:
        say("Interrumpido.")
    except (OSError, ValueError) as exc:  # SerialException y Elm327Error son OSError
        say(f"ERROR: {exc}")
        say("Comprueba: contacto puesto, adaptador emparejado, puerto saliente y ninguna otra app usándolo.")
    if captured:
        rec = Recorder(f"{base}.asc", SessionMetadata(interface="elm327", channel=args.puerto,
                                                      bitrate=args.velocidad * 1000, comment="elm327_check"))
        rec.write(captured)
        rec.close()
        say(f"Captura: {base}.asc ({len(captured)} tramas)")
    print(f"Informe: {base}.txt")
    Path(f"{base}.txt").write_text("\n".join(report), encoding="utf-8")
    return code


def run(args, say, captured: list[CanFrame]) -> int:
    say(f"Conectando con {args.puerto} (el Bluetooth puede tardar unos segundos)…")
    bus = Elm327Bus(args.puerto, args.velocidad * 1000)
    try:
        say(f"Chip: {bus.version} · tensión: {bus.command('ATRV')}")
        if any(v in bus.version for v in ("v1.5", "v1.4a")):
            say("  Es un clon: Elm Electronics nunca publicó esa versión.")
        say(f"Comandos no admitidos: {', '.join(bus.unsupported) or 'ninguno'}")
        if not bus.listen_only_confirmed:
            say("  Sin AT CSM1: no se puede confirmar que escuche sin enviar ACK.")

        say(f"\n1. Escucha de todo el bus, {args.segundos:g} s…")
        frames, errors = listen(bus, args.segundos)
        captured += frames
        counts = Counter(f.key for f in frames)
        rate = len(frames) / args.segundos
        say(f"   {len(frames)} tramas ({rate:.0f}/s), {len(counts)} IDs, {bus.overflows} saturaciones, "
            f"{bus.bad_lines} líneas dañadas, {errors} errores")
        for key, n in counts.most_common(60):
            say(f"   {format_id(*key):>8}  {n}")
        if errors > len(frames):
            say("   Muchos errores: velocidad equivocada o contacto defectuoso. No sigo.")
            return 1
    finally:
        bus.shutdown()

    if counts:
        # El ID más frecuente es el peor caso para el enlace.
        key, _ = counts.most_common(1)[0]
        say(f"\n2. Filtrando solo {format_id(*key)}, 8 s…")
        time.sleep(0.5)
        bus = Elm327Bus(args.puerto, args.velocidad * 1000, ids=f"{key[0]:X}", extended=key[1])
        try:
            frames, _ = listen(bus, 8)
            captured += frames
            say(f"   {len(frames) / 8:.0f} tramas/s, {bus.overflows} saturaciones, {bus.bad_lines} líneas dañadas")
        finally:
            bus.shutdown()

    answered = 0
    if args.obd:
        say("\n3. Lecturas OBD-II (transmite peticiones estándar)…")
        time.sleep(0.5)
        bus = Elm327Bus(args.puerto, args.velocidad * 1000)
        try:
            start = time.monotonic()
            for _ in range(5):
                for pid in OBD_READ_PIDS:
                    msgs = bus.obd_query(bytes([0x01, pid]))
                    captured += [to_frame(m) for m in msgs]
                    data = next((m.data for m in msgs[1:] if m.data[1:3] == bytes([0x41, pid])), None)
                    if data is not None:
                        answered += 1
                        name, unit, size, formula = OBD_PIDS[pid]
                        say(f"   {name}: {formula(data[3:3 + size]):g} {unit}")
            say(f"   {answered} respuestas, {answered / (time.monotonic() - start):.1f} lecturas/s")
        finally:
            bus.shutdown()

    say("\nCONCLUSIÓN")
    if len(counts) >= 5:
        say("   Hay CAN de difusión en la toma: el ELM327 sirve, mejor filtrando pocos IDs cada vez.")
    elif counts:
        say("   Solo se ven unos pocos IDs: probablemente una pasarela (gateway) filtra la toma OBD.")
    elif answered:
        say("   Sin difusión pero con OBD-II: hay una pasarela, o el clon no monitoriza. Quedan las lecturas OBD-II.")
    else:
        say("   Ni una trama: contacto quitado, pasarela, otra velocidad o clon sin monitorización.")
        if not args.obd:
            say("   Repite con --obd para distinguirlo.")
    return 0 if counts or answered else 1


if __name__ == "__main__":
    raise SystemExit(main())

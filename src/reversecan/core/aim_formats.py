"""Lectura/escritura de formatos de archivo de sniffers AiM (CANKey / RaceStudio).

Solo interoperabilidad de ARCHIVOS: no se soporta hardware AiM. Todo lo que no se ha podido
confirmar con muestras reales está marcado ``[hipótesis]`` y su constante ``TODO`` indica qué
muestra lo cerraría.

Formatos:
- CSV de sniffer AiM (cabecera conocida, resto tolerante).
- ``.xcz`` = zlib(``.xck``).
- ``.xck``: contenedor etiquetado tipo XRK (layout PROVISIONAL).
- ``.mf4``: opcional vía ``asammdf`` (import perezoso).
"""

from __future__ import annotations

import csv
import importlib.util
import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from reversecan.core.frame import CanFrame

# ---------------------------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------------------------
CSV_HEADER = ["Ts[ms]", "Ts[us]", "CAN id[hex]", "Extended", "Direction/Type", "DLC",
              "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"]
CSV_SCAN_LINES = 50
SUPPORTED_EXTENSIONS = (".xck", ".xcz", ".mf4", ".csv")

# [hipótesis] TODO(validar con muestra real .xck + su .csv): todo el layout binario siguiente.
XCK_TAG_START = b"<"            # [hipótesis] TODO(validar con muestra real .xck + su .csv)
XCK_TAG_END = b">"              # [hipótesis] TODO(validar con muestra real .xck + su .csv)
XCK_TAG_NAME_LEN = 4            # [hipótesis] nombre fijo de 4 bytes, 3 letras rellenas con NUL
XCK_TAG_LEN_FMT = "<I"          # [hipótesis] longitud u32 LE
XCK_REC_START = b"("            # [hipótesis] TODO(validar con muestra real .xck + su .csv)
XCK_REC_END = b")"              # [hipótesis] TODO(validar con muestra real .xck + su .csv)
XCK_REC_FRAME_KINDS = (b"t", b"k")  # [hipótesis] (t / (k = tramas
XCK_REC_HEAD_FMT = "<IIBB"      # [hipótesis] ts_us u32, id u32 (bit31 = ext), flags u8, dlc u8
XCK_EXT_BIT = 0x80000000        # [hipótesis] TODO(validar con muestra real .xck + su .csv)
XCK_FLAG_TX = 0x01              # [hipótesis] bit0 de flags = Tx
XCK_BUCN_FMT = "<IB"            # [hipótesis] bitrate u32 + flags u8
XCK_BUCN_FLAG_TERM120 = 0x01    # [hipótesis] bit0 = 120 Ohm
XCK_BUCN_FLAG_SILENT = 0x02     # [hipótesis] bit1 = silent
XCK_SRC_ENCODING = "ascii"      # [hipótesis] SRC = líneas ``clave=valor`` (logger_id, firmware, date)
XCK_REQUIRED_TAG = "CNF"        # confirmado por análisis estático


# ---------------------------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------------------------
@dataclass(slots=True)
class AimCsvResult:
    frames: list[CanFrame]
    skipped: int = 0


def _find_header(lines: list[str]) -> tuple[int, str] | None:
    for i, line in enumerate(lines):
        stripped = line.lstrip("\ufeff").strip()
        if stripped.startswith("Ts[ms]"):
            sep = ","
            for cand in (";", "\t"):
                if stripped.count(cand) > stripped.count(sep):
                    sep = cand
            return i, sep
    return None


def is_aim_csv(path: str | Path) -> bool:
    """True si en las primeras ~50 líneas aparece la cabecera ``Ts[ms]...``."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            lines = [fh.readline() for _ in range(CSV_SCAN_LINES)]
    except OSError:
        return False
    return _find_header([ln for ln in lines if ln]) is not None


def _aim_timestamp(ms: int, us: int) -> float:
    """Segundos a partir de Ts[ms] y Ts[us].

    [hipótesis] TODO(validar con un .csv real de CANKey): se asumen complementarios
    (``ms/1000 + us/1e6``). Si Ts[us] >= 1000 (no puede ser un resto) y ``us/1000`` está a
    menos de 1 ms de ``ms``, se interpreta como el tiempo completo en µs.
    """
    if us >= 1000 and abs(us / 1000 - ms) <= 1:
        return us / 1e6
    return ms / 1000 + us / 1e6


def _parse_hex(text: str) -> int:
    t = text.strip()
    if t.lower().startswith("0x"):
        t = t[2:]
    return int(t, 16)


_TRUE = {"1", "true", "yes"}
_FALSE = {"0", "false", "no"}


def _parse_bool(text: str) -> bool:
    t = text.strip().lower()
    if t in _TRUE:
        return True
    if t in _FALSE:
        return False
    raise ValueError(f"Booleano no válido: {text!r}")


def _parse_csv_row(row: list[str]) -> CanFrame | None:
    if len(row) < 6:
        return None
    try:
        ms = int(row[0].strip())
        us = int(row[1].strip())
        cid = _parse_hex(row[2])
        ext = _parse_bool(row[3])
        is_rx = row[4].strip().lower() != "tx"
        dlc = int(row[5].strip())
        if not 0 <= dlc <= 8:
            return None
        cells = [c.strip() for c in row[6:6 + dlc]]
        if len(cells) < dlc or any(not c for c in cells):
            return None
        data = bytes(_parse_hex(c) for c in cells)
    except ValueError:
        return None
    return CanFrame(_aim_timestamp(ms, us), cid, data, is_extended=ext, is_rx=is_rx)


def _csv_rows(path: str | Path) -> Iterator[CanFrame | None]:
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
        text = fh.read().splitlines()
    found = _find_header(text[:CSV_SCAN_LINES])
    if found is None:
        raise ValueError("Cabecera AiM 'Ts[ms]' no encontrada")
    idx, sep = found
    for row in csv.reader(text[idx + 1:], delimiter=sep):
        if not row or not any(c.strip() for c in row):
            continue
        yield _parse_csv_row(row)


def iter_aim_csv_frames(path: str | Path) -> Iterator[CanFrame]:
    for frame in _csv_rows(path):
        if frame is not None:
            yield frame


def read_aim_csv(path: str | Path) -> AimCsvResult:
    frames: list[CanFrame] = []
    skipped = 0
    for frame in _csv_rows(path):
        if frame is None:
            skipped += 1
        else:
            frames.append(frame)
    return AimCsvResult(frames, skipped)


def write_aim_csv(path: str | Path, frames: list[CanFrame] | Iterator[CanFrame]) -> int:
    """Escribe el CSV con la cabecera exacta. Devuelve el número de tramas escritas."""
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(CSV_HEADER) + "\n")
        for f in frames:
            if f.dlc > 8:
                continue
            ms, us = divmod(round(f.timestamp * 1e6), 1000)
            cells = [f"{b:02X}" for b in f.data] + [""] * (8 - f.dlc)
            row = [str(ms), str(us), f"{f.arbitration_id:X}", "1" if f.is_extended else "0",
                   "Rx" if f.is_rx else "Tx", str(f.dlc), *cells]
            fh.write(",".join(row) + "\n")
            n += 1
    return n


# ---------------------------------------------------------------------------------------------
# .xcz
# ---------------------------------------------------------------------------------------------
def _repair_xcz_header(data: bytes) -> bytes:
    """Gancho para firmware antiguo con cabecera deflate defectuosa.

    [hipótesis] TODO(validar con muestra .xcz de firmware antiguo): RaceStudio repara estas
    cabeceras pero no hay muestra, así que NO se inventa la reparación: devuelve los datos tal cual.
    """
    return data


MAX_XCK_BYTES = 4 * 1024**3  # límite de seguridad ante ficheros corruptos o maliciosos (bomba zlib)


def decompress_xcz(data: bytes, max_bytes: int = MAX_XCK_BYTES) -> tuple[bytes, bool]:
    """Descomprime zlib de forma incremental. Devuelve (bytes, completo?). Tolera truncado y basura."""
    d = zlib.decompressobj()
    out = bytearray()
    data = _repair_xcz_header(data)
    try:
        for i in range(0, len(data), 4096):
            out += d.decompress(data[i:i + 4096], max(1, max_bytes - len(out)))
            if len(out) >= max_bytes:
                return bytes(out[:max_bytes]), False
        out += d.flush()
    except zlib.error:
        return bytes(out), False
    return bytes(out), d.eof


# ---------------------------------------------------------------------------------------------
# .xck
# ---------------------------------------------------------------------------------------------
@dataclass(slots=True)
class AimSnifferRecording:
    metadata: dict
    frames: list[CanFrame] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Tag:
    name: str
    offset: int
    payload_start: int
    length: int

    @property
    def end(self) -> int:
        return self.payload_start + self.length + len(XCK_TAG_END)


_TAG_HEAD = XCK_TAG_NAME_LEN + struct.calcsize(XCK_TAG_LEN_FMT)
_NAME_RE = re.compile(rb"[A-Za-z]{3,4}")
_REC_HEAD = struct.calcsize(XCK_REC_HEAD_FMT)


def _try_tag(data: bytes, pos: int, limit: int) -> _Tag | None:
    start = pos + len(XCK_TAG_START)
    if start + _TAG_HEAD > limit:
        return None
    raw_name = data[start:start + XCK_TAG_NAME_LEN].rstrip(b"\0 ")
    if not _NAME_RE.fullmatch(raw_name):
        return None
    (length,) = struct.unpack_from(XCK_TAG_LEN_FMT, data, start + XCK_TAG_NAME_LEN)
    pstart = start + _TAG_HEAD
    if pstart + length + len(XCK_TAG_END) > limit or data[pstart + length:pstart + length + 1] != XCK_TAG_END:
        return None
    return _Tag(raw_name.decode("ascii"), pos, pstart, length)


def _try_record(data: bytes, pos: int) -> tuple[bytes, tuple, int, int] | None:
    """Devuelve (tipo, cabecera, inicio_datos, fin) o None si no encaja un registro."""
    kind = data[pos + 1:pos + 2]
    if kind not in XCK_REC_FRAME_KINDS:
        return None
    hstart = pos + 1 + len(kind)
    if hstart + _REC_HEAD > len(data):
        return None
    head = struct.unpack_from(XCK_REC_HEAD_FMT, data, hstart)
    dstart = hstart + _REC_HEAD
    end = dstart + head[3] + len(XCK_REC_END)
    if end > len(data) or data[end - 1:end] != XCK_REC_END:
        return None
    return kind, head, dstart, end


def _walk(data: bytes, start: int, stop: int):
    """Genera ('tag', _Tag) y ('rec', (kind, head, dstart, end, pos)) saltando lo desconocido."""
    pos = start
    while pos < stop:
        b = data[pos:pos + 1]
        if b == XCK_TAG_START:
            tag = _try_tag(data, pos, stop)
            if tag is not None:
                yield "tag", tag
                pos = tag.end
                continue
        elif b == XCK_REC_START:
            rec = _try_record(data[:stop], pos)
            if rec is not None:
                yield "rec", (*rec, pos)
                pos = rec[3]
                continue
        pos += 1


def _parse_src(payload: bytes, meta: dict) -> None:
    text = payload.decode(XCK_SRC_ENCODING, errors="replace")
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in ("logger_id", "firmware", "date"):
            meta[key.strip()] = value.strip()


def _parse_bucn(payload: bytes, meta: dict) -> None:
    if len(payload) < struct.calcsize(XCK_BUCN_FMT):
        return
    bitrate, flags = struct.unpack_from(XCK_BUCN_FMT, payload)
    meta["bitrate"] = bitrate
    meta["termination_120"] = bool(flags & XCK_BUCN_FLAG_TERM120)
    meta["silent"] = bool(flags & XCK_BUCN_FLAG_SILENT)


def parse_xck(data: bytes) -> AimSnifferRecording:
    """Analiza un .xck con el layout PROVISIONAL. Lanza ValueError si falta el tag CNF."""
    meta: dict = {k: None for k in ("logger_id", "firmware", "date", "bitrate", "termination_120", "silent")}
    meta["channels"] = 0
    frames: list[CanFrame] = []
    warnings: list[str] = []
    cnf_found = False
    skipped_dlc = 0
    for kind, item in _walk(data, 0, len(data)):
        if kind == "tag":
            if item.name == XCK_REQUIRED_TAG:
                cnf_found = True
                end = item.payload_start + item.length
                for k2, sub in _walk(data, item.payload_start, end):
                    if k2 != "tag":
                        continue
                    payload = data[sub.payload_start:sub.payload_start + sub.length]
                    if sub.name == "SRC":
                        _parse_src(payload, meta)
                    elif sub.name == "BUCN":
                        _parse_bucn(payload, meta)
            elif item.name == "CHS":
                meta["channels"] += 1
            continue
        _k, (ts_us, cid, flags, dlc), dstart, _end, _pos = item
        if dlc > 8:
            skipped_dlc += 1
            continue
        frames.append(CanFrame(ts_us / 1e6, cid & ~XCK_EXT_BIT & 0xFFFFFFFF, data[dstart:dstart + dlc],
                               is_extended=bool(cid & XCK_EXT_BIT), is_rx=not flags & XCK_FLAG_TX))
    if not cnf_found:
        raise ValueError("Tag CNF no encontrado: no parece un .xck (o el layout hipotético no coincide)")
    if skipped_dlc:
        warnings.append(f"{skipped_dlc} registros con DLC > 8 omitidos (sin soporte CAN FD)")
    return AimSnifferRecording(meta, frames, warnings)


def hexdump_structure(data: bytes) -> str:
    """Lista tags y registros hallados con su offset (ayuda de depuración)."""
    lines: list[str] = []

    def dump(start: int, stop: int, indent: str) -> None:
        for kind, item in _walk(data, start, stop):
            if kind == "tag":
                lines.append(f"{indent}0x{item.offset:08X} TAG {item.name} len={item.length}")
                if item.name == XCK_REQUIRED_TAG:
                    dump(item.payload_start, item.payload_start + item.length, indent + "  ")
            else:
                rec_kind, head, _ds, _end, pos = item
                lines.append(f"{indent}0x{pos:08X} REC ({rec_kind.decode()} ts_us={head[0]} id=0x{head[1]:X} "
                             f"flags=0x{head[2]:02X} dlc={head[3]}")
    # Los registros anidados dentro de un tag no se recorren: _walk salta el payload completo.
    dump(0, len(data), "")
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------
# .mf4 (opcional)
# ---------------------------------------------------------------------------------------------
def _asammdf_available() -> bool:
    return importlib.util.find_spec("asammdf") is not None


def read_mf4_frames(path: str | Path) -> list[CanFrame]:
    """Lee tramas CAN de un MF4 de bus logging (CAN_DataFrame.*). Requiere ``asammdf``."""
    try:
        from asammdf import MDF  # import perezoso: dependencia opcional
    except ImportError as exc:
        raise ImportError("Leer .mf4 requiere asammdf: pip install asammdf") from exc
    frames: list[CanFrame] = []
    with MDF(str(path)) as mdf:
        for name, occurrences in mdf.channels_db.items():
            if name != "CAN_DataFrame.ID":
                continue
            for group, _idx in occurrences:
                def get(suffix: str, _g=group):
                    return mdf.get(f"CAN_DataFrame.{suffix}", group=_g)
                ids = get("ID")
                times = ids.timestamps
                dlcs = get("DLC").samples
                datas = get("DataBytes").samples
                try:
                    ide = get("IDE").samples
                except Exception:  # noqa: BLE001
                    ide = None
                try:
                    dirs = get("Dir").samples
                except Exception:  # noqa: BLE001
                    dirs = None
                for i, t in enumerate(times):
                    dlc = int(dlcs[i])
                    if dlc > 8:
                        continue
                    raw_id = int(ids.samples[i])
                    ext = bool(ide[i]) if ide is not None else raw_id > 0x7FF
                    frames.append(CanFrame(float(t), raw_id & 0x1FFFFFFF, bytes(int(x) for x in datas[i][:dlc]),
                                           is_extended=ext, is_rx=not (dirs is not None and int(dirs[i]) == 1)))
    frames.sort(key=lambda f: f.timestamp)
    return frames


# ---------------------------------------------------------------------------------------------
# Despacho
# ---------------------------------------------------------------------------------------------
def can_read(path: str | Path) -> bool:
    ext = Path(path).suffix.lower()
    if ext in (".xck", ".xcz"):
        return True
    if ext == ".mf4":
        return _asammdf_available()
    if ext == ".csv":
        return is_aim_csv(path)
    return False


def read_aim_sniffer(path: str | Path) -> AimSnifferRecording:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".xck":
        return parse_xck(p.read_bytes())
    if ext == ".xcz":
        raw, complete = decompress_xcz(p.read_bytes())
        rec = parse_xck(raw)
        if not complete:
            rec.warnings.append("Archivo .xcz truncado o corrupto: se devuelve lo descomprimido")
        return rec
    if ext == ".csv":
        res = read_aim_csv(p)
        warns = [f"{res.skipped} filas malformadas omitidas"] if res.skipped else []
        return AimSnifferRecording({"source": "csv", "skipped": res.skipped}, res.frames, warns)
    if ext == ".mf4":
        return AimSnifferRecording({"source": "mf4"}, read_mf4_frames(p), [])
    raise ValueError(f"Extensión no soportada: {ext or '(ninguna)'}")


def iter_aim_frames(path: str | Path) -> Iterator[CanFrame]:
    if Path(path).suffix.lower() == ".csv":
        yield from iter_aim_csv_frames(path)
        return
    yield from read_aim_sniffer(path).frames

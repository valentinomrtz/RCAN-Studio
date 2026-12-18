"""Diagnóstico pasivo: ISO-TP (ISO 15765-2), UDS (ISO 14229) y OBD-II (SAE J1979) a partir de la captura.

Solo escucha: reensambla lo que una herramienta de diagnóstico (lector OBD-II, VCDS, Techstream…) y
el coche se dicen, y lo traduce. No transmite nada.

- **ISO-TP**, direccionamiento normal: trama simple (SF), primera (FF), consecutivas (CF) y control de
  flujo (FC). Se buscan en los IDs de diagnóstico habituales (11 bits 0x600–0x7FF; 29 bits 0x18DA/0x18DB).
- **UDS:** nombre del servicio, DID en 0x22/0x62/0x2E, sesión, respuestas negativas (NRC).
- **OBD-II:** modo 01 con las fórmulas de los PID más usados (velocidad, RPM, temperaturas…), modo 03
  (DTC) y modo 09 PID 02 (VIN). Los PID se devuelven también como series temporales, que sirven de
  referencia para «Identificar con referencia».
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .frame import CanFrame, MessageKey, format_id

# ----------------------------------------------------------------------------- tablas
UDS_SERVICES = {
    0x10: "Control de sesión", 0x11: "Reinicio de ECU", 0x14: "Borrar DTC", 0x19: "Leer DTC",
    0x22: "Leer dato (DID)", 0x23: "Leer memoria", 0x24: "Leer escala de DID", 0x27: "Acceso de seguridad",
    0x28: "Control de comunicación", 0x29: "Autenticación", 0x2A: "Leer DID periódico",
    0x2C: "Definir DID dinámico", 0x2E: "Escribir dato (DID)", 0x2F: "Control de E/S", 0x31: "Rutina",
    0x34: "Solicitar descarga", 0x35: "Solicitar subida", 0x36: "Transferir datos", 0x37: "Fin de transferencia",
    0x3D: "Escribir memoria", 0x3E: "Tester presente", 0x85: "Control de DTC", 0x87: "Control de enlace",
}
OBD_SERVICES = {
    0x01: "OBD: datos actuales", 0x02: "OBD: imagen congelada", 0x03: "OBD: DTC confirmados",
    0x04: "OBD: borrar DTC", 0x06: "OBD: resultados de monitores", 0x07: "OBD: DTC pendientes",
    0x08: "OBD: control de componentes", 0x09: "OBD: información del vehículo", 0x0A: "OBD: DTC permanentes",
}
NRC = {
    0x10: "rechazo general", 0x11: "servicio no soportado", 0x12: "subfunción no soportada",
    0x13: "longitud o formato incorrecto", 0x14: "respuesta demasiado larga", 0x21: "ocupado, repetir",
    0x22: "condiciones no correctas", 0x24: "secuencia de petición errónea", 0x31: "fuera de rango",
    0x33: "acceso de seguridad denegado", 0x35: "clave no válida", 0x36: "demasiados intentos",
    0x37: "tiempo de espera no cumplido", 0x72: "fallo de programación", 0x78: "respuesta pendiente",
    0x7E: "subfunción no soportada en esta sesión", 0x7F: "servicio no soportado en esta sesión",
}
SESSIONS = {0x01: "por defecto", 0x02: "programación", 0x03: "extendida", 0x04: "seguridad"}
DIDS = {
    0xF186: "Sesión activa", 0xF187: "Referencia de recambio", 0xF188: "Referencia de software",
    0xF189: "Versión de software", 0xF18A: "Proveedor", 0xF18B: "Fecha de fabricación",
    0xF18C: "Número de serie", 0xF190: "VIN", 0xF191: "Referencia de hardware",
    0xF192: "Referencia de hardware del proveedor", 0xF194: "Referencia de software del proveedor",
    0xF195: "Versión de software del proveedor", 0xF197: "Nombre del sistema", 0xF19E: "Nombre del fichero ODX",
}


def _u16(a: int, b: int) -> int:
    return 256 * a + b


# PID: (nombre, unidad, nº de bytes, fórmula sobre los bytes A, B…)
OBD_PIDS: dict[int, tuple[str, str, int, object]] = {
    0x04: ("Carga calculada", "%", 1, lambda d: d[0] * 100 / 255),
    0x05: ("Temperatura del refrigerante", "°C", 1, lambda d: d[0] - 40),
    0x06: ("Ajuste de combustible corto B1", "%", 1, lambda d: d[0] * 100 / 128 - 100),
    0x07: ("Ajuste de combustible largo B1", "%", 1, lambda d: d[0] * 100 / 128 - 100),
    0x0A: ("Presión de combustible", "kPa", 1, lambda d: 3 * d[0]),
    0x0B: ("Presión del colector", "kPa", 1, lambda d: d[0]),
    0x0C: ("RPM del motor", "rpm", 2, lambda d: _u16(d[0], d[1]) / 4),
    0x0D: ("Velocidad", "km/h", 1, lambda d: d[0]),
    0x0E: ("Avance del encendido", "°", 1, lambda d: d[0] / 2 - 64),
    0x0F: ("Temperatura del aire de admisión", "°C", 1, lambda d: d[0] - 40),
    0x10: ("Caudal de aire (MAF)", "g/s", 2, lambda d: _u16(d[0], d[1]) / 100),
    0x11: ("Posición del acelerador", "%", 1, lambda d: d[0] * 100 / 255),
    0x1F: ("Tiempo desde el arranque", "s", 2, lambda d: _u16(d[0], d[1])),
    0x21: ("Distancia con testigo MIL", "km", 2, lambda d: _u16(d[0], d[1])),
    0x2F: ("Nivel de combustible", "%", 1, lambda d: d[0] * 100 / 255),
    0x31: ("Distancia desde borrado de DTC", "km", 2, lambda d: _u16(d[0], d[1])),
    0x33: ("Presión barométrica", "kPa", 1, lambda d: d[0]),
    0x42: ("Tensión del módulo de control", "V", 2, lambda d: _u16(d[0], d[1]) / 1000),
    0x43: ("Carga absoluta", "%", 2, lambda d: _u16(d[0], d[1]) * 100 / 255),
    0x45: ("Posición relativa del acelerador", "%", 1, lambda d: d[0] * 100 / 255),
    0x46: ("Temperatura ambiente", "°C", 1, lambda d: d[0] - 40),
    0x49: ("Pedal del acelerador D", "%", 1, lambda d: d[0] * 100 / 255),
    0x4A: ("Pedal del acelerador E", "%", 1, lambda d: d[0] * 100 / 255),
    0x4C: ("Mando del acelerador", "%", 1, lambda d: d[0] * 100 / 255),
    0x5A: ("Posición relativa del pedal", "%", 1, lambda d: d[0] * 100 / 255),
    0x5B: ("Batería híbrida restante", "%", 1, lambda d: d[0] * 100 / 255),
    0x5C: ("Temperatura del aceite", "°C", 1, lambda d: d[0] - 40),
    0x5E: ("Consumo de combustible", "L/h", 2, lambda d: _u16(d[0], d[1]) / 20),
    0x62: ("Par real del motor", "%", 1, lambda d: d[0] - 125),
    0xA6: ("Cuentakilómetros", "km", 4, lambda d: ((d[0] << 24) | (d[1] << 16) | (d[2] << 8) | d[3]) / 10),
}
# WMI (3 primeros caracteres del VIN) → fabricante; los más habituales.
WMI = {
    "JTD": "Toyota", "JTE": "Toyota", "JTM": "Toyota", "JTN": "Toyota", "JT2": "Toyota", "JT3": "Toyota",
    "4T1": "Toyota", "5TD": "Toyota", "2T3": "Toyota", "SB1": "Toyota", "VNK": "Toyota", "JTH": "Lexus",
    "JHM": "Honda", "1HG": "Honda", "2HG": "Honda", "SHH": "Honda", "5J6": "Honda", "19X": "Honda",
    "JH4": "Acura", "WVW": "Volkswagen", "WV1": "Volkswagen", "WV2": "Volkswagen", "3VW": "Volkswagen",
    "WAU": "Audi", "TRU": "Audi", "VSS": "SEAT", "TMB": "Škoda", "WBA": "BMW", "WBS": "BMW M",
    "WDD": "Mercedes-Benz", "WDB": "Mercedes-Benz", "W1K": "Mercedes-Benz", "KMH": "Hyundai",
    "TMA": "Hyundai", "5NP": "Hyundai", "KNA": "Kia", "KND": "Kia", "U5Y": "Kia", "1FA": "Ford",
    "1FT": "Ford", "WF0": "Ford", "1G1": "Chevrolet", "1GC": "Chevrolet", "W0L": "Opel", "VF1": "Renault",
    "VF3": "Peugeot", "VF7": "Citroën", "ZFA": "Fiat", "JN1": "Nissan", "SJN": "Nissan", "JM1": "Mazda",
    "JF1": "Subaru", "JF2": "Subaru", "YV1": "Volvo", "5YJ": "Tesla", "7SA": "Tesla", "LRW": "Tesla",
}


# ----------------------------------------------------------------------------- tipos
@dataclass(frozen=True)
class DiagMessage:
    """Mensaje ISO-TP completo (petición o respuesta) y su traducción."""

    timestamp: float
    key: MessageKey
    payload: bytes
    response: bool
    service: str
    detail: str
    did: int | None = None  # respuesta 0x62: DID leído…
    value: bytes = b""  # … y sus bytes de datos

    @property
    def id_text(self) -> str:
        return format_id(*self.key)


@dataclass
class DiagReport:
    messages: list[DiagMessage] = field(default_factory=list)
    vin: str = ""
    dtcs: list[str] = field(default_factory=list)
    # «OBD-II · Velocidad (km/h)» → (tiempos, valores)
    series: dict[str, tuple[list[float], list[float]]] = field(default_factory=dict)
    dids: dict[int, int] = field(default_factory=dict)  # DID → nº de respuestas

    @property
    def manufacturer(self) -> str:
        return WMI.get(self.vin[:3], "") if len(self.vin) == 17 else ""

    def summary(self) -> str:
        if not self.messages:
            return "No hay tráfico de diagnóstico (ISO-TP) en la captura."
        parts = [f"{len(self.messages)} mensajes de diagnóstico"]
        if self.vin:
            parts.append(f"VIN {self.vin}" + (f" ({self.manufacturer})" if self.manufacturer else ""))
        if self.series:
            n = len(self.series)
            parts.append("1 magnitud con valores" if n == 1 else f"{n} magnitudes con valores")
        if self.dids:
            n = len(self.dids)
            parts.append("1 DID leído" if n == 1 else f"{n} DID leídos")
        if self.dtcs:
            parts.append(f"DTC: {', '.join(self.dtcs)}")
        return " · ".join(parts) + "."


# ----------------------------------------------------------------------------- ISO-TP
def is_diag_id(key: MessageKey) -> bool:
    arb, ext = key
    if ext:
        return (arb >> 16) & 0xFF in (0xDA, 0xDB)
    return 0x600 <= arb <= 0x7FF


class IsoTpAssembler:
    """Reensamblado por ID (direccionamiento normal). Devuelve (t, clave, payload) al completar."""

    def __init__(self) -> None:
        self._pending: dict[MessageKey, tuple[float, int, bytearray, int]] = {}  # t, longitud, datos, sec.

    def feed(self, frame: CanFrame) -> tuple[float, MessageKey, bytes] | None:
        d = frame.data
        if not d:
            return None
        key = frame.key
        kind = d[0] >> 4
        if kind == 0:  # trama simple
            n = d[0] & 0x0F
            if n == 0 and len(d) > 2:  # CAN FD: longitud en el byte 1
                n, data = d[1], d[2 : 2 + d[1]]
            else:
                data = d[1 : 1 + n]
            if 1 <= n == len(data):
                return frame.timestamp, key, bytes(data)
            return None
        if kind == 1 and len(d) >= 8:  # primera trama
            n = ((d[0] & 0x0F) << 8) | d[1]
            if n > 7:
                self._pending[key] = (frame.timestamp, n, bytearray(d[2:]), 1)
            return None
        if kind == 2:  # consecutiva
            pending = self._pending.get(key)
            if pending is None:
                return None
            t0, n, buf, seq = pending
            if d[0] & 0x0F != seq & 0x0F:
                del self._pending[key]  # se ha perdido una trama: se descarta el mensaje
                return None
            buf += d[1:]
            if len(buf) >= n:
                del self._pending[key]
                return t0, key, bytes(buf[:n])
            self._pending[key] = (t0, n, buf, seq + 1)
        return None  # control de flujo (3) u otra cosa


# ----------------------------------------------------------------------------- traducción
def _dtc(a: int, b: int) -> str:
    return "PCBU"[a >> 6] + f"{(a >> 4) & 3}{a & 0x0F:X}{b:02X}"


def _ascii(data: bytes) -> str:
    return "".join(chr(c) for c in data if 32 <= c < 127).strip()


def translate(payload: bytes, report: DiagReport | None = None, t: float = 0.0) -> tuple[bool, str, str]:
    """(es respuesta, servicio, detalle). Si se pasa ``report``, acumula VIN, DTC y series."""
    sid = payload[0]
    rest = payload[1:]
    if sid == 0x7F and len(rest) >= 2:
        name = UDS_SERVICES.get(rest[0]) or OBD_SERVICES.get(rest[0]) or f"0x{rest[0]:02X}"
        return True, "Respuesta negativa", f"{name}: {NRC.get(rest[1], f'NRC 0x{rest[1]:02X}')}"
    response = 0x40 <= sid <= 0x4A or sid >= 0x50 and (sid - 0x40) in UDS_SERVICES
    base = sid - 0x40 if response else sid
    if base in OBD_SERVICES:
        return response, OBD_SERVICES[base], _obd_detail(base, rest, response, report, t)
    if base not in UDS_SERVICES:
        return response, f"Servicio 0x{sid:02X}", rest.hex(" ").upper()
    name = UDS_SERVICES[base]
    detail = rest.hex(" ").upper()
    if base == 0x10 and rest:
        detail = f"sesión {SESSIONS.get(rest[0] & 0x7F, f'0x{rest[0]:02X}')}"
    elif base in (0x22, 0x2E) and len(rest) >= 2:
        if response or base == 0x2E:
            did = _u16(rest[0], rest[1])
            value = rest[2:]
            text = _ascii(value) if did >= 0xF180 and value and all(32 <= c < 127 or c == 0 for c in value) else ""
            detail = f"DID 0x{did:04X} {DIDS.get(did, '')} = {text or value.hex(' ').upper()}".replace("  ", " ")
            if report is not None and response:
                report.dids[did] = report.dids.get(did, 0) + 1
                if did == 0xF190 and len(text) == 17:
                    report.vin = text
                elif 1 <= len(value) <= 4 and did < 0xF180:  # valor numérico: serie para buscarlo en el bus
                    label = f"UDS · DID 0x{did:04X} (bruto)"
                    ts, ys = report.series.setdefault(label, ([], []))
                    ts.append(t)
                    ys.append(float(int.from_bytes(value, "big")))
        else:
            dids = [_u16(rest[i], rest[i + 1]) for i in range(0, len(rest) - 1, 2)]
            detail = ", ".join(f"DID 0x{d:04X} {DIDS.get(d, '')}".strip() for d in dids)
    elif base == 0x27 and rest:
        detail = ("semilla" if rest[0] % 2 else "clave") if response else ("pide semilla" if rest[0] % 2 else "envía clave")
        detail += f" (nivel {(rest[0] + 1) // 2})"
    elif base == 0x19 and response and len(rest) >= 2:
        codes = [_dtc(rest[i], rest[i + 1]) for i in range(2, len(rest) - 3, 4)]
        detail = f"{len(codes)} DTC: {', '.join(codes)}" if codes else "sin DTC"
    return response, name, detail


def _obd_detail(mode: int, rest: bytes, response: bool, report: DiagReport | None, t: float) -> str:
    if mode in (0x01, 0x02):
        if not response:
            return ", ".join(f"PID 0x{p:02X} {OBD_PIDS.get(p, ('',))[0]}".strip() for p in rest)
        out, i = [], 0
        while i < len(rest):  # una respuesta puede traer varios PID seguidos
            pid = rest[i]
            spec = OBD_PIDS.get(pid)
            if spec is None:
                if pid % 0x20 == 0:  # PID soportados (bitmap de 4 bytes)
                    out.append(f"PID soportados 0x{pid + 1:02X}–0x{pid + 0x20:02X}")
                    i += 5
                    continue
                out.append(f"PID 0x{pid:02X} = {rest[i + 1:].hex(' ').upper()}")
                break
            name, unit, n, fn = spec
            data = rest[i + 1 : i + 1 + n]
            if len(data) < n:
                break
            value = float(fn(data))
            out.append(f"{name} = {value:g} {unit}")
            if report is not None and mode == 0x01:
                ts, ys = report.series.setdefault(f"OBD-II · {name} ({unit})", ([], []))
                ts.append(t)
                ys.append(value)
            i += 1 + n
        return "; ".join(out)
    if mode in (0x03, 0x07, 0x0A) and response:
        body = rest[1:] if len(rest) % 2 else rest  # CAN: el primer byte es el número de DTC
        codes = [_dtc(body[i], body[i + 1]) for i in range(0, len(body) - 1, 2) if body[i] or body[i + 1]]
        if report is not None:
            report.dtcs += [c for c in codes if c not in report.dtcs]
        return f"{len(codes)} DTC: {', '.join(codes)}" if codes else "sin DTC"
    if mode == 0x09 and rest:
        if response and rest[0] == 0x02 and len(rest) >= 2:
            vin = _ascii(rest[2:])
            if report is not None and len(vin) == 17:
                report.vin = vin
            return f"VIN {vin}"
        return f"info 0x{rest[0]:02X}" + (f" = {_ascii(rest[2:])}" if response and len(rest) > 2 else "")
    return rest.hex(" ").upper()


def analyze(frames: Iterable[CanFrame], did_notes=None) -> DiagReport:
    """Reensambla y traduce el diagnóstico de una secuencia de tramas en orden temporal.

    ``did_notes`` (:class:`~reversecan.core.did_formula.DidNotes`): los DID con fórmula se añaden a
    ``series`` ya en unidades físicas.
    """
    report = DiagReport()
    asm = IsoTpAssembler()
    for frame in frames:
        if not is_diag_id(frame.key):
            continue
        done = asm.feed(frame)
        if done is None:
            continue
        t, key, payload = done
        sid = payload[0]
        # Filtro de cordura: un primer byte que no es servicio conocido suele ser tráfico normal en 0x6xx/0x7xx.
        known = (sid in UDS_SERVICES or sid in OBD_SERVICES or sid == 0x7F
                 or sid - 0x40 in UDS_SERVICES or sid - 0x40 in OBD_SERVICES)
        if not known:
            continue
        response, service, detail = translate(payload, report, t)
        did, value = None, b""
        if sid == 0x62 and len(payload) >= 4:
            did, value = _u16(payload[1], payload[2]), payload[3:]
            formula = did_notes.formula(key, did) if did_notes is not None else None
            if formula is not None:
                try:
                    physical = formula.apply(value)
                except ValueError:
                    physical = None
                if physical is not None:
                    ts, ys = report.series.setdefault(did_notes.label(key, did), ([], []))
                    ts.append(t)
                    ys.append(physical)
                    detail += f" → {physical:g} {did_notes.units.get((key, did), '')}".rstrip()
        report.messages.append(DiagMessage(t, key, payload, response, service, detail, did, value))
    return report


def frames_from_store(store) -> list[CanFrame]:
    """Tramas de los IDs de diagnóstico (del historial de cada uno), en orden temporal."""
    out = []
    for key, stats in store.messages.items():
        if is_diag_id(key):
            out += [CanFrame(t, key[0], d, is_extended=key[1]) for t, d in stats.history]
    out.sort(key=lambda f: f.timestamp)
    return out

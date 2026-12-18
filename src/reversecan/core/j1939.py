"""SAE J1939 (vehículos industriales, maquinaria, el simulador): prioridad, PGN y direcciones del ID de 29 bits.

ID = prioridad (3 bits) · R/DP (2) · PF (8) · PS (8) · SA (8). Si PF < 240 (PDU1) el PS es la dirección
de destino y no forma parte del PGN; si PF ≥ 240 (PDU2) el PS es una extensión del grupo.
"""

from __future__ import annotations

from dataclasses import dataclass

from .frame import MessageKey

# PGN más habituales (J1939-71): abreviatura y descripción.
PGNS = {
    0xEA00: ("RQST", "Petición de PGN"),
    0xE800: ("ACK", "Acuse"),
    0xEC00: ("TP.CM", "Transporte: control de conexión"),
    0xEB00: ("TP.DT", "Transporte: datos"),
    0xEE00: ("AC", "Reclamación de dirección"),
    0xF003: ("EEC2", "Pedal del acelerador, carga"),
    0xF004: ("EEC1", "Régimen y par del motor"),
    0xF005: ("ETC2", "Marcha de la transmisión"),
    0xF001: ("EBC1", "Control de frenos"),
    0xF009: ("VDC2", "Dinámica: volante, guiñada, aceleración lateral"),
    0xFEF1: ("CCVS", "Velocidad del vehículo y control de crucero"),
    0xFEEE: ("ET1", "Temperaturas del motor"),
    0xFEEF: ("EFL/P1", "Presiones y niveles del motor"),
    0xFEF2: ("LFE", "Consumo de combustible"),
    0xFEF5: ("AMB", "Condiciones ambientales"),
    0xFEF6: ("IC1", "Admisión y escape"),
    0xFEF7: ("VEP1", "Tensión de la batería"),
    0xFEFC: ("DD", "Nivel de combustible (pantalla)"),
    0xFEE5: ("HOURS", "Horas de motor"),
    0xFEE9: ("LFC", "Combustible total"),
    0xFEC1: ("VDHR", "Distancia total (alta resolución)"),
    0xFEE0: ("VD", "Distancia del vehículo"),
    0xFEBF: ("EBC2", "Velocidad de las ruedas"),
    0xFECA: ("DM1", "DTC activos"),
    0xFECB: ("DM2", "DTC previos"),
    0xFEDA: ("SOFT", "Identificación de software"),
    0xFEEC: ("VI", "Identificación del vehículo (VIN)"),
    0xFEE6: ("TD", "Fecha y hora"),
    0xFE6C: ("TCO1", "Tacógrafo"),
}


@dataclass(frozen=True)
class J1939Id:
    priority: int
    pgn: int
    source: int
    destination: int | None  # None = difusión (PDU2)

    @property
    def acronym(self) -> str:
        return PGNS.get(self.pgn, ("", ""))[0]

    @property
    def description(self) -> str:
        return PGNS.get(self.pgn, ("", ""))[1]

    def label(self) -> str:
        """«J1939 CCVS · PGN 65265 · SA 0x00» (o sin acrónimo si el PGN no es conocido)."""
        head = f"J1939 {self.acronym}" if self.acronym else "J1939"
        dest = f" → 0x{self.destination:02X}" if self.destination is not None else ""
        return f"{head} · PGN {self.pgn} · SA 0x{self.source:02X}{dest}"


def parse(arbitration_id: int) -> J1939Id:
    priority = (arbitration_id >> 26) & 0x7
    dp = (arbitration_id >> 24) & 0x3
    pf = (arbitration_id >> 16) & 0xFF
    ps = (arbitration_id >> 8) & 0xFF
    sa = arbitration_id & 0xFF
    if pf < 240:
        return J1939Id(priority, (dp << 16) | (pf << 8), sa, ps)
    return J1939Id(priority, (dp << 16) | (pf << 8) | ps, sa, None)


def name_for(key: MessageKey) -> str:
    """Etiqueta J1939 para IDs extendidos con un PGN conocido; vacío en otro caso.

    Solo con PGN conocido: muchos coches usan IDs de 29 bits que no son J1939 (diagnóstico 0x18DA…,
    redes de confort) y decodificarlos todos como J1939 confundiría.
    """
    arb, ext = key
    if not ext:
        return ""
    j = parse(arb)
    return j.label() if j.pgn in PGNS else ""

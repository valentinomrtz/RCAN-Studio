"""Proyectos (.rcproj) y persistencia de notas por ID.

Un proyecto guarda el contexto de un trabajo de ingeniería inversa para retomarlo otro día: DBC,
notas por ID, filtro, series graficadas, última fuente y grabación de referencia. Es JSON legible,
pensado para versionarse junto a las capturas.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .frame import MessageKey

PROJECT_VERSION = 1
PROJECT_EXT = ".rcproj"


def key_to_text(key: MessageKey) -> str:
    """``(0x123, False)`` → ``"123"``; los extendidos llevan sufijo ``x``: ``"18FEF100x"``."""
    arb, ext = key
    return f"{arb:X}{'x' if ext else ''}"


def key_from_text(text: str) -> MessageKey:
    text = text.strip()
    ext = text.lower().endswith("x")
    return int(text[:-1] if ext else text, 16), ext


def notes_to_json(notes: dict[MessageKey, str]) -> dict[str, str]:
    return {key_to_text(k): v for k, v in sorted(notes.items()) if v}


def notes_from_json(data: dict[str, str] | None) -> dict[MessageKey, str]:
    out: dict[MessageKey, str] = {}
    for k, v in (data or {}).items():
        try:
            out[key_from_text(k)] = str(v)
        except ValueError:
            continue  # clave corrupta: se ignora sin perder el resto
    return out


@dataclass
class PlottedSeries:
    kind: str  # "byte" | "sig"
    key: str  # ID en texto (key_to_text)
    item: str  # índice de byte o nombre de señal

    def as_tuple(self) -> tuple:
        k = key_from_text(self.key)
        return ("byte", k, int(self.item)) if self.kind == "byte" else ("sig", k, self.item)


@dataclass
class Project:
    version: int = PROJECT_VERSION
    dbc_path: str = ""
    notes: dict[str, str] = field(default_factory=dict)
    filter_text: str = ""
    plotted: list[PlottedSeries] = field(default_factory=list)
    source: dict = field(default_factory=dict)  # SourceConfig serializado (sin datos sensibles)
    recordings: list[str] = field(default_factory=list)  # capturas asociadas al proyecto
    comment: str = ""
    did_values: list[dict] = field(default_factory=list)  # valores anotados de DID UDS (DidNotes.to_json)

    # --------------------------------------------------------------- E/S
    def save(self, path: str | Path) -> None:
        path = Path(path)
        base = path.parent
        data = asdict(self)
        # Rutas relativas al proyecto cuando es posible: el proyecto se puede mover junto a sus ficheros.
        data["dbc_path"] = _relative(self.dbc_path, base)
        data["recordings"] = [_relative(p, base) for p in self.recordings]
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> Project:
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("El fichero no es un proyecto de RCAN Studio")
        try:
            return cls._from_dict(data, path.parent)
        except (TypeError, AttributeError) as exc:  # JSON válido con campos de otro tipo
            raise ValueError(f"El proyecto está dañado: {exc}") from exc

    @classmethod
    def _from_dict(cls, data: dict, base: Path) -> Project:
        version = int(data.get("version", 0))
        if version > PROJECT_VERSION:
            raise ValueError(f"Proyecto de una versión más nueva ({version}); actualiza la aplicación")
        plotted = []
        for item in data.get("plotted", []):
            try:
                plotted.append(PlottedSeries(str(item["kind"]), str(item["key"]), str(item["item"])))
            except (KeyError, TypeError):
                continue
        return cls(
            version=PROJECT_VERSION,
            dbc_path=_absolute(str(data.get("dbc_path", "")), base),
            notes={str(k): str(v) for k, v in (data.get("notes") or {}).items()},
            filter_text=str(data.get("filter_text", "")),
            plotted=plotted,
            source=dict(data.get("source") or {}),
            recordings=[_absolute(str(p), base) for p in data.get("recordings", [])],
            comment=str(data.get("comment", "")),
            did_values=[d for d in data.get("did_values", []) if isinstance(d, dict)],
        )


def _relative(path: str, base: Path) -> str:
    if not path:
        return ""
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path)


def _absolute(path: str, base: Path) -> str:
    if not path:
        return ""
    p = Path(path)
    return str(p if p.is_absolute() else (base / p).resolve())

"""Genera ``packaging/reversecan.ico`` (16-256 px) a partir del logotipo de la aplicación.

Cada tamaño se renderiza por separado desde el SVG para que los pequeños queden nítidos.
Uso: ``python packaging/make_icon.py``
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

# Mismo dibujo que ``theme.app_icon`` con los colores del tema oscuro, que se leen bien sobre
# el escritorio claro y el oscuro de Windows.
SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect x="2" y="2" width="60" height="60" rx="14" fill="#2C2D31"/>
  <path d="M10 40h8l5-16 6 24 6-30 5 22h14" fill="none" stroke="#7FA7D9" stroke-width="{w}"
        stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""


def render(size: int) -> Image.Image:
    # En tamaños pequeños el trazo se engrosa un poco para que la onda no desaparezca.
    width = 6.5 if size <= 24 else 5.5 if size <= 48 else 5
    renderer = QSvgRenderer(QByteArray(SVG.format(w=width).encode()))
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def main() -> int:
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    images = [render(s) for s in SIZES]
    out = HERE / "reversecan.ico"
    images[-1].save(out, format="ICO", sizes=[(s, s) for s in SIZES], append_images=images[:-1])
    images[-1].save(HERE / "reversecan-256.png")
    print(f"{out} ({out.stat().st_size // 1024} KB, {len(SIZES)} tamaños)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

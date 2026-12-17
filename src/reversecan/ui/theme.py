"""Tema neutro (claro y oscuro) inspirado en herramientas de bus profesionales.

Fondo neutro, un único color de selección y color fuerte solo cuando significa algo
(sube/baja, error, grabación). El tema puede seguir al sistema operativo.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

PALETTES: dict[str, dict[str, object]] = {
    "dark": {
        "BG": "#17181A", "SURFACE": "#1C1D20", "SURFACE_2": "#232427", "SURFACE_3": "#2C2D31",
        "ALT": "#1F2023", "BORDER": "#303135", "TEXT": "#D6D6D6", "MUTED": "#8E8F93", "FAINT": "#5E6064",
        "ACCENT": "#7FA7D9", "ACCENT_SOFT": "#2A3442", "OK": "#6DBF73", "WARN": "#D9A441", "DANGER": "#D9594C",
        "UP": "#7FB3E6", "DOWN": "#E59A6B", "EXT": "#B7A6D6", "ON": "#F2F2F2",
        "HEAT": ("#232427", "#33302A", "#6E5A30", "#B98A35", "#C9573F"),
        "PLOT": ("#7FA7D9", "#D9A441", "#6DBF73", "#D9594C", "#A88BD1",
                 "#5FB8B3", "#C77FA6", "#B5B867", "#8C9BB0", "#E08E5A"),
    },
    "light": {
        "BG": "#EFEFEF", "SURFACE": "#FFFFFF", "SURFACE_2": "#F2F2F2", "SURFACE_3": "#E2E2E2",
        "ALT": "#F7F7F7", "BORDER": "#CFCFCF", "TEXT": "#1F1F1F", "MUTED": "#5F5F5F", "FAINT": "#A0A0A0",
        "ACCENT": "#2F6DB5", "ACCENT_SOFT": "#CCDDF2", "OK": "#2E7D32", "WARN": "#A86A00", "DANGER": "#C0392B",
        "UP": "#1E63B5", "DOWN": "#B8501C", "EXT": "#5E4A92", "ON": "#000000",
        "HEAT": ("#F2F2F2", "#F2E7CC", "#E6C783", "#D99A3A", "#C65A3A"),
        "PLOT": ("#1F5FAD", "#B7791F", "#2E7D32", "#C0392B", "#6B4FA0",
                 "#1F8A85", "#A8437A", "#7C7F1E", "#4F5D73", "#C2551F"),
    },
}


class C:
    """Paleta activa (se rellena con `set_palette`)."""

    BG = SURFACE = SURFACE_2 = SURFACE_3 = ALT = BORDER = ""
    TEXT = MUTED = FAINT = ACCENT = ACCENT_SOFT = OK = WARN = DANGER = UP = DOWN = EXT = ON = ""
    HEAT: tuple[str, ...] = ()
    PLOT: tuple[str, ...] = ()
    NAME = "dark"


def set_palette(name: str) -> None:
    for key, value in PALETTES[name].items():
        setattr(C, key, value)
    C.NAME = name


set_palette("dark")


def resolve_mode(mode: str) -> str:
    """'system' → 'light' | 'dark' según el sistema operativo (Qt ≥ 6.5)."""
    if mode in PALETTES:
        return mode
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        return "light" if scheme == Qt.ColorScheme.Light else "dark"
    except AttributeError:
        return "dark"


def heat_color(value: float) -> QColor:
    """Rampa de un solo tono: gris (nunca cambia) → ámbar → rojo (cambia siempre)."""
    stops = [(p, QColor(c)) for p, c in zip((0.0, 0.15, 0.45, 0.75, 1.0), C.HEAT)]
    value = max(0.0, min(1.0, value))
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if value <= p1:
            t = (value - p0) / (p1 - p0) if p1 > p0 else 0
            return QColor(
                int(c0.red() + (c1.red() - c0.red()) * t),
                int(c0.green() + (c1.green() - c0.green()) * t),
                int(c0.blue() + (c1.blue() - c0.blue()) * t),
            )
    return stops[-1][1]


def mono_font(size: int = 9) -> QFont:
    families = set(QFontDatabase.families())
    for name in ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "Menlo"):
        if name in families:
            font = QFont(name, size)
            break
    else:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def build_qss() -> str:
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {C.BG}; color: {C.TEXT}; font-size: 9pt; }}
QMainWindow::separator {{ background: {C.BORDER}; width: 1px; height: 1px; }}
QToolTip {{ background: {C.SURFACE}; color: {C.TEXT}; border: 1px solid {C.BORDER}; padding: 3px 5px; }}

QMenuBar {{ background: {C.BG}; padding: 1px 2px; }}
QMenuBar::item {{ padding: 3px 8px; background: transparent; }}
QMenuBar::item:selected {{ background: {C.SURFACE_3}; }}
QMenu {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; padding: 3px 0; }}
QMenu::item {{ padding: 4px 24px 4px 10px; }}
QMenu::item:selected {{ background: {C.ACCENT_SOFT}; color: {C.TEXT}; }}
QMenu::item:disabled {{ color: {C.FAINT}; }}
QMenu::separator {{ height: 1px; background: {C.BORDER}; margin: 3px 0; }}
QMenu::indicator {{ width: 11px; height: 11px; margin-left: 4px; }}

QToolBar {{ background: {C.BG}; border: none; border-top: 1px solid {C.BORDER}; border-bottom: 1px solid {C.BORDER}; padding: 2px 6px; spacing: 1px; }}
QToolBar::separator {{ background: {C.BORDER}; width: 1px; margin: 4px 6px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 2px; padding: 3px 5px; }}
QToolButton:hover {{ background: {C.SURFACE_3}; }}
QToolButton:pressed, QToolButton:checked {{ background: {C.ACCENT_SOFT}; border-color: {C.BORDER}; }}
QToolButton:disabled {{ color: {C.FAINT}; }}

QPushButton {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 2px; padding: 3px 12px; }}
QPushButton:hover {{ border-color: {C.FAINT}; }}
QPushButton:pressed {{ background: {C.SURFACE_3}; }}
QPushButton:disabled {{ color: {C.FAINT}; }}
QPushButton:default {{ border-color: {C.ACCENT}; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {C.SURFACE}; border: 1px solid {C.BORDER}; border-radius: 2px; padding: 2px 6px; min-height: 18px;
    selection-background-color: {C.ACCENT_SOFT}; selection-color: {C.TEXT};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {C.ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 16px; }}
QComboBox QAbstractItemView {{ background: {C.SURFACE}; border: 1px solid {C.BORDER}; selection-background-color: {C.ACCENT_SOFT}; selection-color: {C.TEXT}; }}
QCheckBox, QRadioButton {{ spacing: 5px; background: transparent; }}
QCheckBox::indicator {{ width: 11px; height: 11px; border-radius: 1px; border: 1px solid {C.FAINT}; background: {C.SURFACE}; }}
QCheckBox::indicator:checked {{ background: {C.ACCENT}; border-color: {C.ACCENT}; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ background: {C.BG}; }}
QTabBar::tab {{ background: transparent; color: {C.MUTED}; padding: 4px 12px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {C.TEXT}; border-bottom-color: {C.ACCENT}; }}
QTabBar::tab:hover {{ color: {C.TEXT}; }}

QTableView, QTreeView, QListView {{
    background: {C.SURFACE}; alternate-background-color: {C.ALT}; border: none;
    gridline-color: {C.BORDER}; selection-background-color: {C.ACCENT_SOFT}; selection-color: {C.TEXT};
}}
QHeaderView {{ background: {C.SURFACE_2}; }}
QHeaderView::section {{
    background: {C.SURFACE_2}; color: {C.MUTED}; border: none; border-bottom: 1px solid {C.BORDER};
    border-right: 1px solid {C.BORDER}; padding: 2px 6px; font-weight: normal;
}}
QTableCornerButton::section {{ background: {C.SURFACE_2}; border: none; }}

QScrollBar:vertical {{ background: {C.SURFACE}; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: {C.SURFACE}; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {C.SURFACE_3}; min-height: 20px; min-width: 20px; margin: 2px; }}
QScrollBar::handle:hover {{ background: {C.FAINT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: {C.BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}

QDockWidget {{ color: {C.MUTED}; }}
QDockWidget::title {{ background: {C.SURFACE_2}; padding: 3px 8px; border-top: 1px solid {C.BORDER}; border-bottom: 1px solid {C.BORDER}; }}

QStatusBar {{ background: {C.SURFACE_2}; border-top: 1px solid {C.BORDER}; color: {C.MUTED}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ background: transparent; color: {C.MUTED}; padding: 0 6px; }}
QStatusBar QLabel#seg {{ border-left: 1px solid {C.BORDER}; padding: 0 10px; }}
QFrame#footer {{ background: {C.SURFACE_2}; border-top: 1px solid {C.BORDER}; }}
QFrame#footer QLabel, QFrame#footer QCheckBox {{ background: transparent; }}
QFrame#panelHeader {{ background: {C.SURFACE_2}; border-bottom: 1px solid {C.BORDER}; }}
QFrame#panelHeader QLabel, QFrame#panelHeader QCheckBox {{ background: transparent; }}

QLabel#h1 {{ font-size: 12pt; background: transparent; }}
QLabel#muted, QLabel#sectionTitle, QLabel#meta {{ color: {C.MUTED}; background: transparent; }}
QLabel#refBanner {{ background: {C.ACCENT_SOFT}; color: {C.TEXT}; padding: 2px 8px; border-bottom: 1px solid {C.BORDER}; }}
QDialog {{ background: {C.BG}; }}
QGroupBox {{ border: 1px solid {C.BORDER}; margin-top: 10px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 3px; color: {C.MUTED}; }}
"""


def apply_theme(app: QApplication, mode: str = "system") -> str:
    """Aplica la paleta (system/light/dark) y devuelve el nombre resuelto."""
    name = resolve_mode(mode)
    set_palette(name)
    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: C.BG,
        QPalette.ColorRole.WindowText: C.TEXT,
        QPalette.ColorRole.Base: C.SURFACE,
        QPalette.ColorRole.AlternateBase: C.ALT,
        QPalette.ColorRole.Text: C.TEXT,
        QPalette.ColorRole.Button: C.SURFACE_2,
        QPalette.ColorRole.ButtonText: C.TEXT,
        QPalette.ColorRole.Highlight: C.ACCENT_SOFT,
        QPalette.ColorRole.HighlightedText: C.TEXT,
        QPalette.ColorRole.ToolTipBase: C.SURFACE,
        QPalette.ColorRole.ToolTipText: C.TEXT,
        QPalette.ColorRole.PlaceholderText: C.FAINT,
        QPalette.ColorRole.Link: C.ACCENT,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(C.FAINT))
    app.setPalette(pal)
    font = app.font()
    for family in ("Segoe UI", "Ubuntu", "Helvetica Neue"):
        if family in QFontDatabase.families():
            font.setFamily(family)
            break
    font.setPointSizeF(9)
    app.setFont(font)
    app.setStyleSheet(build_qss())
    return name


# ------------------------------------------------------------------------ iconos
# Trazos propios de 24×24 (estilo línea), coloreados en tiempo de ejecución.
_ICONS = {
    "plug": '<path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5"/>',
    "unplug": '<path d="M6 7h12v4a6 6 0 0 1-12 0zM12 17v5M3 3l18 18"/>',
    "play": '<path d="M7 4l13 8-13 8z"/>',
    "pause": '<path d="M8 4v16M16 4v16"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "folder": '<path d="M3 6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
    "record": '<circle cx="12" cy="12" r="7"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1"/>',
    "database": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "send": '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-5-5"/>',
    "export": '<path d="M12 3v12M7 8l5-5 5 5M5 15v5h14v-5"/>',
    "chart": '<path d="M3 3v18h18M7 15l4-5 4 3 5-7"/>',
    "more": '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    "notch": '<path d="M3 12h4l2-6 3 12 2-6h7"/><path d="M4 4l16 16"/>',
    "unnotch": '<path d="M3 12h4l2-6 3 12 2-6h7"/>',
    "stats": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "cursor": '<path d="M8 3v18M16 3v18M8 12h8"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
}


def icon(name: str, color: str | None = None, size: int = 18) -> QIcon:
    color = color or C.MUTED
    body = _ICONS[name]
    fill = color if name in ("record", "play") else "none"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="{fill}" stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for scale in (1, 2):
        pix = QPixmap(size * scale, size * scale)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        renderer.render(painter)
        painter.end()
        pix.setDevicePixelRatio(scale)
        result.addPixmap(pix)
    return result


def app_icon() -> QIcon:
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
      <rect x="2" y="2" width="60" height="60" rx="14" fill="{C.SURFACE_3}"/>
      <path d="M10 40h8l5-16 6 24 6-30 5 22h14" fill="none" stroke="{C.ACCENT}" stroke-width="5"
            stroke-linecap="round" stroke-linejoin="round"/>
    </svg>"""
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for size in (16, 32, 64, 256):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        renderer.render(painter)
        painter.end()
        result.addPixmap(pix)
    return result

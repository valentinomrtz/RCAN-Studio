"""Punto de entrada: `python -m reversecan` o `reversecan`."""

from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow
    from .ui.theme import app_icon, apply_theme

    QApplication.setOrganizationName("ReverseCanEngineering")
    QApplication.setApplicationName("ReverseCAN Studio")
    app = QApplication(sys.argv)
    from PySide6.QtCore import QSettings

    apply_theme(app, str(QSettings().value("ui/theme", "system")))
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.show()

    def follow_os(*_args) -> None:  # Qt ≥ 6.5: cambia con el tema del sistema si está en "sistema"
        if str(QSettings().value("ui/theme", "system")) == "system":
            apply_theme(app, "system")
            window.retheme()

    hints = app.styleHints()
    if hasattr(hints, "colorSchemeChanged"):
        hints.colorSchemeChanged.connect(follow_os)
    if "--demo" in sys.argv:  # simulador + DBC de ejemplo
        window.load_demo_dbc()
        window.quick_simulator()
    elif "--sim" in sys.argv:  # simulador sin DBC (como un coche desconocido)
        window.quick_simulator()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

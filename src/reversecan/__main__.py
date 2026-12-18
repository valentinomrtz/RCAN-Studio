"""Punto de entrada: `python -m reversecan` o `reversecan`."""

from __future__ import annotations

import sys


def _windows_app_id() -> None:
    """En Windows, agrupa la ventana en la barra de tareas con su propio icono (no el de Python)."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RCAN.Studio")
        except (AttributeError, OSError):
            pass


def _project_argument() -> str | None:
    """Ruta de un proyecto pasado al abrir un fichero .rcproj con doble clic."""
    for arg in sys.argv[1:]:
        if arg.lower().endswith(".rcproj"):
            return arg
    return None


def _migrate_settings() -> None:
    """Hasta la 0.4.0 la aplicación se llamaba «ReverseCAN Studio»: copia sus ajustes (notas, tema, guía…)."""
    from PySide6.QtCore import QSettings

    new = QSettings()
    if new.allKeys():
        return
    old = QSettings("ReverseCanEngineering", "ReverseCAN Studio")
    for key in old.allKeys():
        new.setValue(key, old.value(key))
    new.sync()


def main() -> int:
    _windows_app_id()
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import MainWindow
    from .ui.theme import app_icon, apply_theme
    from .ui.tour import tour_seen

    QApplication.setOrganizationName("RCAN")
    QApplication.setApplicationName("RCAN Studio")
    app = QApplication(sys.argv)
    from PySide6.QtCore import QSettings, QTimer

    _migrate_settings()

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
    project = _project_argument()
    if project:
        QTimer.singleShot(0, lambda: window.open_project(project))
    if "--tour" in sys.argv or (not tour_seen() and not project):  # la primera vez se abre sola la guía paso a paso
        QTimer.singleShot(600, window.start_tour)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

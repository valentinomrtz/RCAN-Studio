"""Punto de entrada del ejecutable empaquetado (PyInstaller necesita un script, no un módulo)."""

import sys

from reversecan.__main__ import main

if __name__ == "__main__":
    sys.exit(main())

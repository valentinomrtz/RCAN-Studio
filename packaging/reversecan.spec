# -*- mode: python ; coding: utf-8 -*-
# Especificación de PyInstaller para ReverseCAN Studio.
# Uso: pyinstaller packaging/reversecan.spec --noconfirm   (o scripts/build.ps1, que hace todo)
#
# Modo «carpeta» (onedir): arranca en ~1 s. Un único .exe (onefile) tendría que descomprimir
# Qt en cada arranque (5-10 s) y lo marcan más a menudo los antivirus.

import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/reversecan/__init__.py").read_text()).group(1)
VERSION_TUPLE = tuple(int(x) for x in (VERSION.split(".") + ["0", "0", "0"])[:4])

# python-can carga las interfaces (pcan, kvaser, vector, slcan…) por nombre en tiempo de ejecución,
# y cantools elige el parser según la extensión: PyInstaller no las ve al analizar los imports.
hidden = collect_submodules("can.interfaces") + collect_submodules("cantools.database") + collect_submodules("reversecan")
datas = [(str(ROOT / "examples" / "demo_vehicle.dbc"), "examples"), (str(ROOT / "packaging" / "reversecan.ico"), ".")]
datas += [(str(ROOT / "src" / "reversecan" / "data" / "opendbc.zip"), "reversecan/data")]  # catálogo opendbc (MIT)
datas += collect_data_files("can") + collect_data_files("cantools")

# Módulos de Qt y librerías que la aplicación no usa: reducen el tamaño a menos de la mitad.
EXCLUDES = [
    "tkinter", "matplotlib", "IPython", "pytest", "pytestqt", "PyInstaller", "pandas", "lxml", "scipy", "jinja2",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQuickWidgets", "PySide6.QtQml", "PySide6.QtQuickControls2",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtBluetooth",
    "PySide6.QtPositioning", "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtSerialBus", "PySide6.QtNfc",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSql", "PySide6.QtTextToSpeech", "PySide6.QtDesigner",
    "PySide6.QtHelp", "PySide6.QtSpatialAudio", "PySide6.QtHttpServer", "PySide6.QtWebSockets",
]

version_file = Path(workpath) / "version_info.txt"
version_file.parent.mkdir(parents=True, exist_ok=True)
version_file.write_text(f"""
VSVersionInfo(
  ffi=FixedFileInfo(filevers={VERSION_TUPLE}, prodvers={VERSION_TUPLE}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('0C0A04B0', [
      StringStruct('CompanyName', 'Valentino Martínez Linares'),
      StringStruct('FileDescription', 'ReverseCAN Studio'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'ReverseCAN Studio'),
      StringStruct('LegalCopyright', '© 2026 Valentino Martínez Linares'),
      StringStruct('OriginalFilename', 'ReverseCAN Studio.exe'),
      StringStruct('ProductName', 'ReverseCAN Studio'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [0x0C0A, 1200])])
  ]
)
""", encoding="utf-8")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hidden,
    excludes=EXCLUDES,
    noarchive=False,
)

def _keep(entry) -> bool:
    """Quita DLL de Qt que solo arrastran plugins no usados (QML, PDF, OpenGL por software) y
    traducciones de Qt de idiomas distintos de español e inglés."""
    name = entry[0].replace("\\", "/").lower()
    drop = ("opengl32sw.dll", "qt6quick", "qt6qml", "qt6pdf", "qpdf.dll", "qt6virtualkeyboard")
    if any(d in name for d in drop):
        return False
    if "/translations/" in name and not any(f"_{lang}." in name for lang in ("es", "en")):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ReverseCAN Studio",
    icon=str(ROOT / "packaging" / "reversecan.ico"),
    version=str(version_file),
    console=False,  # aplicación de ventana: sin consola negra detrás
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ReverseCAN Studio", upx=False)

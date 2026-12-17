<div align="center">

# ReverseCAN Studio

**Captura, análisis e ingeniería inversa del bus CAN.**

Herramienta de escritorio para identificar qué tramas y bits corresponden a cada función
de un vehículo o máquina, deducir las señales y exportarlas a DBC. Funciona con cualquier
sniffer CAN genérico (PEAK, Kvaser, Vector, CANable…) y no depende de software de terceros.

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Qt](https://img.shields.io/badge/UI-PySide6%20(Qt%206)-41CD52?logo=qt&logoColor=white)
![python-can](https://img.shields.io/badge/bus-python--can%204-555555)
![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-555555)

![ReverseCAN Studio, tema claro](docs/screenshot.png)

</div>

---

## Contenido

- [Características](#características)
- [Instalación](#instalación)
- [Uso rápido](#uso-rápido)
- [Flujo de ingeniería inversa](#flujo-de-ingeniería-inversa)
- [Hardware compatible](#hardware-compatible)
- [Formatos de fichero](#formatos-de-fichero)
- [Atajos de teclado](#atajos-de-teclado)
- [Arquitectura](#arquitectura)
- [Desarrollo](#desarrollo)
- [Seguridad y uso responsable](#seguridad-y-uso-responsable)
- [Referencias](#referencias)

## Características

### Análisis

| Función | Descripción | Inspirado en |
|---|---|---|
| **Vista por ID** | Una fila por identificador: longitud, datos, ciclo (medio, mín. y máx.), jitter, frecuencia y recuento. Los bytes que cambian se resaltan (azul sube, naranja baja) y se desvanecen. | PCAN-View, SavvyCAN |
| **Referencia (notch)** | `N` marca como ruido lo que ya cambia en reposo. A partir de ahí solo se resaltan los bits **nuevos** y los IDs que aparecen. `Ctrl+Shift+N` oculta los demás. | SavvyCAN Sniffer |
| **Mapa de bits** | Frecuencia de cambio de cada bit en escala logarítmica, más hex, dec, cambios y valores únicos por byte. | Cabana |
| **Rol automático** | Detecta contadores (`CNT`), checksums (`CHK`: SUM8, XOR8, +ID, +DLC, complemento), constantes, flags y señales. | Cabana |
| **Inspector de datos** | Interpreta los bytes como `u8/i8/u16/i16/u32/i32/float32` en LE y BE. | Editores hex |
| **Estadísticas del bus** | Carga, tramas STD/EXT, de error y remotas con Actual · Mín · Máx · Media. | Vector CAN Statistics, PCAN Bus Load |

### Señales y DBC

| Función | Descripción | Inspirado en |
|---|---|---|
| **Crear señales arrastrando** | Se selecciona un rango de bits sobre el mapa y se elige Intel o Motorola, signo, factor, offset y unidad, con vista previa del valor. | Cabana |
| **Superposición** | Las señales del DBC se dibujan sobre el mapa de bits. | Cabana |
| **DBC opcional** | Carga DBC, KCD, SYM o ARXML. Guarda en DBC (`Ctrl+S`). Sin DBC, todo el análisis funciona igual. | cantools |

### Visualización y registro

| Función | Descripción | Inspirado en |
|---|---|---|
| **Gráfica en vivo** | Bytes y señales con cursor de lectura, **cursores Δ** (Δt y Δvalor), normalización y ventana temporal. | Vector Graphics |
| **Traza** | Resolución de µs, Δt por ID, Rx/Tx, varios formatos de tiempo y referencia `*REF*`. | Wireshark, Vector Trace |
| **Grabar y exportar** | `.asc`, `.blf`, `.log` (candump), `.csv`, `.trc`. | — |
| **Reproducir logs** | En pantalla, en tiempo real, 2×, 10× o a máxima velocidad. | — |
| **Streamer** | Reinyecta una grabación en el bus con su temporización original: una vez, N veces o en bucle, con retardo, velocidad y filtro «solo Tx». Exige conexión con transmisión y confirmación. | AiM CANKey (CAN Streamer) |
| **Grabación de sesiones** | Metadatos (vehículo, proyecto, comentario, interfaz, bitrate, errores) en un `<fichero>.json` junto a la captura; parada automática por tiempo o nº de tramas. | AiM Sniffer, RaceStudio |
| **Auto Baud** | Detecta la velocidad del bus probando 500k/250k/125k/1M en modo escucha. | AiM CANKey |
| **Transmitir** | Envío único o periódico, bloqueado en modo solo lectura. | PCAN-View, BUSMASTER |
| **Tema neutro** | Claro u oscuro, o según el sistema (Ver › Tema). | — |

<details>
<summary><b>Tema oscuro</b></summary>

![ReverseCAN Studio, tema oscuro](docs/screenshot-dark.png)

</details>

## Instalación

Requisitos: **Python 3.10+**. Para hardware real, también el driver del fabricante
(PEAK PCAN-Basic, Kvaser CANlib, Vector XL Driver…).

**Windows (PowerShell)**

```powershell
git clone https://github.com/valentinomrtz/ReverseCanEngineering.git
cd ReverseCanEngineering
.\scripts\setup.ps1
```

**Linux / macOS**

```bash
git clone https://github.com/valentinomrtz/ReverseCanEngineering.git
cd ReverseCanEngineering
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Uso rápido

```powershell
.\scripts\run.ps1 -Sim     # simulador, sin DBC (como un vehículo desconocido)
.\scripts\run.ps1 -Demo    # simulador + DBC de ejemplo
.\scripts\run.ps1          # arranque normal
```

En cualquier plataforma: `python -m reversecan [--sim | --demo]`.

El simulador genera el tráfico de un vehículo a 500 kbit/s: dirección, motor, velocidad,
freno, carrocería, un ID J1939 extendido y un heartbeat. Incluye contadores, checksums y
señales big/little endian para practicar. La solución está en
[`examples/demo_vehicle.dbc`](examples/demo_vehicle.dbc), con un byte sin documentar a propósito.

## Flujo de ingeniería inversa

```text
 reposo ──► N (referencia) ──► acción física ──► IDs nuevos resaltados
                                                        │
       Ctrl+S ◄── crear señal ◄── graficar y medir ◄── mapa de bits + rol
```

1. **Conectar** (`Ctrl+K`) en modo solo lectura y esperar unos segundos con el vehículo en reposo.
2. Pulsar **`N`**. Todo lo que cambia en reposo (contadores, checksums, ruido) queda descartado.
3. Provocar **una sola** acción: frenar, girar, abrir una puerta…
4. Los IDs con bits nuevos aparecen en **azul y negrita**. `Ctrl+Shift+N` deja solo esos.
5. En el mapa de bits, los bits nuevos están **enmarcados**. La columna *rol* ayuda a descartar `CNT` y `CHK`.
6. **Graficar** los bytes candidatos (clic) y medir con los **cursores Δ**.
7. **Arrastrar** sobre los bits, ajustar orden de bytes, factor y unidad, y comprobar el valor.
8. Guardar el DBC con **`Ctrl+S`**.

## Hardware compatible

Cualquier interfaz soportada por [python-can](https://python-can.readthedocs.io/):

| Interfaz | `interface` | Modo escucha (sin ACK) |
|---|---|:---:|
| PEAK PCAN-USB / FD | `pcan` | ✔ |
| Kvaser | `kvaser` | ✔ |
| Vector (VN16xx, CANcase…) | `vector` | ✔ |
| CANable / USBtin / SLCAN | `slcan` | ✔ |
| candleLight / gs_usb | `gs_usb` | solo bloqueo de TX |
| IXXAT | `ixxat` | solo bloqueo de TX |
| SocketCAN (Linux) | `socketcan` | solo bloqueo de TX |

## Formatos de fichero

| Formato | Leer | Escribir |
|---|:---:|:---:|
| Vector ASC / BLF, candump `.log`, PEAK `.trc`, CSV python-can | ✔ | ✔ |
| **AiM Sniffer CSV** (`Ts[ms],Ts[us],CAN id[hex],…,D7`) | ✔ | ✔ (Exportar traza) |
| **AiM `.xcz` / `.xck`** | provisional¹ | — |
| ASAM MDF4 `.mf4` | ✔ con `pip install -e ".[mf4]"` | — |

¹ `.xcz` es un `.xck` comprimido con zlib (se admite truncado). El contenido binario de `.xck` aún
no está validado con una grabación real: el parser está marcado como **hipótesis** en el código y
se ajustará con la primera muestra. La compatibilidad con AiM es solo de **formatos de fichero**;
no se usa ni se necesita su hardware ni su software.

## Atajos de teclado

| Acción | Atajo | Acción | Atajo |
|---|---|---|---|
| Conectar | `Ctrl+K` | Fijar / quitar referencia | `N` / `Shift+N` |
| Desconectar | `Ctrl+Shift+K` | Solo IDs con cambios nuevos | `Ctrl+Shift+N` |
| Pausar vista | `Espacio` | Estadísticas del bus | `Ctrl+B` |
| Limpiar | `Ctrl+L` | Panel de transmisión | `Ctrl+T` |
| Abrir log | `Ctrl+O` | Filtrar IDs | `Ctrl+F` |
| Streamer | `Ctrl+Shift+T` | | |
| Cargar / guardar DBC | `Ctrl+D` / `Ctrl+S` | Mensajes / Traza | `Ctrl+1` / `Ctrl+2` |
| Grabar | `Ctrl+R` | Guía rápida | `F1` |

**Sintaxis del filtro:** `c4, 1a0` muestra esos IDs, `-25` excluye uno y `engine` busca por nombre del DBC.

## Arquitectura

```text
src/reversecan/
├── core/                 Lógica sin dependencias de Qt (100 % testeable)
│   ├── frame.py          CanFrame inmutable y utilidades hex
│   ├── store.py          Estadísticas por ID, cambios por byte y bit, referencia, jitter
│   ├── analysis.py       Contadores, checksums, rol de bytes, inspector de datos
│   ├── dbc.py            Decodificación, creación de señales y exportación DBC
│   ├── sources.py        Simulador, hardware (python-can), logs, grabación con metadatos
│   ├── streamer.py       Reinyección de grabaciones con la temporización original
│   ├── autobaud.py       Detección de bitrate en modo escucha
│   ├── aim_formats.py    Formatos AiM: CSV Sniffer, .xcz/.xck, .mf4
│   └── simulator.py      Vehículo simulado
└── ui/                   PySide6 + pyqtgraph
    ├── main_window.py    Ventana, menús, bucle de refresco
    ├── models.py         Modelos de tabla (vista por ID y traza)
    ├── inspector.py      Mapa de bits, rol, señales, inspector de datos
    ├── plot.py           Gráfica con cursores
    ├── stats.py          Estadísticas del bus
    ├── streamer_panel.py Panel del Streamer
    ├── dialogs.py        Conexión, transmisión, nueva señal
    └── theme.py          Paletas neutras claro/oscuro e iconos
```

Cada fuente lee en su propio hilo y deposita las tramas en una cola. La interfaz las recoge en
lotes cada 50 ms, así se mantiene fluida aunque el bus vaya a miles de tramas por segundo.

## Desarrollo

```bash
pip install -e ".[dev]"
pytest -q           # tests del núcleo
ruff check src      # lint
```

## Seguridad y uso responsable

> [!WARNING]
> Inyectar tramas en el bus de un vehículo real puede activar actuadores o desactivar sistemas
> de seguridad. Conecta en **modo solo lectura** (opción por defecto). La transmisión y el
> **Streamer** solo se habilitan si desactivas expresamente ese modo, y el Streamer pide
> confirmación antes de empezar. Haz las pruebas de
> transmisión en un banco o con el vehículo inmovilizado, y solo en equipos propios o con
> autorización expresa.

## Referencias

- [SavvyCAN](https://www.savvycan.com/docs/): Sniffer con notch, Range State, comparación de capturas
- [Cabana (comma.ai)](https://github.com/commaai/openpilot/wiki/Cabana): mapa de bits y edición de señales
- Vector CANalyzer / CANoe: estadísticas del bus, ventanas de traza y gráficas con cursores
- [PEAK PCAN-View](https://www.peak-system.com/PCAN-View.242.0.html): listas de recepción y transmisión, carga del bus
- [Wireshark](https://www.wireshark.org/docs/wsug_html_chunked/ChWorkTimeFormatsSection.html): referencias y formatos de tiempo
- Librerías: [python-can](https://github.com/hardbyte/python-can), [cantools](https://github.com/cantools/cantools), [pyqtgraph](https://www.pyqtgraph.org/), [PySide6](https://doc.qt.io/qtforpython-6/)

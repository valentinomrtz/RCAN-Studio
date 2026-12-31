<div align="center">

# RCAN Studio

**Captura, análisis e ingeniería inversa del bus CAN.**

Herramienta de escritorio para identificar qué tramas y bits corresponden a cada función
de un vehículo o máquina, deducir las señales y exportarlas a DBC. Funciona con cualquier
sniffer CAN genérico (PEAK, Kvaser, Vector, CANable…) y no depende de software de terceros.

![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![Qt](https://img.shields.io/badge/UI-PySide6%20(Qt%206)-41CD52?logo=qt&logoColor=white)
![python-can](https://img.shields.io/badge/bus-python--can%204-555555)
![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-555555)

![RCAN Studio, tema claro](docs/screenshot.png)

</div>

---

## Contenido

- [Características](#características)
- [Novedades](CHANGELOG.md)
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

### Descubrimiento asistido

| Función | Descripción | Inspirado en |
|---|---|---|
| **Asignar funciones** | Como configurar un mando: eliges «Freno», pulsas *Empezar*, pisas y sueltas. La aplicación mide el reposo, detecta qué bit o byte cambia al accionar **y vuelve al soltar**, avisa con un sonido y crea la señal en el DBC con un clic. Descarta intermitentes, contadores y derivas lentas (RPM, temperatura). `Ctrl+Shift+A`. | Configuración de mandos, *learn mode* de dataloggers |
| **Buscador de señales** | Tres búsquedas en un panel (`Ctrl+G`): **Estado A/B** ordena los bits y bytes que mejor separan dos momentos; **Por valor** busca un valor conocido (p. ej. 87 km/h) y se refina en sucesivas lecturas; **Correlación** compara cada campo con una señal ya graficada. | SavvyCAN *Range State*, Cabana |
| **Comparar capturas** | Diferencias entre dos grabaciones: IDs que solo aparecen en una, cambios de ciclo y bytes cuyo rango de valores difiere. Informe copiable (`Ctrl+Shift+C`). | SavvyCAN *File Comparator* |
| **Diagnóstico** | Si grabas con un lector OBD-II o una herramienta de taller conectada, reensambla ISO-TP y traduce UDS (servicios, DID, sesiones, respuestas negativas) y OBD-II (PID con sus fórmulas, DTC, VIN y fabricante). Solo escucha. Las magnitudes OBD-II pasan a ser referencias para «Identificar con referencia» (`Ctrl+Shift+U`). | ISO 15765-2, ISO 14229, SAE J1979, DP-Reverser |
| **Fórmula de DID** | En el diálogo de diagnóstico, anotas lo que mostraba la herramienta de taller para un DID del fabricante (UDS 0x22) y, con 3 valores distintos, la app deduce la fórmula (`0.1·(256·A + B) − 40`). Desde ahí el DID se traduce solo, sirve de referencia física y se guarda en el proyecto. | DP-Reverser (versión ligera) |
| **Mapa de ECUs** | Agrupa los IDs periódicos por la ECU que los envía, por la deriva del oscilador de cada unidad (ppm). En el Civic de comma2k19 separa ABS (VSA), dirección (EPS), motor… sin DBC. Anota «ECU n» en las notas (`Ctrl+Shift+E`). | CIDS, CANvas |
| **Reconocer vehículo** | Compara la captura con los 86 DBC de opendbc que trae la aplicación (Toyota, Honda, Hyundai, VW, Ford, GM, Tesla…): qué IDs define cada uno, si sus señales explican los bits que cambian y si sus contadores avanzan. Dice la marca y el DBC más probable, con sus alternativas cercanas, y lo carga con un clic. Reconoce el RAV4 y el Civic de comma2k19 con 10 s de tráfico (`Ctrl+Shift+V`). | Fingerprinting de openpilot |
| **Proponer DBC** | Sin DBC del coche: propone las señales de cada ID a partir del tráfico (dónde empieza y acaba cada una, orden Intel/Motorola, signo, contadores y checksums), con un indicador de fiabilidad. Un clic las pasa al DBC. Medido con datos reales en `bench/`: 73 % de señales exactas en un Toyota RAV4 y 89 % en un Honda Civic (`Ctrl+Shift+D`). | CAN-D (Verma et al., IEEE TVT 2021) |
| **Identificar con referencia** | ¿Cuál es la velocidad? Cargas un CSV con una magnitud medida por otro medio (GPS del móvil, lector OBD-II, otro registrador) o eliges una curva, y la aplicación ordena las señales del bus por parecido, estima el desfase entre relojes y calcula factor y offset (redondeados a valores típicos de DBC: 0,01, 1/256…). Un clic crea la señal ya escalada (`Ctrl+Shift+R`). | LibreCAN, CAN-D (paso 4) |
| **Notas por ID** | `F2` anota un ID («ABS», «puerta»). La nota aparece en la lista, en la traza y en el inspector, sin necesidad de DBC. | Wireshark *packet comments* |
| **Marcadores de evento** | `M` deja una marca con etiqueta en la gráfica («freno», «gira izq.») y la guarda con la grabación. | Vector *Markers* |

### Señales y DBC

| Función | Descripción | Inspirado en |
|---|---|---|
| **Crear señales arrastrando** | Se selecciona un rango de bits sobre el mapa y se elige Intel o Motorola, signo, factor, offset y unidad, con vista previa del valor. | Cabana |
| **Superposición** | Las señales del DBC se dibujan sobre el mapa de bits. | Cabana |
| **DBC opcional** | Carga DBC, KCD, SYM o ARXML. Guarda en DBC (`Ctrl+S`). Sin DBC, todo el análisis funciona igual. | cantools |
| **Exportar señales decodificadas** | CSV en formato largo (una fila por valor) o ancho (una columna por señal, con el último valor conocido), listo para Excel o pandas. | Vector *Export*, asammdf |
| **Proyectos** | Un fichero `.rcproj` guarda DBC, notas, filtro, señales graficadas, fuente y grabaciones de la sesión, con rutas relativas (`Ctrl+Shift+S` / `Ctrl+Shift+O`). | Proyectos de SavvyCAN y Vector |

### Visualización y registro

| Función | Descripción | Inspirado en |
|---|---|---|
| **Gráfica en vivo** | Bytes y señales con cursor de lectura, **cursores Δ** (Δt y Δvalor), normalización y ventana temporal. | Vector Graphics |
| **Traza** | Resolución de µs, Δt por ID, Rx/Tx, varios formatos de tiempo y referencia `*REF*`. Búsqueda por patrón: `2C1 ?? 1?` (`??` cualquier byte, `?` cualquier nibble, `*` cualquier ID), con `F3` / `Shift+F3`. | Wireshark, Vector Trace |
| **Grabar y exportar** | `.asc`, `.blf`, `.log` (candump), `.csv`, `.trc`. | — |
| **Reproducir logs** | En pantalla, en tiempo real, 2×, 10× o a máxima velocidad. | — |
| **Streamer** | Reinyecta una grabación en el bus con su temporización original: una vez, N veces o en bucle, con retardo, velocidad y filtro «solo Tx». Exige conexión con transmisión y confirmación. | AiM CANKey (CAN Streamer) |
| **Grabación de sesiones** | Metadatos (vehículo, proyecto, comentario, interfaz, bitrate, errores) en un `<fichero>.json` junto a la captura; parada automática por tiempo o nº de tramas. | AiM Sniffer, RaceStudio |
| **Auto Baud** | Detecta la velocidad del bus probando 500k/250k/125k/1M en modo escucha. | AiM CANKey |
| **Transmitir** | Envío único o periódico, bloqueado en modo solo lectura. | PCAN-View, BUSMASTER |
| **Guía paso a paso** | Se abre sola la primera vez: resalta cada zona de la ventana, explica qué hacer y detecta cuándo lo has hecho (o lo hace por ti). Siempre disponible en Ayuda › Guía paso a paso. | Recorridos de bienvenida tipo *onboarding* |
| **Tema neutro** | Claro u oscuro, o según el sistema (Ver › Tema). | — |

<details>
<summary><b>Tema oscuro</b></summary>

![RCAN Studio, tema oscuro](docs/screenshot-dark.png)

</details>

## Instalación

**Windows, como aplicación:** descarga `RCAN-Studio-<versión>-Setup.exe` de
[Releases](https://github.com/valentinomrtz/RCAN-Studio/releases) y ejecútalo. No necesita
Python ni permisos de administrador. Crea accesos en el menú Inicio (normal y con simulador), asocia
los proyectos `.rcproj` y se desinstala desde *Configuración › Aplicaciones*.

**Generar el instalador tú mismo** (necesita [Inno Setup 6](https://jrsoftware.org/isinfo.php):
`winget install JRSoftware.InnoSetup`):

```powershell
.\scripts\build.ps1              # dist\RCAN-Studio-<versión>-Setup.exe
.\scripts\build.ps1 -NoInstaller # solo dist\RCAN Studio\ (versión portable, sin instalar)
```

**Desde el código fuente.** Requisitos: **Python 3.10+**. Para hardware real, también el driver del fabricante
(PEAK PCAN-Basic, Kvaser CANlib, Vector XL Driver…).

**Windows (PowerShell)**

```powershell
git clone https://github.com/valentinomrtz/RCAN-Studio.git
cd RCAN-Studio
.\scripts\setup.ps1
```

**Linux / macOS**

```bash
git clone https://github.com/valentinomrtz/RCAN-Studio.git
cd RCAN-Studio
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Uso rápido

```powershell
.\scripts\run.ps1 -Sim     # simulador, sin DBC (como un vehículo desconocido)
.\scripts\run.ps1 -Demo    # simulador + DBC de ejemplo
.\scripts\run.ps1          # arranque normal
```

En cualquier plataforma: `python -m reversecan [--sim | --demo] [--tour]`.

La primera vez se abre una **guía paso a paso** que recorre el flujo completo sobre la propia
ventana. Puedes repetirla en **Ayuda › Guía paso a paso** (`Shift+F1`) o con `--tour`.

El simulador genera el tráfico de un vehículo a 500 kbit/s: dirección, motor, velocidad,
freno, carrocería, un ID J1939 extendido y un heartbeat. Incluye contadores, checksums y
señales big/little endian para practicar. La solución está en
[`examples/demo_vehicle.dbc`](examples/demo_vehicle.dbc), con un byte sin documentar a propósito.

## Flujo de ingeniería inversa

**Atajo:** si sabes qué buscas, abre **Análisis › Asignar funciones** (`Ctrl+Shift+A`), elige la
función, pulsa *Empezar* con el vehículo quieto y acciónala y suéltala cuando se te pida. El flujo
manual de abajo sirve para todo lo demás.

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
| ELM327 (Bluetooth, USB, WiFi)² | `elm327` | ✔ en el chip original; sin garantía en clones |
| candleLight / gs_usb | `gs_usb` | solo bloqueo de TX |
| IXXAT | `ixxat` | solo bloqueo de TX |
| SocketCAN (Linux) | `socketcan` | solo bloqueo de TX |

² Driver propio, a 125, 250 o 500 kbit/s: escucha o, si se marca al conectar, lee OBD-II en directo (transmite peticiones). El enlace del ELM327 no da abasto con un bus
entero: sin filtro se pierden tramas, así que conviene indicar pocos IDs al conectar. Los tiempos son los
de llegada al PC, por lo que ciclos, jitter, carga del bus y mapa de ECUs no son fiables. Para saber si un
adaptador y un coche sirven: `python scripts/elm327_check.py COM9`.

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
| Guía paso a paso | `Shift+F1` | Asignar funciones | `Ctrl+Shift+A` |
| Buscador de señales | `Ctrl+G` | Comparar capturas | `Ctrl+Shift+C` |
| Nota del ID | `F2` | Marcador de evento | `M` |
| Proponer DBC | `Ctrl+Shift+D` | Identificar con referencia | `Ctrl+Shift+R` |
| Reconocer vehículo | `Ctrl+Shift+V` | Diagnóstico | `Ctrl+Shift+U` |
| Mapa de ECUs | `Ctrl+Shift+E` | | |
| Buscar en la traza | `Ctrl+Shift+F`, `F3` / `Shift+F3` | Guardar / abrir proyecto | `Ctrl+Shift+S` / `Ctrl+Shift+O` |

**Sintaxis del filtro:** `c4, 1a0` muestra esos IDs, `-25` excluye uno y `engine` busca por nombre del DBC.

## Arquitectura

```text
src/reversecan/
├── core/                 Lógica sin dependencias de Qt (100 % testeable)
│   ├── frame.py          CanFrame inmutable, utilidades hex, patrones de búsqueda de traza
│   ├── store.py          Estadísticas por ID, cambios por byte y bit, referencia, jitter
│   ├── analysis.py       Contadores, checksums, rol de bytes, inspector de datos
│   ├── dbc.py            Decodificación, creación de señales y exportación DBC
│   ├── sources.py        Simulador, hardware (python-can), logs, grabación con metadatos
│   ├── elm327.py         Adaptadores ELM327: escucha con AT MA, filtros y reanudación
│   ├── streamer.py       Reinyección de grabaciones con la temporización original
│   ├── autobaud.py       Detección de bitrate en modo escucha
│   ├── aim_formats.py    Formatos AiM: CSV Sniffer, .xcz/.xck, .mf4
│   ├── finder.py         Buscador: estados A/B, búsqueda por valor, correlación
│   ├── learn.py          Modo aprendizaje (reposo → acción → soltar → asignar)
│   ├── compare.py        Comparación de capturas
│   ├── autodbc.py        Propuesta automática de señales (CAN-D): estadística de bits, cortes, orden, signo
│   ├── meaning.py        Identificar una señal y su escala con una referencia externa (desfase, r, ajuste)
│   ├── vehicle_id.py     Reconocer el vehículo frente al catálogo opendbc (data/opendbc.zip)
│   ├── crc.py            Identificación de CRC-8 (cualquier polinomio, init, xorout y byte mágico)
│   ├── diag.py           ISO-TP, UDS y OBD-II pasivos (VIN, DTC, PID como series)
│   ├── j1939.py          Prioridad, PGN y direcciones de los IDs J1939
│   ├── did_formula.py    Fórmula de DID UDS a partir de valores anotados
│   ├── ecu_map.py        Mapa de ECUs por la deriva del reloj (periodo exacto por ID, agrupación)
│   ├── export.py         Exportación de señales decodificadas a CSV
│   ├── project.py        Ficheros de proyecto .rcproj y notas por ID
│   └── simulator.py      Vehículo simulado
├── ui/                   PySide6 + pyqtgraph
    ├── main_window.py    Ventana, menús, bucle de refresco
    ├── models.py         Modelos de tabla (vista por ID y traza)
    ├── inspector.py      Mapa de bits, rol, señales, inspector de datos
    ├── plot.py           Gráfica con cursores
    ├── stats.py          Estadísticas del bus
    ├── streamer_panel.py Panel del Streamer
    ├── tour.py           Guía paso a paso
    ├── learn_dialog.py   Asistente «Asignar funciones»
    ├── finder_panel.py   Panel del buscador de señales
    ├── compare_dialog.py Comparación de capturas
    ├── dialogs.py        Conexión, transmisión, nueva señal
    └── theme.py          Paletas neutras claro/oscuro e iconos
packaging/                Empaquetado para Windows
├── reversecan.spec       PyInstaller (modo carpeta, sin módulos de Qt que no se usan)
├── installer.iss         Inno Setup: instalador por usuario, accesos directos, asociación .rcproj
└── make_icon.py          Genera reversecan.ico (16-256 px) desde el logotipo
```

Cada fuente lee en su propio hilo y deposita las tramas en una cola. La interfaz las recoge en
lotes cada 50 ms, así se mantiene fluida aunque el bus vaya a miles de tramas por segundo.

## Desarrollo

```bash
pip install -e ".[dev]"
pytest -q           # tests rápidos (~30 s)
pytest -q -m slow   # pruebas largas: rendimiento y simulaciones de un minuto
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

### Patentes

«Proponer DBC» reimplementa, sin el clasificador aprendido, la heurística de delimitación de señales
de CAN-D (Verma et al., IEEE TVT 2021). UT-Battelle tiene patentes en EE. UU. sobre ese método:
**US 11,780,389 B2** («Controller area network decoder (CAN-D)») y su continuación **US 12,065,088 B2**
(«System for controller area network payload decoding»), esta última con reivindicaciones amplias. No
se ha encontrado familia europea (EP/WO). La licencia de este proyecto **no concede ninguna licencia
de patente**. El uso personal, docente o de investigación es el previsto. Antes de un uso comercial o
de distribuir dirigido a EE. UU., consulta a un abogado de patentes. Esto no es asesoramiento legal.

## Referencias

- [SavvyCAN](https://www.savvycan.com/docs/): Sniffer con notch, Range State, comparación de capturas
- [Cabana (comma.ai)](https://github.com/commaai/openpilot/wiki/Cabana): mapa de bits y edición de señales
- Vector CANalyzer / CANoe: estadísticas del bus, ventanas de traza y gráficas con cursores
- [PEAK PCAN-View](https://www.peak-system.com/PCAN-View.242.0.html): listas de recepción y transmisión, carga del bus
- [Wireshark](https://www.wireshark.org/docs/wsug_html_chunked/ChWorkTimeFormatsSection.html): referencias y formatos de tiempo
- [opendbc (comma.ai)](https://github.com/commaai/opendbc), licencia MIT: catálogo de DBC incluido en
  `src/reversecan/data/opendbc.zip` (con su licencia), generado con `scripts/build_opendbc_catalog.py`.
- M. Verma et al., «CAN-D: A Modular Four-Step Pipeline for Comprehensively Decoding Controller Area
  Network Data», IEEE TVT 70(10), 2021 ([texto abierto](https://www.osti.gov/biblio/1842591)): propuesta de DBC.
  Más fuentes y el banco de pruebas en [`docs/research.md`](docs/research.md) y [`bench/`](bench/README.md).
- Librerías: [python-can](https://github.com/hardbyte/python-can), [cantools](https://github.com/cantools/cantools), [pyqtgraph](https://www.pyqtgraph.org/), [PySide6](https://doc.qt.io/qtforpython-6/)

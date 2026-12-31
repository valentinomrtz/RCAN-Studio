# Registro de cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

## [0.4.2] — 2026-12-31

### Añadido
- **Adaptadores ELM327** (Bluetooth, USB o WiFi) como interfaz de solo escucha, con filtro por ID y aviso
  cuando el adaptador se satura. `scripts/elm327_check.py` comprueba en el coche si adaptador y toma OBD
  sirven, y guarda captura e informe. Probado con un clon v1.4 en un BMW F20.
- **OBD-II en directo** con ELM327: casilla al conectar (nunca se recuerda) que pregunta rpm, velocidad,
  temperaturas… y las muestra como señales. Transmite solo lecturas del modo 01.
- La conexión con un ELM327 no congela la ventana y se puede cancelar.

### Corregido
- **Conectar › Simulador o Reproducir log** abría la interfaz hardware con PySide6 6.12, porque el
  desplegable devolvía el tipo de fuente como texto.
- **Errores de bus en las grabaciones:** no constaban si se desconectaba antes de detener la grabación.
- **CAN FD en `.trc`:** ese formato no lo admite y las tramas se perdían sin avisar. Ahora la grabación se
  detiene con un mensaje.
- Un proyecto `.rcproj` dañado muestra un error claro en vez de no hacer nada.

## [0.4.1] — 2026-12-18

### Cambiado
- **Nuevo nombre: RCAN Studio** (antes ReverseCAN Studio). El instalador actualiza la instalación
  anterior en su sitio y borra los accesos directos viejos. Los ajustes y las notas se copian solos la
  primera vez. El paquete de Python sigue llamándose `reversecan`, y los proyectos `.rcproj` no cambian.

### Corregido
- **CRC-8 con byte mágico por contador:** con mensajes casi fijos, cualquier polinomio «encajaba»
  (visto en datos reales de VW como «poly 0x01»). Ahora se exige evidencia: al menos 32 combinaciones
  distintas de contador y datos. Validado con 3 capturas reales de VW Golf (commaCarSegments): de 59
  mensajes con CRC, 38 identificados como CRC-8/AUTOSAR (0x2F), con o sin byte mágico, y ninguno con
  un polinomio erróneo. Los demás no cambian lo suficiente en un minuto para poder afirmarlo.

## [0.4.0] — 2026-12-18

Esta versión se centra en **trabajar sin DBC**. La aplicación propone las señales de cada ID, deduce
su significado y su escala a partir de una referencia (GPS, OBD-II, un registro externo), reconoce el
coche contra el catálogo de opendbc, traduce el diagnóstico (UDS, OBD-II, J1939) y agrupa los IDs por
la ECU que los envía. Cada método se basa en publicaciones académicas (ver `docs/research.md`) y se ha
medido con datos reales de conducción (comma2k19) en un banco reproducible (`bench/`).

### Añadido

#### Proponer DBC: `Ctrl+Shift+D` (Análisis › Proponer DBC…)
Para cuando no hay DBC del coche. A partir del tráfico capturado, propone para cada ID:
- **Dónde empieza y acaba cada señal y su orden de bytes** (Intel o Motorola). Se usa la heurística
  de CAN-D (Verma et al., IEEE TVT 2021): probabilidades condicionadas entre bits vecinos y la mejor
  de las 577 combinaciones de fronteras entre bytes.
- **Signo** (con o sin), con la heurística de CAN-D sobre los dos bits más significativos.
- **Contadores y checksums**, reconocidos por su valor y no solo por su estadística: un campo que
  avanza +1 en cada trama, o uno cuya suma o XOR con el resto del mensaje es constante (Toyota,
  Honda…).
- **Fiabilidad** según las tramas vistas: «pocos datos», «media» o «alta». Los IDs con pocos datos
  no se marcan por defecto.

Las señales marcadas se añaden al DBC (`SIG_<byte>_<bit>`, `COUNTER_…`, `CHECKSUM_…`) y se decodifican
al momento; las que solapan con señales existentes se omiten. Por defecto solo se listan los IDs sin
señales en el DBC.

La estadística se acumula durante **toda la captura** (por lotes de 256 tramas, ~32 KB por ID), no
solo sobre el historial que se grafica: el método necesita miles de tramas por ID.

#### Mapa de ECUs: `Ctrl+Shift+E` (Análisis › Mapa de ECUs…)
Agrupa los IDs por la ECU que los envía, sin DBC, por la **deriva del reloj** de cada unidad (CIDS,
CANvas).
- **Cómo funciona:** el almacén ajusta el periodo exacto de cada ID durante toda la captura, con una
  regresión acumulada O(1) que se trocea en las pausas. Dos IDs son de la misma ECU si sus periodos
  guardan una proporción sencilla (1:1, 2:1, 5:3…) hasta unas pocas ppm. Se agrupan con enlace
  completo para evitar los «puentes» entre ECUs.
- **Precisión:** funciona con marcas de tiempo ruidosas, porque el ruido se promedia sobre miles de
  tramas. En comma2k19, que registra por lotes con unos 4 ms de ruido, las derivas salen con
  décimas de ppm.
- **Resultado en el Civic** (`python -m bench.ecu_map`, 14 min): todos los IDs del ABS (VSA,
  +2070 ppm) juntos, la dirección (EPS) aparte, y el motor (PCM) en grupos propios. Frente a los
  emisores del DBC: precisión 0,84 por parejas y cobertura 0,63, limitada porque opendbc llama
  «PCM» a IDs con tres relojes distintos.
- «Anotar ECU n en las notas» marca cada ID con su grupo.

#### Fórmula de DID del fabricante (en Diagnóstico)
- Si se selecciona una respuesta «Leer dato (DID)», «Anotar valor…» recoge lo que mostraba la
  herramienta de taller, con nombre y unidad.
- Con 3 valores distintos, la aplicación prueba las interpretaciones habituales de los bytes, de la
  más simple a la más compleja (un byte, 16 bits BE/LE con y sin signo, 24/32 bits, combinación
  lineal), y se queda con la primera que reproduce los valores hasta el redondeo de la pantalla.
- Desde ese momento el DID se traduce en cada respuesta («→ 87.1 °C»), aparece como referencia
  física en «Identificar con referencia» y se guarda en el proyecto.

#### Diagnóstico: `Ctrl+Shift+U` (Análisis › Diagnóstico…)
Si la captura incluye un lector OBD-II o una herramienta de taller, la aplicación lo traduce. No
transmite nada.
- **ISO-TP:** reensambla tramas simples, primera y consecutivas (11 bits 0x600–0x7FF y 29 bits
  0x18DA/0x18DB). Un mensaje con una trama perdida se descarta en lugar de mostrarse corrupto.
- **UDS:** servicios con nombre, sesiones, acceso de seguridad, DID (con los estándar 0xF18x/0xF19x
  y el VIN 0xF190), DTC y respuestas negativas explicadas («clave no válida»…).
- **OBD-II:** 30 PID con su fórmula (velocidad, RPM, temperaturas, pedal, combustible…), DTC (modos 03,
  07, 0A) y VIN (modo 09), con el fabricante deducido del WMI.
- **El lector OBD-II como referencia:** cada PID con valores se convierte en una serie temporal que
  aparece sola en «Identificar con referencia». Basta grabar con un lector barato conectado para
  encontrar la velocidad o las RPM del CAN propio del coche, con su factor. Probado de principio a
  fin: encuentra la velocidad del simulador con factor 0,01 y offset 0, que es justo lo del DBC.

#### CRC-8 en «Proponer DBC» y en el inspector
- Reconoce checksums **CRC-8 de cualquier polinomio** sin conocer init ni xorout. Funciona aunque el
  CRC incluya bytes constantes (un «data ID» de AUTOSAR) o un **byte mágico distinto por valor del
  contador** (Volkswagen MQB, AUTOSAR E2E). Pone nombre a los polinomios conocidos (SAE-J1850,
  AUTOSAR 8H2F…).
- Se aprovecha que el CRC es afín: basta comprobar que `CRC ⊕ CRC_init0(datos)` es constante. Cuesta
  ~0,1 s por byte, y en el inspector solo se repite cuando el ID ha duplicado sus tramas.
- Sin falsos positivos en los 136 IDs reales del banco (RAV4 y Civic).

#### J1939
- Los IDs extendidos con un PGN J1939 conocido muestran su nombre aunque no haya DBC (por ejemplo,
  «J1939 CCVS · PGN 65265 · SA 0x00»).

#### Reconocer vehículo: `Ctrl+Shift+V` (Análisis › Reconocer vehículo…)
Si el coche está en opendbc, ya no hace falta ingeniería inversa: se carga su DBC.
- La aplicación trae **86 DBC de opendbc** (MIT, 0,9 MB comprimidos, sin conexión), montados igual que
  su generador. `scripts/build_opendbc_catalog.py` los regenera desde el tarball de un commit concreto
  sin ejecutar nada de él.
- Puntúa cada DBC por tres criterios: IDs de la captura que define con la misma longitud, bits que
  cambian que caen dentro de sus señales, y contadores que avanzan +1 como dice el DBC.
- El veredicto dice la marca (clara si supera ≥ 1,5× a la mejor de otra marca), el DBC más probable y
  las alternativas de la misma marca que quedan casi igual. Un clic lo carga.
- En el banco (`python -m bench.vehicle`) reconoce el **RAV4** (`toyota_nodsu_pt`) y el **Civic**
  (`honda_civic_touring_2016_can`) con solo 10 s de tráfico, con un margen de marca de 3× y 6×, en
  menos de 0,1 s. El simulador no se confunde con ningún coche.

### Corregido
- **DBC de opendbc y similares que no se podían abrir.** Ahora se cargan, corrigiendo al vuelo:
  - IDs extendidos sin el bit 31;
  - números escritos como `.25`;
  - nombres que empiezan por dígito;
  - comentarios inválidos.

  Así entran 14 de los 18 DBC de opendbc que cantools rechazaba.

#### Identificar con referencia: `Ctrl+Shift+R` (Análisis › Identificar con referencia…)
Para saber **qué señal es la velocidad** (o las RPM, el volante, la aceleración…) y con qué escala.
- La referencia es una magnitud medida por otro medio: un **CSV** (detecta separador `,`/`;`/tabulador,
  decimal con coma y la columna de tiempo, en s o ms) o una **curva de la gráfica**.
- **Relojes distintos:** si el CSV empezó con la captura se alinean los inicios, y además se busca
  automáticamente el desfase (hasta ±60 s por defecto) por correlación cruzada.
- Ordena las señales propuestas por correlación, con retardo fino de ±1 s, y ajusta
  `referencia = factor · bruto + offset`. El factor se redondea a un valor típico de DBC (0,01, 0,25,
  1/256…) y el offset a 0 cuando eso no empeora el ajuste más de un 2 %.
- «Crear señal en el DBC» la añade con nombre, unidad, factor y offset.
- En el banco (`python -m bench.meaning`, referencias de GPS e IMU de comma2k19 y reloj desplazado
  42,3 s), acierta 7 de 8 magnitudes en el RAV4 y el Civic, con el desfase recuperado a ±0,2 s. La
  octava es una aceleración lateral que la app encuentra en unos bits que **no están en el DBC de
  opendbc**. El buscador por bytes que ya existía acierta 5 de 8.

#### Banco de pruebas (`bench/`) y notas de investigación (`docs/research.md`)
- Mide los detectores de señales con datos reales (comma2k19: Toyota RAV4 y Honda Civic) contra los
  DBC de opendbc. Descarga solo lo necesario (~1 MB por minuto de conducción).
- Resultados, 20 min por coche:

  | | F1 cortes no obvios | Señales exactas | Error de señal |
  |---|---:|---:|---:|
  | RAV4: mejor método simple → **Proponer DBC** | 0,46 → **0,63** | 45 % → **73 %** | 0,050 → **0,026** |
  | Civic: mejor método simple → **Proponer DBC** | 0,42 → **0,88** | 43 % → **89 %** | 0,068 → **0,016** |

## [0.3.0] — 2026-12-17

Esta versión se centra en que **encontrar una señal cueste minutos, no horas**. Antes, el flujo era
manual: fijar referencia, accionar, mirar el mapa de bits y graficar. Ahora la aplicación propone
las candidatas, y en el caso más común (pedales, interruptores, luces) las asigna ella sola.

### Añadido

#### Aplicación de Windows con instalador
- `scripts/build.ps1` genera `dist\ReverseCAN Studio\ReverseCAN Studio.exe` (PyInstaller, unos 123 MB,
  arranca en ~1 s) y el instalador `dist\ReverseCAN-Studio-<versión>-Setup.exe` (Inno Setup, 39 MB).
- El instalador no pide administrador (aunque permite instalar para todos), está en español e inglés,
  crea accesos directos en el menú Inicio (normal y «simulador»), opcionalmente en el escritorio,
  asocia los `.rcproj` y tiene desinstalador. Se ha probado el ciclo completo: instalar en silencio,
  abrir un proyecto con el programa instalado y desinstalar sin dejar ficheros ni claves de registro.
- Icono propio (`packaging/reversecan.ico`, 9 tamaños de 16 a 256 px dibujados uno a uno) en el
  ejecutable, el instalador, la barra de tareas y los ficheros `.rcproj`. La ventana ya se agrupa en
  la barra de tareas con su icono en lugar del de Python.
- El ejecutable lleva metadatos de versión (Propiedades › Detalles) y acepta un `.rcproj` como
  argumento, para abrirlo con doble clic.

#### Asignar funciones (modo aprendizaje): `Ctrl+Shift+A`
Funciona como la configuración de un mando de juego. Eliges una función de la lista (Freno,
Acelerador, Volante, intermitentes, luces, puerta, marcha atrás, freno de mano, claxon o una propia),
pulsas **Empezar** y sigues las instrucciones:

1. **Reposo** (2 s): no se toca nada. Se mide el estado de cada bit y byte.
2. **Acción**: «Ahora acciona: Freno». Cuando un bit o un byte cambia de forma consistente durante
   dos comprobaciones seguidas, pasa a la siguiente fase.
3. **Soltar**: «Ahora suelta el freno». Se confirma la candidata que **vuelve a su valor de reposo**.
4. **Aviso**: sonido, parpadeo de la ventana y la señal detectada (`2C1h · B1 bit 4 (0 → 1)`), con
   las demás candidatas en un desplegable.
5. **Asignar**: crea la señal en el DBC con el nombre de la función, anota el ID, lo selecciona en la
   lista y pasa a la siguiente función pendiente.

Filtros que evitan falsos positivos (todos están cubiertos por tests con el simulador):
- **Novedad frente al reposo.** Solo cuentan los valores que no aparecen en el reposo ni en los 4 s
  anteriores. Así se descartan intermitentes, estados que parpadean solos y contadores.
- **Deriva de valores de 16 bits.** Si una señal analógica (RPM, temperatura) sube despacio y hace
  saltar un bit alto, no se toma como acción. También se tienen en cuenta los cruces por cero con signo.
- **Confirmación al soltar.** Gracias a ella, en el simulador se elige el bit del pedal
  (`BRAKE.BrakePedal`, bit 12) y no los bits de la presión de freno, que oscila mientras se pisa.
- **«No es esta».** Descarta la candidata y sigue escuchando sin repetir el reposo.

Archivos: `core/learn.py`, `ui/learn_dialog.py`, `tests/test_learn.py`, `tests/test_learn_ui.py`.

#### Buscador de señales: `Ctrl+G`
Panel acoplable con tres modos:
- **Estado A / B**: se capturan dos intervalos (reposo y acción) y se ordenan los bits, bytes y
  palabras de 16 bits LE/BE que mejor los separan. Los bits deben ser ≥ 95 % estables en cada
  estado, y los bytes se puntúan con el tamaño del efecto (d de Cohen). Los IDs que solo aparecen en
  B también se listan.
- **Por valor**: escribe un valor que conoces («la velocidad es 87») con tolerancia y escala. Después
  **refina** con otra lectura hasta quedarte con una candidata.
- **Correlación**: compara cada campo del bus con una señal ya graficada (correlación de Pearson
  sobre una rejilla común). Sirve para encontrar la misma magnitud en otro ID.

Doble clic en un resultado: selecciona el ID y grafica el campo. Rendimiento: 100 IDs × 6000 tramas
en unos 0,6 s.

#### Comparar capturas: `Ctrl+Shift+C`
Diferencias entre dos grabaciones: IDs nuevos o desaparecidos, cambios de ciclo y bytes cuyo
rango de valores no coincide. El informe se puede copiar al portapapeles, y con doble clic se salta
al ID (con opción de reproducir la captura B).

#### Notas por ID: `F2`
Pon nombre a un ID sin necesidad de DBC («ABS», «puerta conductor»). La nota aparece en la lista
de mensajes, en la traza y en la cabecera del inspector, y se conserva entre sesiones. Al clic
derecho sobre un mensaje: nota, copiar ID, copiar datos y graficar los bytes que cambian.

#### Proyectos `.rcproj`: `Ctrl+Shift+S` / `Ctrl+Shift+O`
Guarda en un único fichero JSON el DBC, las notas, el filtro, las señales graficadas, la fuente y
las grabaciones de la sesión. Las rutas son relativas al proyecto, así que la carpeta se puede mover
o compartir. Incluye un submenú de proyectos recientes.

#### Marcadores de evento: `M`
Añade una línea vertical con etiqueta en la gráfica («pisa freno», «gira izq.»). Si se está
grabando, el marcador se guarda en los metadatos de la sesión.

#### Búsqueda por patrón en la traza: `Ctrl+Shift+F`, `F3` / `Shift+F3`
Sintaxis: `2C1 ?? 1?`, donde `??` es cualquier byte, `?` cualquier nibble, `*` cualquier ID y el sufijo
`x` indica un ID extendido.

#### Exportar señales decodificadas (CSV)
Archivo › Exportar señales decodificadas. Formato **largo** (tiempo, ID, mensaje, señal, valor,
unidad) o **ancho** (una columna por señal con el último valor conocido), en UTF-8 con BOM para
que Excel lo abra sin problemas.

#### Guía paso a paso: `Shift+F1`
Se abre sola la primera vez y siempre está disponible en Ayuda. Resalta cada zona de la ventana,
explica qué hacer y detecta cuándo lo has hecho (o lo hace por ti con un botón). Incluye un paso
nuevo dedicado a «Asignar funciones».

### Cambiado
- La columna «Mensaje» pasa a llamarse **«Mensaje / nota»**. Se muestra también sin DBC si hay notas.
- La guía rápida (`F1`) incluye el modo aprendizaje, el buscador, los marcadores y los atajos nuevos.
- La creación de señales se ha extraído a `MainWindow.add_signal_to_db()`, que comparten el diálogo
  manual y el asistente de asignación.
- Tests: las pruebas largas (rendimiento con 600 000 tramas y simulaciones de un minuto) llevan la
  marca `slow`. `pytest -q` tarda unos 30 s; `pytest -q -m slow` ejecuta las largas.

### Corregido
- **Faltaba `pyserial`** en las dependencias: sin él no funcionaban los adaptadores serie
  (CANable/SLCAN, USBtin) que anuncia el README. Ahora se instala con la aplicación.
- El DBC de ejemplo (menú «Cargar DBC de ejemplo») se encuentra también en la versión empaquetada.
- Guía: la tarjeta ya no tapa la barra de herramientas ni el elemento resaltado, y los botones no se
  cortan. En el paso de la gráfica se elige un byte de señal real en lugar de un contador.
- Streamer: el test de pausa era sensible a la temporización y ahora pausa desde el propio envío.

### Pendiente o conocido
- `.xcz` / `.xck` de AiM siguen en modo provisional hasta tener una muestra real.
- En una ejecución aislada, la batería de tests tardó 215 s en lugar de 5 s. No se pudo reproducir en
  14 repeticiones; probablemente fue carga del sistema.
- El modo aprendizaje está pensado para funciones on/off o con un salto claro. Para magnitudes
  continuas (volante, acelerador) suele dar mejor resultado el buscador **Por valor** o la
  **Correlación**.

## [0.2.0] — 2026-12-17
- Streamer (reinyección de grabaciones), grabación de sesiones con metadatos y parada automática,
  Auto Baud, formatos AiM (CSV Sniffer, `.xcz`/`.xck` provisional, MDF4).

## [0.1.0] — 2026-12-17
- Primera versión: captura en vivo, vista por ID, referencia (notch), mapa de bits, rol automático,
  inspector de datos, gráfica con cursores, traza, DBC opcional con creación de señales arrastrando,
  estadísticas del bus, transmisión, simulador y tema claro/oscuro.

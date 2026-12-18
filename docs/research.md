# Investigación (fase 0): ingeniería inversa automática de CAN

Estado de la literatura y de los datos públicos que sirven para la siguiente versión de RCAN Studio.
Las cifras se copian de las fuentes; las marcadas con ⚠ vienen de lecturas parciales y hay que verificarlas.
Los PDF de pago los aportó el usuario y no se incluyen en el repositorio.

## Fuentes leídas

### CAN-D (Verma, Bridges, Sosnowski, Hollifield, Iannacone · IEEE TVT 70(10), 2021)
DOI 10.1109/TVT.2021.3092354 · texto completo abierto en OSTI: https://www.osti.gov/biblio/1842591

Es el método más completo que se ha publicado y se puede implementar **sin entrenar modelos**:

1. **Límites de señal**, heurística sin supervisión (Alg. 1). Hay un corte a la derecha del bit *i* si
   `P(F[i+1] | F[i]) < α1` o `P(F[i+2] | F[i+1]) − P(F[i+1] | F[i]) > α2`, con α1 = 0,01 y α2 = 0,5,
   donde *F* significa que el bit cambia entre tramas consecutivas. Obtiene F1 = 90 %, casi lo mismo
   que su Random Forest (F1 = 91 %). Los bits constantes son cortes obvios y se quitan antes.
2. **Orden de bytes**, optimización exacta. Se calcula la probabilidad de corte con ordenación Intel
   y Motorola. Cada frontera de byte puede ser *corte*, *unión BE* o *unión LE*, lo que da solo
   **577** combinaciones válidas. Para cada una, los bits interiores se cortan si `f(i) > β`
   (β = 0,6). Gana la de menor coste (689 operaciones por ID). En caso de empate: más cortes y luego
   menos señales LE.
3. **Signo**, heurística sobre los dos bits más significativos (Alg. 2, γ = 0,2, F1 = 97,3 %). Si
   nunca aparecen los valores (1,0) o (0,1), la señal tiene signo. Si nunca hay un salto
   (0,0) → (1,1), no lo tiene. Si `P(10)+P(01) < γ`, tiene signo.
4. **Significado**: regresión lineal de cada señal contra los datos de diagnóstico OBD-II
   interpolados. Si R² > δ (0,4–0,5), se asignan nombre, unidad, factor *a* y offset *b*.

Evaluación: 10 marcas de coche. La referencia es opendbc (9 logs) y J1939 (1 log), y las métricas son
F1 de fronteras en tres conjuntos (c, f+ y f−) y error ℓ1 de la señal traducida. Supera a TANG, READ,
ACTT y LibreCAN (fase 0). Hay patentes asociadas (OSTI 2542501 y 2293690), así que **antes de
publicar una implementación hay que revisar su alcance**.

### ByCAN (Lin et al. · arXiv 2408.09265, 2024, aceptado en IEEE IoT Journal) ⚠
- Agrupa bytes con DBSCAN (tasa de cambio, media y proporción de valores distintos), luego bits
  dentro de cada bloque. Limita las señales a 2 bytes como máximo.
- Clasifica tipos con θ = (tasa de cambio) × (proporción de valores únicos): sin uso, interruptor,
  dinámica y verificación (b ≥ 0,99).
- Da significado comparando con PIDs OBD-II (04, 0C, 0D, 11, 45, 47–4B) por DTW.
- Probado en Mazda 3 2006, Civic 2017 y RAV4 2022 contra opendbc. Precisión de corte 80,21 %,
  cobertura 95,21 % y etiquetado 68,72 %, frente a 63,88 / 89,21 / 67,62 de CAN-D en su mismo banco.
- Sin código publicado. Licencia del preprint: CC BY 4.0.

### Lestyán et al., «Extracting vehicle sensor signals from CAN logs…» (arXiv 1902.08956, 2019)
- Ventanas de 2,5 s, un Random Forest por señal objetivo con 15 características estadísticas,
  entrenado en un coche base y aplicado a otros 7.
- La velocidad se valida contra el **GPS con DTW**. Freno y acelerador se distinguen como **pares
  mutuamente excluyentes**.
- RPM, velocidad y acelerador quedan primeros en los 7 coches; freno y embrague no se extraen.

### Guía de datasets CAN + ROAD (Verma et al. · arXiv 2012.14600)
- ROAD: Zenodo 10.5281/zenodo.10462796, CC BY 4.0, 557 MB, en formato candump.
- Sus señales las genera CAN-D (no son una referencia independiente), y los IDs y bytes están
  **ofuscados**. No sirve para medir si se detecta bien una señal, pero sí para probar la ingesta y
  el rendimiento.
- SynCAN (Bosch/ETAS) es sintético. Los datasets HCRL «Car-Hacking» tienen problemas serios:
  huecos sin documentar y coche parado durante los ataques. Los autores los desaconsejan.

## Datos y referencias abiertas comprobados
- **opendbc** (comma.ai, **MIT**, activo): 58 DBC en `opendbc/dbc/` y generadores para Honda,
  Toyota, Subaru, VW… También tiene implementaciones de checksums por marca. Es la referencia que
  usan CAN-D y ByCAN.
- **comma2k19** (**MIT**): 33 h de CAN real de un Toyota RAV4 y un Honda Civic, con GPS, IMU y
  `car_speed`. El CAN viene ya extraído en arrays (`t`, `src`, `address`, `dat`). Se descarga por
  torrent (~10 GB por bloque).
- **commaCarSegments** (Hugging Face, **MIT**): segmentos de muchos modelos. Hace falta leer logs
  capnp.
- **Catálogo CRC de reveng**: 24 modelos CRC-8, entre ellos `CRC-8/SAE-J1850` y `CRC-8/AUTOSAR`.

### READ (Marchetti y Stabili · IEEE TIFS 2019) · leído
- La magnitud de cada bit es `M = ⌈log10(tasa de cambio)⌉`. Se pone un límite provisional donde
  M baja entre bits consecutivos.
- **Contador**: la tasa de cambio se duplica de MSB a LSB y el LSB vale 1.
- **CRC**: todos los bits con M = 0 y la tasa media ≈ 0,5 ± σ. El resto son físicas.
- **Convergencia: necesita unas 100.000 tramas por ID para su mejor resultado**, aunque con 100
  tramas ya extrae una mediana de 61 mensajes correctos. Para nosotros esto es clave (ver
  implicaciones).

### LibreCAN (Pesé et al. · ACM CCS 2019) · leído
- **Fase 0** (READ mejorado): marca un límite si la tasa baja más de un porcentaje (Tp0,2 ≈ 0,1–0,2).
  Las rachas cortas de bits que nunca cambiaron se **reasignan como MSB de la señal vecina**
  (Tp0,0 y Tp0,1); por ejemplo, el bit alto de una velocidad que nunca superó los 128. Añade las
  clases UNUSED, CONST y MULTI.
- **Fase 1** (cinemática): correlación cruzada normalizada de cada señal con 15 PIDs OBD-II y
  9 sensores del móvil remuestreados a 1 Hz. Un corte adaptativo (Alg. 2, Tp1) admite **varias
  coincidencias** (las 4 ruedas para la velocidad), y una regresión lineal da escala y offset.
  Precisión 66–78 % y cobertura 22–56 % con parámetros genéricos. La correlación no distingue
  magnitudes con la misma forma (carga y par del motor).
- **Fase 2** (carrocería, es nuestro modo aprendizaje): resta un estado de reposo con el motor
  apagado, filtra IDs constantes y quita los pares (ID, datos) ya vistos en reposo y los IDs del
  tren motriz. Trabaja **por ID, no por bit**, y obtiene una **precisión de solo 8,5–13,7 %**
  (cobertura 46–58 %) en 53 eventos. Nuestro diseño (bit a bit, con novedad frente al reposo y
  confirmación al soltar) ataca justo esa debilidad.
- Lista de 53 eventos de carrocería (Tabla 10): cierres, puertas, ventanillas, climatizador,
  limpiaparabrisas, luces, intermitentes, cinturón, capó, maletero, retrovisores…

### PicaCAN (Ruan et al. · IEEE TMC 24(7), 2025) · leído
- Da significado al tren motriz **sin interacción**: ni acciones provocadas, ni PIDs, ni inyección.
- Usa **causalidad física** (Granger): acelerador → mariposa → RPM → velocidad de las ruedas, con
  retardos característicos y el freno con correlación negativa. Construye un grafo causal a partir
  del tráfico y lo empareja con un grafo de referencia por tipo de vehículo (combustión o híbrido
  en modo eléctrico).
- Las señales se extraen con la tasa de cambio monótona por byte y reglas para Intel o Motorola
  según la tasa del byte vecino. Se descartan contadores y estados.
- Funcionó en 3 vehículos (2 de combustión y 1 híbrido). Limitación: el grafo de referencia se
  construye a mano.

### DP-Reverser (Yu et al. · ICDCS 2023, póster) · leído
- Captura el diálogo UDS/KWP2000 entre una herramienta de diagnóstico y el coche (reensamblado
  ISO-TP) y graba la pantalla de la herramienta. Con OCR asocia cada DID a su nombre, y con
  programación genética deduce la fórmula del valor.
- 446 valores en 18 vehículos, con un 98,3 % de precisión en las fórmulas.

### TANG (Nolan et al. · IEEE VTC-Fall 2018) · leído
- Agrupa bits por transiciones (n-gramas) suponiendo señales continuas. Solo da resultados
  anecdóticos y CAN-D ya lo compara y supera, así que **no aporta nada nuevo**.

### ACTT · no disponible
- El fichero `verma2018.pdf` recibido es otro trabajo (un modelo de cultivo de trigo de otro autor
  llamado Verma). El método de ACTT lo resume CAN-D (regresión lineal contra DIDs con R² > δ), así
  que no es necesario.

## Implicaciones para el desarrollo
1. **Estadísticas acumuladas, no ventana.** La app solo guarda 6.000 tramas por ID, pero READ y
   CAN-D necesitan del orden de 10⁵ tramas. En la fase 2 hay que acumular de forma incremental,
   durante toda la captura, la tasa de cambio por bit y la **matriz de cambios conjuntos 64×64**
   por ID (con `Fᵀ·F` por lotes en numpy). De ahí salen P(Fᵢ), P(Fᵢ₊₁|Fᵢ)… en ambos órdenes. La UI
   debe indicar cuándo la estadística es fiable.
2. **Fase 2 = CAN-D + reglas de LibreCAN.** Cortes con la heurística de CAN-D, endianness óptima y
   signo, más la reasignación de MSB que nunca cambiaron (en capturas cortas son frecuentes) y las
   clases CNT, CRC, CONST, MULTI y UNUSED de READ/LibreCAN.
3. **El banco mide la convergencia.** Además del F1 y del error ℓ1, hay que medir el acierto según el
   número de tramas: así se puede decir al usuario «graba al menos N minutos».
4. **Fase 3 por capas.** (a) Referencias externas (OBD-II, GPS, IMU, CSV): correlación cruzada con
   corte adaptativo y regresión. (b) Sin referencias, al estilo PicaCAN: ordenar las señales del tren
   motriz por retardo con correlación cruzada con desfase, y el freno como correlación negativa con
   la aceleración.
5. **Modo aprendizaje.** Ampliar las funciones predefinidas con los 53 eventos de LibreCAN. Su baja
   precisión por ID confirma que conviene seguir con el diseño bit a bit. Se puede añadir el filtro
   de «IDs del tren motriz» cuando la fase 3 los identifique.
6. **Fase 5, versión ligera de DP-Reverser.** Escuchar sin transmitir las respuestas UDS 0x22 de una
   herramienta de diagnóstico conectada. El usuario anota dos o tres valores que ve en la
   herramienta y la app ajusta la fórmula (casi siempre lineal), sin robot ni OCR.

## Fase 1: banco de pruebas (hecho)
- Código en `bench/` (ver `bench/README.md`). Usa datos reales de comma2k19, leídos por rangos desde
  Hugging Face (20 min ≈ 21 MB), y la referencia de opendbc fijada al commit `8ce7a970`.
- Comprobación de la referencia: la conversión DBC → posiciones de bit reproduce exactamente la
  decodificación de cantools en **194 de 194** señales del RAV4.
- Punto de partida: el mejor método simple (READ) da F1 f− = 0,40 (RAV4) y 0,42 (Civic), con un 38 %
  y un 43 % de señales exactas. El objetivo de la fase 2 es acercarse al F1 ≈ 0,90 de CAN-D.
- Limitaciones: opendbc define solo parte de los IDs (31 de 90 en el RAV4) y hay pocos cortes no
  obvios (16 y 39), así que las decisiones deben tomarse con los dos coches juntos.
- Detalle a tener en cuenta: el DBC del Civic en opendbc trae un comentario inválido
  (`CM_ SG_ 304 "…"`). El banco quita los comentarios antes de cargarlo; la app debería tolerarlo
  igual al importar DBC de opendbc.

## Fase 2: Proponer DBC (hecho)
Implementado en `src/reversecan/core/autodbc.py` y en el diálogo «Proponer DBC» (`Ctrl+Shift+D`).

| Paso | Resultado en el banco (Civic, F1 f− / señales exactas) |
|---|---|
| READ (punto de partida) | 0,42 / 43 % |
| CAN-D: cortes (α1 = 0,01, α2 = 0,5) + 577 combinaciones de fronteras + signo (γ = 0,2) | 0,70 / 71 % |
| + contadores y checksums por valor (todos los candidatos) | 0,50 / 64 % ✗ |
| + checksum: solo uno, el que cambia a menudo y está más a la derecha | **0,88 / 89 %** |

- **Checksums.** Si la suma del mensaje entero es constante, *todos* los campos pasan la prueba de
  «residuo constante». Por eso solo se acepta un checksum por mensaje: el más a la derecha que
  cambia en ≥ 30 % de las tramas. Con esta restricción el Civic sube de 0,70 a 0,88.
- **Probado y descartado,** medido con ablación sobre los tres conjuntos:
  - Volver a unir los MSB constantes (regla de LibreCAN, fase 0): +1 señal en el RAV4, pero −3 en el
    Civic y −1 en el simulador.
  - Exigir dependencia real para unir bytes (P(F[n]|F[i]) > 2·P(F[n])): +1 en el RAV4, −1 en el Civic.
- **Fallos que quedan en el RAV4:**
  - Señales de crucero y luces que casi no cambian en 20 min (p_flip ≈ 0,001). Aquí el método solo
    puede adivinar; se arregla con más variedad en la captura, no con el algoritmo.
  - El signo de señales cuyo MSB apenas se mueve.
  - Una señal Motorola de 7 bits unida al bit suelto de al lado.
- **Patentes.** CAN-D tiene patentes asociadas (OSTI 2542501, 2293690). Antes de distribuir la
  función fuera del uso personal o de investigación hay que revisar su alcance; está anotado en el
  propio módulo.
- **Rendimiento.** Proponer DBC para los 90 IDs del RAV4 tarda unos 2 s; acumular la estadística
  cuesta ~32 KB por ID.

## Fase 3a: identificar con referencia (hecho)
`src/reversecan/core/meaning.py` y el diálogo «Identificar con referencia» (`Ctrl+Shift+R`).
- Candidatas = las señales que propone `autodbc`. Son ~5× menos que los campos byte/u16 del buscador
  actual y tienen los límites correctos, así que el ranking es más limpio: 7/8 frente a 5/8.
- El desfase de reloj se estima una vez (FFT, pico medio de las 5 candidatas más claras) y después
  cada señal se afina ±1 s. Con candidatas por bytes, el pico se equivocó en una referencia (−49 s).
- Escala: la regresión lineal da factores como 0,0099954; se sustituyen por el valor «redondo» más
  cercano si el RMS no crece más de un 2 %.
- **Hallazgo:** comma2k19 muestra que opendbc tiene huecos y etiquetas dudosas (Civic, 0x094). La app
  puede ayudar a mejorar DBC existentes, no solo a crearlos.
- **Fase 3b, pendiente:** cadena causal sin referencias (PicaCAN). Ahora que 3a funciona tan bien con
  referencias baratas (GPS del móvil), su valor es menor; se reevaluará tras la fase 4.

## Fase 4a: reconocer vehículo (hecho)
`src/reversecan/core/vehicle_id.py`, catálogo `src/reversecan/data/opendbc.zip` y diálogo «Reconocer vehículo».
- **La cobertura de IDs sola no basta.** El simulador «encajaba» con un Toyota iQ (3 de 7 IDs). La
  prueba que lo resuelve es la de los bits explicados: un DBC ajeno que solo comparte números de ID
  no cubre los bits que cambian. Además se exigen al menos 5 IDs coincidentes.
- **Modelo exacto frente a marca.** Los DBC de una misma marca comparten la mayoría de mensajes
  (Toyota: 4 DBC a menos del 4 % entre sí). Por eso la app afirma la marca y ofrece los DBC cercanos
  en orden, en vez de aparentar una precisión que no tiene.
- **Contadores.** Honda los define en casi todos los mensajes (25/25 correctos en el Civic); Toyota no
  los marca en sus DBC. Útiles para descartar, no imprescindibles.

## Fase 4b: CRC, diagnóstico y J1939 (hecho)
- **CRC-8.** La afinidad del CRC sobre GF(2) permite probar los 128 polinomios × 2 reflexiones sin
  conocer init ni xorout. Hay dos sutilezas, ambas cubiertas por tests:
  - No se pueden quitar los bytes constantes: su posición importa.
  - Un byte constante añadido al final (data ID, byte mágico) multiplica el CRC previo por la matriz
    de un paso, así que se prueban de 0 a 2 bytes añadidos.
- **Diagnóstico pasivo (versión ligera de DP-Reverser).** El lector OBD-II se convierte en la
  referencia de la fase 3a. Así la fase 3b (cadena causal sin referencias) pierde aún más interés:
  un lector de 10 € da referencias exactas de velocidad, RPM, pedal o temperaturas.
- **Pendiente (fase 5):** DID de fabricante (UDS 0x22) con su fórmula a partir de valores que anote el
  usuario. Las series «UDS · DID 0x… (bruto)» ya se extraen.

## Fase 5: fórmula de DID (hecho)
`core/did_formula.py`. En lugar de OCR y programación genética (DP-Reverser), el usuario anota 3
valores y se prueban interpretaciones en orden de complejidad; gana la primera que reproduce los
valores hasta el redondeo de la pantalla. Detalle: «A + B/256» es (256·A + B)/256, así que la forma
de 16 bits gana, como debe.

## Fase 6: mapa de ECUs (hecho)
`core/ecu_map.py` y `bench/ecu_map.py`.
- comma2k19 registra por lotes (~4 ms de ruido), muy lejos de los µs de CIDS. Aun así la pendiente de
  `t_k = a + P·k` sobre ~10⁴ tramas da el periodo con un error típico de 0,04–1 ppm. Basta para
  separar ECUs que difieren en decenas o cientos de ppm.
- Con el **enlace simple**, el RAV4 salía en un único grupo: IDs lentos e imprecisos hacían de
  puente, y con denominadores hasta 12 un cociente grande (1000 ms / 12 ms) encaja con alguna
  fracción por azar. Con **enlace completo**, q ≤ 4 y 3 ppm de tolerancia (barrido en el banco), el
  Civic queda en P = 0,84 y R = 0,63.
- **Límite de la referencia:** opendbc etiqueta como «PCM» IDs con tres relojes distintos (+22,5,
  +26 y +177 ppm), probablemente unidades distintas. En el RAV4 casi todo figura como CGW (el
  gateway), así que sus etiquetas no sirven para medir.
- **Dispersión dentro de una ECU:** en el VSA del Civic, los IDs de 20 ms coinciden a 0,3 ppm, pero
  los de 40 y 100 ms se desvían ~6 ppm. Parece que algunas tareas no son múltiplos exactos del
  periodo base. Por eso la tolerancia no baja de 3 ppm.

## Validación del CRC-8 con datos reales (18-12-2026)
- 3 segmentos de 1 min de VW Golf Mk7 (commaCarSegments, MIT; bus 0) frente a `vw_mqb.dbc`: 59
  mensajes con CRC de 8 bits en el byte 0.
- Primera pasada: 56/59 «identificados», pero 13 eran falsos, con «poly 0x01 + byte mágico» en
  mensajes de estado casi fijos. Si los datos son constantes dentro de cada valor del contador,
  cualquier polinomio deja un residuo constante.
- Corrección: el modo por contador exige al menos 32 combinaciones (contador, datos) distintas más
  allá de una por valor. Resultado: 38/59 identificados, todos CRC-8/AUTOSAR 0x2F (25 sin byte mágico
  y 13 con él, el E2E de VW), y 0 errores. «Proponer DBC» marca como CRC 28 de esos bytes; los demás
  tienen menos de 64 valores distintos en la captura.

## Patentes de CAN-D (revisión preliminar, 18-12-2026)
No es asesoramiento legal. Resumen hecho con Google Patents y OSTI; no se han leído los PDF completos
ni se ha consultado Espacenet.
- **US 11,780,389 B2** (OSTI 2293690), concedida el 10-10-2023 a UT-Battelle. Sus reivindicaciones
  independientes exigen un clasificador que aprende las probabilidades de frontera y el
  emparejamiento con series físicas etiquetadas. La app usa umbrales fijos, sin clasificador; hay un
  argumento razonable de no infracción literal, aunque no se descartan los equivalentes.
- **US 12,065,088 B2** (OSTI 2542501), continuación concedida el 20-08-2024. Reivindica un sistema
  que genera, para cada ID, una definición con inicio, longitud, orden de bytes y signo. Es más amplia
  y es **el riesgo principal**.
- US 12,282,548 B2 trata la detección de intrusiones y no afecta a la app.
- No se ha encontrado familia EP/WO: en principio, solo tienen efecto en EE. UU.
- Hecho: aviso en el README. Pendiente antes de cualquier uso comercial: leer las reivindicaciones
  completas, confirmar en Espacenet y consultar a un abogado de patentes.

## Pendientes de leer (de acceso abierto, para fases posteriores)
- CANHunter (NDSS 2020, 10.14722/ndss.2020.24231): comandos CAN extraídos de apps móviles.
- CANvas (USENIX Security 2019) y CIDS (Cho y Shin, USENIX Security 2016): mapa de ECUs por temporización (fase 6).

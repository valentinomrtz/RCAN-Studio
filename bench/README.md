# Banco de pruebas: detección automática de señales

Mide qué tal recupera un detector las señales de un DBC conocido a partir del tráfico CAN en bruto.
Sirve para comparar algoritmos (fase 2 del plan: «Proponer DBC») con datos reales y siempre de la
misma forma. Contexto y fuentes: [`docs/research.md`](../docs/research.md).

```powershell
python -m bench.run --dataset sim                       # simulador de la app, sin descargas (~10 s)
python -m bench.run --dataset rav4 --segments 20        # 20 min de un Toyota RAV4 real
python -m bench.run --dataset civic --segments 20 --convergence
```

Se ejecuta desde la raíz del repositorio con el entorno de la app (`.venv`).

## Datos

| Conjunto | Origen | Referencia | Licencia |
|---|---|---|---|
| `sim` | Simulador de la app | `examples/demo_vehicle.dbc` | del proyecto |
| `rav4` | comma2k19, bloque 1 (Toyota RAV4 2017) | opendbc `toyota_nodsu_pt` | MIT / MIT |
| `civic` | comma2k19, bloque 3 (Honda Civic 2016) | opendbc `honda_civic_touring_2016_can` | MIT / MIT |

- **Descarga:** comma2k19 se lee del zip de Hugging Face con peticiones por rangos. Solo se baja el CAN crudo de los minutos pedidos (~1 MB cada uno); 20 min ≈ 21 MB.
- **Referencia fija:** opendbc va fijado a un commit concreto.
- **Caché:** todo se guarda en `%LOCALAPPDATA%\ReverseCAN\bench`, o en `RCAN_BENCH_CACHE` si está definida, nunca en el repositorio.
- **Ámbito:** solo se puntúan los IDs que define el DBC (como en CAN-D y ByCAN): 31 de 90 en el RAV4 y 27 de 46 en el Civic.

## Métricas (CAN-D, Verma et al. 2021)

- **F1 f+ / f−:** para cada bit que cambia se decide si termina una señal. f− excluye los cortes obvios (junto a un bit constante o al final del payload) y es la cifra que mide el algoritmo de verdad. *Cortes f−* indica cuántos hay en la referencia; con pocos, la cifra es ruidosa.
- **Señales exactas:** señales de referencia cuyos bits observables coinciden exactamente con una detectada (incluido el signo). Los MSB que nunca cambian no penalizan.
- **Error de señal:** error absoluto medio, normalizado y tras el mejor ajuste lineal, entre la señal real y la detectada que contiene su LSB. 0 significa que la señal detectada sirve como medida.
- **Convergencia** (`--convergence`): lo mismo usando solo las primeras N tramas de cada ID.

## Detectores

| Nombre | Qué hace |
|---|---|
| `constant` | Corta solo en los bits constantes, Motorola sin signo (la «Baseline» de CAN-D) |
| `bytes` | Cada byte que cambia es una señal; es lo que hoy permite la app de forma directa |
| `read` | READ (Marchetti y Stabili 2019): corte donde baja ⌈log10(tasa de cambio)⌉ |
| `cand` | El de la app (`core/autodbc.py`): CAN-D sin aprendizaje, más contadores y checksums por valor |

Para añadir uno, se registra una función `bits -> list[SignalLayout]` en `DETECTORS`
(`bench/detectors.py`).

## Fase 3a: identificar con referencia (`python -m bench.meaning`)

Referencias medidas sin pasar por el CAN (GPS u-blox, giróscopo y acelerómetro del dispositivo
comma), con el reloj desplazado 42,3 s para obligar a estimar el desfase. Para cada referencia se
toman como correctas las señales del DBC con |r| ≥ 0,9 × la mejor; si ninguna llega a 0,5, la
magnitud no está en el bus y no se puntúa (giro en x/y y aceleración vertical).

| | Bytes (buscador actual) | Señales propuestas (`meaning.py`) |
|---|---:|---:|
| RAV4: 1.ª candidata correcta | 3/4 | **4/4** |
| Civic: 1.ª candidata correcta | 2/4 | **3/4** (+1 fuera del DBC) |
| Error del desfase estimado | hasta 49 s | **≤ 0,2 s** |
| Tiempo por referencia (20 min) | 18–31 s | **3–6 s** |

«Fuera del DBC»: en el Civic, la aceleración lateral del IMU se parece más (r = 0,82) a los bits
20–29 del ID 0x094 (no definidos en opendbc) que a ninguna señal del DBC. La señal llamada
`LAT_ACCEL` (r = 0,68) se comporta en realidad como la guiñada (r = 0,99 con el giróscopo z).

## Fase 4: reconocer vehículo (`python -m bench.vehicle`)

| Captura | Tráfico | 1.º | Margen de marca | Alternativas cercanas (misma marca) |
|---|---:|---|---:|---|
| RAV4 | 10 s / 60 s / 20 min | `toyota_nodsu_pt.dbc` ✓ | 3,2–3,5× | `toyota_new_mc_pt`, `toyota_tnga_k_pt` |
| Civic | 10 s / 60 s / 20 min | `honda_civic_touring_2016_can.dbc` ✓ | 5,5–5,7× | `honda_clarity_hybrid_2018`, `honda_civic_hatchback_ex_2017`… |
| Simulador | 10 s / 60 s / 2 min | ninguno ✓ | — | — |

comma2k19 no guarda el DLC, así que en el banco no se compara; en una captura real sí, y discrimina más.

## Resultados de partida (17-12-2026, 20 min por coche)

| Conjunto | Detector | F1 f+ | F1 f− | Cortes f− | Señales exactas | Error de señal |
|---|---|---:|---:|---:|---:|---:|
| RAV4 | constant | 0,796 | 0,000 | 16 | 26/60 (43 %) | 0,044 |
| RAV4 | bytes | 0,684 | 0,455 | 16 | 27/60 (45 %) | 0,050 |
| RAV4 | read | 0,839 | 0,400 | 16 | 23/60 (38 %) | 0,055 |
| Civic | constant | 0,760 | 0,000 | 39 | 34/110 (31 %) | 0,074 |
| Civic | bytes | 0,670 | 0,375 | 39 | 25/110 (23 %) | 0,086 |
| Civic | read | 0,818 | 0,419 | 39 | 47/110 (43 %) | 0,068 |

Con el detector de la app (`cand`), mismos datos:

| Conjunto | F1 f+ | F1 f− | Prec. f− | Cob. f− | Señales exactas | Error de señal |
|---|---:|---:|---:|---:|---:|---:|
| Simulador | 0,980 | 0,952 | 0,909 | 1,000 | 23/23 (100 %) | 0,000 |
| RAV4 | 0,883 | 0,632 | 0,545 | 0,750 | 44/60 (73 %) | 0,026 |
| Civic | 0,955 | 0,884 | 0,808 | 0,974 | 98/110 (89 %) | 0,016 |

Converge pronto: en el Civic ya da F1 f− 0,86 con 100 tramas por ID; en el RAV4 oscila entre 0,58 y
0,73 sin una tendencia clara, por los pocos cortes (16).

Lectura de los métodos base:
- Ningún método base pasa de ~0,42 de F1 en f−. CAN-D publica F1 ≈ 0,90 con su heurística, así que hay mucho margen para la fase 2.
- READ es el mejor en f+ en los dos coches, pero en el RAV4 queda por detrás de «bytes» en f− y en señales exactas: muchas señales de Toyota ocupan bytes completos.
- Más tramas no siempre ayudan a estos métodos: con más datos cambian más bits y aparecen cortes que una regla de un solo umbral no separa. Precisamente esto es lo que aborda CAN-D con probabilidades condicionadas.

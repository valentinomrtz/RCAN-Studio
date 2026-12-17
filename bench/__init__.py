"""Banco de pruebas para la ingeniería inversa automática de señales CAN.

Compara detectores de señales (límites, orden de bytes, signo) contra un DBC de referencia, con las
métricas de CAN-D (Verma et al., IEEE TVT 2021). Ver ``bench/README.md`` y ``docs/research.md``.

Convención de bits usada en todo el banco: **posición MSB-first**, ``p = 8 * byte + (7 - bit)``, que es
lo que devuelve ``numpy.unpackbits`` sobre los bytes del payload. En este orden una señal Motorola
(big endian) ocupa posiciones contiguas y su LSB es la de mayor posición.
"""

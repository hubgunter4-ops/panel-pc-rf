# Prácticas GNU Radio — archivos .grc

Flowgraphs listos para abrir de las 12 prácticas de la *Guía completa de GNU Radio*,
aterrizados a tu equipo: **HP 205 con Ubuntu, dongle RTL2832U/R828D, corrección
PPM −9, 2.4 MSps**. Solo recepción.

## Antes de empezar

```bash
sudo apt update
sudo apt install gnuradio gr-osmosdr rtl-sdr
rtl_test -t          # el dongle debe responder
pgrep -af 'rtl_tcp|gqrx'   # si algo ocupa el dongle, ciérralo antes de GRC
```

Abre cada práctica con:

```bash
gnuradio-companion practica02_receptor_fm.grc
```

En GRC: **F5** genera el `.py`, **F6** ejecuta. Cada flowgraph trae una nota
con los pasos de su práctica y los controles en vivo (frecuencia, ganancia,
volumen) ya puestos.

## Las prácticas, en orden

| Archivo | Qué hace | Parámetros clave |
|---|---|---|
| `practica01_espectro_pico_dc.grc` | Espectro + waterfall, identificar pico DC | 98.1 MHz, gain 30, FFT 4096 |
| `practica02_receptor_fm.grc` | FM comercial con audio | offset 250 kHz, decim 10, WBFM 240k/5, gain 25 |
| `practica03_am_banda_aerea.grc` | AM torre/ATIS con squelch | 121.5 MHz ejemplo, filtro ±12 kHz, squelch −60 dB |
| `practica04_nfm_2m_70cm.grc` | NFM repetidor/simplex | 146.52 MHz, decim 50, desviación 5 kHz |
| `practica05_ssb_cw.grc` | SSB/CW con BFO | 144.200 MHz USB; CW: bfo −700, centro 700, corte 400 |
| `practica06a_grabar_iq.grc` | Graba IQ 30 s y se detiene solo | `captura_fm.cfile` ≈ 576 MB |
| `practica06b_reproducir_iq.grc` | Reproduce la captura sin dongle | File Source + Throttle, resintonía ±500 kHz |
| `practica07_filtros_decimacion.grc` | Aliasing y costo de transición | corte/transición ajustables en vivo |
| `practica08_ganancia_ppm_saturacion.grc` | Ganancia óptima y PPM | gain 0–49 y ppm −30…30 en vivo |
| `practica09_433_ook.grc` | Envolvente OOK 433 MHz | Mag² + paso bajo, Time Sink |
| `practica10_adsb_1090.grc` | Monitor de ráfagas ADS-B | 1090 MHz, gain 45; decodifica con dump1090 |
| `practica11_bloque_python.grc` | Bloque Python propio | medidor de potencia + Number Sink |
| `practica12_receptor_multibanda.grc` | FM / AM / NFM en un flowgraph | Selector por modo, filtro según modo |

## Notas honestas

- La práctica 6 va en dos archivos (6a graba, 6b reproduce) porque son dos
  flowgraphs distintos; la 6b busca `captura_fm.cfile` en la carpeta desde
  donde ejecutes GRC.
- La práctica 10 **no decodifica** ADS-B: es el monitor de espectro/envolvente.
  La decodificación va con `dump1090 --interactive --ppm -9` liberando el dongle,
  igual que la 9 decodifica con `rtl_433 -f 433.92M -p -9 -g 40`.
- SSB en HF (3–30 MHz) necesita upconverter: el R828D no baja de ~24 MHz.
  La práctica 5 trabaja en 144.200 MHz USB.
- Frecuencias de ejemplo (98.1 FM, 121.5, 146.52) ajústalas a tu ciudad:
  el control de frecuencia está en Hz.
- Si oyes distorsión, baja la ganancia antes de tocar otra cosa: el ADC del
  RTL es de 8 bits y satura fácil (práctica 8).
- Letras `O` en consola = overflow: cierra programas, baja el FFT o decima antes.

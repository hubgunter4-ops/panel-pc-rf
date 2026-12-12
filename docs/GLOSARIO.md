# Glosario del Panel PC RF

Cada término: qué significa, para qué se usa y dónde vive en este repo
(menú clásico, tecla TUI, comando CLI o archivo).

## Hardware

| Término | Qué es | Uso en el panel |
|---|---|---|
| RTL2832U / R828D | Dongle SDR USB receptor (24–1766 MHz), solo escucha, no transmite | Toda la parte SDR: espectro, registro, live, 3D |
| RT3290 | Tarjeta WiFi+BT de la HP 205 (2.4 GHz, driver rt2800pci) | Escáner, monitor, handshake, WPS, PMKID |
| Modo monitor | La tarjeta WiFi escucha todo el aire sin conectarse a una red | Menú 8/9, perfiles; interfaz `wlp2s0f0mon` |
| Inyección | Enviar tramas WiFi crudas (deauth dirigido, etc.) | Solo redes propias; pasos con aviso |
| Antena telescópica / MCX | Antena del dongle; su largo y orientación cambian la potencia medida | S-meter (visual 6) para orientarla |
| PPM | Error de frecuencia del cristal del dongle, en partes por millón | Calibración menú 35 / tecla `k`; se guarda en config y `ppm.txt` |
| Ganancia (dB) | Amplificación del receptor; más no siempre es mejor (satura) | Fija en los barridos para que las mediciones sean comparables |

## Señal y medición

| Término | Qué es | Uso en el panel |
|---|---|---|
| Espectro | Potencia por frecuencia en un instante | Menú 15, dashboard live (38/`l`) |
| Cascada / waterfall | Espectro apilado en el tiempo; el color es potencia | Visual 1 (color + max-hold), tecla `c` |
| Max-hold | Envolvente que conserva el pico máximo visto | Visual 1, marca `^` |
| Barrido / sweep | Recorrido de un rango de frecuencias midiendo potencia | Registro del entorno; cada uno lleva `sweep_id` |
| Pico (dB) | Potencia máxima de una señal; en este panel es relativa, no calibrada | Listado de frecuencias (34/`f`), mapa, gemelo |
| Ruido de fondo | Nivel base sin señal; el umbral de detección es mediana + 10 dB | Frecuencias, ocupación, gemelo |
| Constelación IQ | Nube de puntos I/Q; su forma delata la modulación (FM, FSK…) | Visual 3 |
| S-meter | Medidor de fuerza de señal en vivo | Visual 6, orientar antena |
| Ocupación | % del tiempo/mediciones en que una banda está activa | Visual 5 |
| Mapa de calor | Banda × hora con color por potencia media | Visual 2 |
| Radar de frecuencias | Círculo log 24–1766 MHz; ángulo = frecuencia, radio = potencia | Visual 4 y localhost 3D |
| Terreno 3D | Frecuencia × tiempo × potencia como relieve isométrico | Live 3D menú 43 / tecla `g` |
| Capa | Un barrido del live 3D registrado con hora, banda y pico | `capturas/live3d-registro.csv` |
| Línea base | Comportamiento normal del entorno (mediana por frecuencia) | Gemelo digital menú 42 |
| Anomalía | Señal nueva, que subió ≥12 dB o que desapareció vs la base | Gemelo digital menú 42 |
| Gemelo digital RF | Reconstrucción del entorno electromagnético desde mediciones | Menú 42, `capturas/gemelo-entorno.json` |
| Huella espectral | Firma de un lugar: frecuencias, potencias y horarios típicos | Registro + mapa + gemelo |

## Bandas y servicios

| Término | Qué es | Uso en el panel |
|---|---|---|
| FM comercial | 88–108 MHz, radio broadcast; sirve para calibrar PPM | Calibración 35, sintonizador 36 |
| Aviación VHF | 118–137 MHz, comunicaciones aéreas AM | Etiqueta en frecuencias/mapa |
| 2 m / 70 cm | Bandas de radioaficionado 144–148 y 430–440 MHz | Etiqueta; recibir es libre, transmitir requiere licencia |
| ISM 433 / 868 / 915 | Bandas libres de sensores, mandos, LoRa/ELRS (MX: 915) | Registro de dispositivos 39, ELRS |
| GSM850/900, LTE 700 | Telefonía celular (solo se mide energía, no se decodifica) | Ocupación, mapa |
| ADS-B 1090 | Posición de aviones; se decodifica con dump1090 | Menú 19, visual 7 (mapa ASCII) |
| FRS/GMRS | Radios de mano 462/467 MHz | Etiqueta en ocupación |
| NFC 13.56 MHz | Tags cercanos; el dongle NO llega (empieza en 24 MHz) | Menú 40: lo lee el teléfono (kit Termux) y se sincroniza |
| ELRS / Crossfire | Enlaces de control de drones FPV en 915 MHz (MX) | Paso ELRS de perfiles, ocupación 915 |

## Herramientas externas

| Término | Qué es | Uso en el panel |
|---|---|---|
| rtl_power | Barrido de potencia por frecuencia | Espectro, live, 3D, calibración, S-meter |
| rtl_tcp | Servidor que comparte el dongle por red (127.0.0.1:1234) | Scripts del kit; el panel lo arranca/libera solo |
| rtl_433 | Decodifica sensores/mandos 433/868/915 | Menú 39 registro de dispositivos |
| rtl_fm | Demodula FM a audio | Sintonizador 36 en banda FM |
| rtl_sdr | Captura IQ cruda (.cu8) | Constelación visual 3 |
| dump1090 | Decodifica ADS-B | Menú 19, mapa visual 7 |
| airodump-ng / aireplay-ng | Captura WiFi / inyección dirigida | Escáner, handshake |
| mdk4 | Beacon spam / probe flood | Menú 12–13, solo redes propias |
| bettercap | Evil Portal / Karma, BLE | Menú 14, solo redes propias |
| SDRangel | Receptor SDR gráfico completo (espectro, ADS-B, satélites) | Lanzador menú 45; ocupa el dongle |
| Termux | Terminal Linux en Android; kit RF del teléfono | Cliente remoto, NFC, registro con GPS |

## Del propio panel

| Término | Qué es | Uso en el panel |
|---|---|---|
| Perfil | Secuencia automática de pasos con parámetros guardados | Menús 24–27, teclas 1–4, dashboard por ejecución |
| Dashboard por ejecución | Vista en vivo de un perfil: pasos, timeout, solo/todas | Teclas 1–4; `q` aborta, `s` salta, `+`/`-` timeout |
| Timeout de paso | Límite de segundos por paso (0 = sin límite) | Config `timeout_paso`, CLI `--timeout` |
| Control remoto | Servidor LAN con token y lista blanca de acciones | `python3 main.py servidor`, puerto 8765 |
| Autodescubrimiento | Baliza UDP 8766 para que el teléfono encuentre la PC | Cliente `buscar` / `emparejar` |
| Emparejamiento | Código de 6 dígitos, 10 min, un solo uso, entrega el token | Cliente Termux `emparejar <código>` |
| Localhost 3D | Web local con terreno 3D, KPI, radar y listado live | Menú 44, http://127.0.0.1:8770/ |
| Registro continuo | Cada capa del live 3D guardada en CSV al momento | `capturas/live3d-registro.csv` |
| Identificadores | Etiquetas [MHz servicio dB] y modelo#id de dispositivos | Live 3D tecla `g`, localhost 3D |
| Autoprueba | Verificación sin hardware de la lógica del panel | `python3 main.py probar` → TODO VERDE |

## Archivos del repo

| Archivo | Qué guarda |
|---|---|
| `panel/panel-pc.py` | El panel completo (menú, TUI, visuales, live, 3D, web) |
| `panel/remoto.py` | Servidor de control remoto LAN |
| `termux/cliente-remoto.py` | Cliente Android/Termux del control remoto |
| `panel/registro-entorno-rf.py` | Barridos del entorno (CSV con GPS en Termux) |
| `panel/exposicion-rf.py` | Estimación de exposición RF por banda |
| `panel/elrs-crossfire-rtl.py` | Vigilancia ELRS/Crossfire 915 |
| `panel/panel-pc-config.json` | Configuración local (no se sube; lleva el token remoto) |
| `panel/capturas/` | Salidas: CSV, logs, mapa HTML, gemelo JSON |
| `docs/GUIA-KALI-USB-HP205.md` | Guía Kali en USB sin tocar el disco |
| `docs/PRIMERA-NOCHE-HP205.md` | Secuencia de primera prueba con hardware |
| `docs/GLOSARIO.md` | Este archivo |

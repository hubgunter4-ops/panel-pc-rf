# Panel PC RF

Panel multimodal de terminal tipo btop para la HP 205 All-in-One (Kali/Ubuntu),
integrando la tarjeta WiFi Ralink RT3290 y el dongle SDR RTL2832U (R828D).

Interfaz multipanel en vivo (curses, sin dependencias): CPU por núcleo con
gráfica, memoria, discos, red, procesos, panel WiFi con comprobador de driver,
panel SDR con comprobador de driver, Bluetooth, herramientas y perfiles
automáticos de ejecución con parámetros preestablecidos.

## Estructura

```
panel-pc-rf/
├── main.py                  punto de entrada: crea carpetas y ejecuta el panel
├── panel/
│   ├── panel-pc.py          el panel completo (TUI + menú clásico + perfiles)
│   ├── remoto.py            servidor de control remoto para Android
│   ├── panel-pc-config.json configuración y perfiles (se genera al primer uso)
│   └── capturas/            salidas, historiales e informes (se genera sola)
├── termux/
│   └── cliente-remoto.py    cliente Android/Termux del control remoto
└── docs/
    ├── GUIA-KALI-USB-HP205.md   Kali en USB sin tocar Windows, fases 0-7
    └── PRIMERA-NOCHE-HP205.md   secuencia de la primera noche con el panel
```

## Uso

```bash
python3 main.py              # interfaz multipanel (TUI)
python3 main.py menu         # menú ASCII clásico
python3 main.py estado       # foto del hardware y herramientas
python3 main.py drivers      # comprobadores de driver por panel
python3 main.py instalar     # instala herramientas (apt, Kali/Ubuntu)
python3 main.py perfiles     # lista los perfiles automáticos
python3 main.py perfil <nombre>
python3 main.py probar       # autoprueba sin hardware
```

Teclas en la TUI: `q` salir · `1-4` perfiles · `i` instalar · `d` drivers ·
`m` monitor on/off · `e` espectro SDR · `w` escáner WiFi · `c` cascada SDR ·
`r` refrescar.

## Qué incluye

- Escáner WiFi en vivo, captura de handshake dirigida con aviso, beacon
  spam/probe flood (mdk4), Evil Portal/Karma (bettercap), mapa de canales e
  historial de redes en CSV.
- Espectro SDR en cascada, ADS-B 1090 MHz (dump1090), escucha FM con audio,
  decodificador rtl_433, calibrador PPM integrado y grabación IQ.
- Perfiles automáticos multimodales (WiFi + SDR) con parámetros
  preestablecidos en `panel/panel-pc-config.json`, programador de perfiles,
  notificaciones Telegram/ntfy, informe de sesión en Markdown y
  sincronización de CSV con el kit Termux.
- Instalador de herramientas para Kali y Ubuntu que detecta la distro y
  escribe la blacklist del driver DVB (`dvb_usb_rtl28xxu`) para el dongle.

## Control remoto desde Android

En la PC:

```bash
python3 main.py servidor
```

Muestra la URL local, el token y un código de emparejamiento de 6 dígitos
(válido 10 minutos; si caduca, reinicia el servidor para uno nuevo).
El servidor se anuncia solo en la red local (beacon UDP puerto 8766).

El cliente vive en `termux/cliente-remoto.py`. Para tenerlo en el teléfono,
clona el repo en Termux o copia ese archivo suelto a tu carpeta de Termux
(por ejemplo, descárgalo y luego `cp ~/storage/downloads/cliente-remoto.py .`
tras `termux-setup-storage`). Ya con el cliente en Termux basta:

```bash
python3 cliente-remoto.py emparejar <codigo> [nombre]
python3 cliente-remoto.py buscar      # encuentra el panel sin teclear IP
python3 cliente-remoto.py sesiones    # sesiones conectadas y su estado
```

O desde el teléfono, en la misma red WiFi, abre esa URL en el navegador
(botones de acciones) o usa el cliente Termux:

```bash
python3 cliente-remoto.py configurar <ip-de-la-pc> <token>
python3 cliente-remoto.py estado
python3 cliente-remoto.py perfil reconocimiento
python3 cliente-remoto.py monitor on
python3 cliente-remoto.py subir registro-entorno-rf.csv
python3 cliente-remoto.py bajar historial-redes.csv
```

Si el router le cambia la IP a la PC, el cliente lo nota al fallar la
conexión, vuelve a buscar el panel por el beacon, actualiza su
configuración y reintenta solo; no hay que re-emparejar.

Acciones permitidas (lista blanca, sin shell libre): estado, drivers,
perfiles, perfil, monitor on/off, escáner WiFi, espectro, historial e
informe, más subida/bajada de CSV a `panel/capturas/`. Token obligatorio en
cada petición y registro de acciones en `capturas/remoto.log`. Solo red
local: no lo expongas a internet.

## Requisitos

- Python 3 (solo biblioteca estándar).
- Kali o Ubuntu para las herramientas WiFi/SDR; el panel degrada con avisos
  claros donde falta hardware o paquetes.
- Tarjeta WiFi con modo monitor (probado en diseño para Ralink RT3290,
  driver `rt2800pci`) y dongle RTL2832U para la parte SDR.

## Aviso

Todo se usa solo en redes y dispositivos propios o con permiso explícito.

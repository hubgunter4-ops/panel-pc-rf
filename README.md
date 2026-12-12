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

### En la PC (HP 205)

```bash
cd ~/panel-pc-rf && git pull
python3 main.py servidor
```

Muestra la URL local, el token y un código de emparejamiento de 6 dígitos
(válido 10 minutos; si caduca, reinicia el servidor para uno nuevo).
El servidor se anuncia solo en la red local (beacon UDP puerto 8766).

### Llevar el cliente al teléfono (elige una de las dos)

**Opción A — clonar el repo en Termux:**

```bash
pkg install git python
git clone https://github.com/hubgunter4-ops/panel-pc-rf.git
cd panel-pc-rf/termux
```

**Opción B — copiar el archivo suelto:**

Descarga `cliente-remoto.py` al teléfono y en Termux:

```bash
termux-setup-storage    # solo la primera vez
cp ~/storage/downloads/cliente-remoto.py .
```

### Emparejar y usar (misma red WiFi)

```bash
python3 cliente-remoto.py emparejar <codigo> [nombre]
python3 cliente-remoto.py buscar      # encuentra el panel sin teclear IP
python3 cliente-remoto.py sesiones    # sesiones conectadas y su estado
python3 cliente-remoto.py estado
python3 cliente-remoto.py perfil reconocimiento
python3 cliente-remoto.py monitor on
python3 cliente-remoto.py subir registro-entorno-rf.csv
python3 cliente-remoto.py bajar historial-redes.csv
```

También puedes abrir la URL que muestra el servidor en el navegador del
teléfono y usar los botones de acciones, o configurar a mano con
`python3 cliente-remoto.py configurar <ip-de-la-pc> <token>`.

Si el router le cambia la IP a la PC, el cliente lo nota al fallar la
conexión, vuelve a buscar el panel por el beacon, actualiza su
configuración y reintenta solo; no hay que re-emparejar.

## Dashboard por ejecución

Cada perfil corre con su propio dashboard en vivo dentro del panel
(teclas 1-4): eliges **todas las opciones o solo una**, el **timeout por
paso** (config `timeout_paso`, 0 = sin límite; cada paso puede traer su
propio `timeout`), y durante la corrida ves estado, tiempo y resultado
de cada paso. Teclas en vivo: `q` abortar, `s` saltar el paso actual,
`+`/`-` timeout ±30 s. También por terminal y menú clásico:

```bash
python3 main.py perfil vigilancia --solo 3 --timeout 60 --si
python3 main.py perfil entorno_rf --timeout 0 --si   # sin límite
```

Los pasos SDR (registro, exposición, ELRS) arrancan `rtl_tcp` solos si
no responde, en vez de fallar con *connection refused* (Errno 111).

Acciones permitidas (lista blanca, sin shell libre): estado, drivers,
perfiles, perfil, monitor on/off, escáner WiFi, espectro, historial e
informe, más subida/bajada de CSV a `panel/capturas/`. Token obligatorio en
cada petición y registro de acciones en `capturas/remoto.log`. Solo red
local: no lo expongas a internet.

## Modos visuales RTL y entorno

Todos se abren desde el menú clásico, la TUI (teclas entre paréntesis),
la línea de comandos o el control remoto. Los que miden necesitan el
dongle conectado; los que leen registros (mapa, gemelo, calor, radar,
ocupación, NFC) funcionan con los CSV ya guardados.

| Modo | Menú | TUI | Comando | Remoto |
|---|---|---|---|---|
| Frecuencias del entorno | 34 | `f` | `python3 main.py frecuencias` | acción `frecuencias` |
| Calibración RTL (PPM) | 35 | `k` | `python3 main.py calibracion` | acción `calibracion` |
| Sintonizador por frecuencia | 36 | `s` | `python3 main.py sintonizar [MHz]` | acción `sintonizar` |
| Visuales RTL (submenú) | 37 | `v` | `python3 main.py visual <nombre>` | — |
| Dashboard modo live | 38 | `l` | `python3 main.py live` | — |
| Registrar dispositivos RTL | 39 | — | `python3 main.py dispositivos registrar [seg]` | acción `dispositivos` (listado) |
| Registro NFC (vía teléfono) | 40 | — | `python3 main.py nfc` | acción `nfc` |
| Mapa de señales del entorno | 41 | — | `python3 main.py mapa` | acción `mapa` |
| Gemelo digital RF | 42 | — | `python3 main.py gemelo` | acción `gemelo` |
| Live 3D continuo | 43 | `g` | `python3 main.py live3d` | — |
| Localhost visual 3D + listado live | 44 | — | `python3 main.py web3d` | — |
| Lanzar SDRangel | 45 | — | `python3 main.py sdrangel` | — |
| TODO 3D en una terminal | 46 | — | `python3 main.py todo3d` | — |

**Para ver el 3D sin pelear con el orden, usa `python3 main.py todo3d`**
(o el menú 46): levanta el servidor en `http://127.0.0.1:8770/`, abre el
navegador y corre el live 3D que alimenta el registro, todo desde una sola
terminal. Con `q` se apaga todo. Las opciones 43 (`live3d`, solo medir) y
44 (`web3d`, solo servir) siguen existiendo por separado; el 127.0.0.1 no
se «inicia», es la dirección que se abre en el navegador cuando el servidor
ya corre. El comando `servidor` es otra cosa: el control remoto desde
Android (puerto 8765), no hace falta para el 3D.

Las visuales del submenú 37 (o `visual <nombre> [MHz]`):

- `cascada`: cascada en color con max-hold por banda.
- `calor`: mapa de calor banda × hora desde el registro RF.
- `constelacion`: nube IQ de una frecuencia (número del listado o MHz).
- `radar`: frecuencias recibidas en círculo log 24–1766 MHz.
- `ocupacion`: barras de ocupación por servicio.
- `smeter`: medidor de señal en vivo para orientar la antena.
- `adsb`: mapa ASCII de aviones (lee el `aircraft.json` de dump1090).

En el dashboard live y en el live 3D, `b` cambia de banda (FM/433/868/915/GSM) y `q` sale.
El live 3D registra cada capa en `capturas/live3d-registro.csv`
(fecha, banda, pico y media) y adapta las capas visibles al alto de la terminal.
El mapa genera además `capturas/mapa-senales.html` y el gemelo guarda
`capturas/gemelo-entorno.json` con la línea base y las anomalías.

## Requisitos

- Python 3 (solo biblioteca estándar).
- Kali o Ubuntu para las herramientas WiFi/SDR; el panel degrada con avisos
  claros donde falta hardware o paquetes.
- Tarjeta WiFi con modo monitor (probado en diseño para Ralink RT3290,
  driver `rt2800pci`) y dongle RTL2832U para la parte SDR.

## Aviso

Todo se usa solo en redes y dispositivos propios o con permiso explícito.

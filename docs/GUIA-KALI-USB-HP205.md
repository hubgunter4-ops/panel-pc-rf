# Guía: Kali Linux en USB para la HP 205

Objetivo: correr en tu PC HP 205 (All-in-One) las herramientas WiFi/BLE
equivalentes a las del firmware ESP32-DIV, usando la tarjeta WiFi +
Bluetooth Realtek integrada. Sin instalar nada en el disco: Kali arranca
desde el USB en modo **live** y tu Windows queda intacto.

Regla de oro: todo esto se usa solo en redes y dispositivos tuyos o con
permiso explícito de quien los administra.

---

## Fase 0 — Qué necesitas

- [ ] Una memoria USB de **8 GB mínimo** (16 o 32 GB si quieres
      persistencia, ver Fase 7). **Se borra por completo.**
- [ ] Respaldo de lo que tenga el USB.
- [ ] La ISO **live** de Kali para amd64, de kali.org (Fase 1).
- [ ] Rufus (gratis, rufus.ie) en Windows para grabar el USB.

Puerta de salida: USB vacío o respaldado, listo para grabar.

## Fase 1 — Descargar y verificar Kali

1. Entra a **kali.org → Get Kali → Live Boot** y descarga la imagen
   `kali-linux-AAAA.N-live-amd64.iso` (la serie actual es 2026.x).
   Nota: desde la 2025.4 la imagen Live se distribuye por BitTorrent
   por el tamaño; el enlace de torrent está en la misma página.
2. Verifica la descarga con el SHA256 publicado en la página:
   en Windows, en PowerShell:
   `Get-FileHash .\kali-linux-*-live-amd64.iso -Algorithm SHA256`
   y compara con el valor de kali.org. Si no coincide, vuelve a bajar.

Puerta de salida: ISO descargada y hash verificado.

## Fase 2 — Crear el USB booteable

1. Conecta el USB. Abre **Rufus**.
2. *Dispositivo*: tu USB. *Elección de arranque*: la ISO de Kali.
3. Pulsa **EMPEZAR**. Si Rufus pregunta el modo de escritura, elige
   **Escribir en modo imagen DD** (es el que pide Kali).
4. Acepta el aviso de borrado y espera a que termine (varios minutos).

Alternativa: **Ventoy** — lo instalas una vez en el USB y luego solo
copias la ISO como archivo. Sirve si quieres llevar varias ISOs.

Puerta de salida: Rufus dice "LISTO" y el USB tiene las particiones de Kali.

## Fase 3 — Arrancar la HP 205 desde el USB

1. Apaga la PC, conecta el USB y enciéndela pulsando **F9** varias
   veces: sale el menú de arranque de HP.
2. Elige el USB (puede aparecer como *UEFI: [marca del USB]*).
3. Si no aparece o no arranca: entra a la BIOS con **F10** →
   *Boot Options* → activa **USB Boot** y, si hace falta, desactiva
   **Secure Boot** (Kali trae firma válida, pero algunas HP se ponen
   estrictas). Guarda con F10 y repite el paso 1.
4. En el menú de Kali elige **Live** (la primera opción). No elijas
   *Install*: eso sí toca el disco.

Puerta de salida: escritorio de Kali en pantalla, sin haber instalado nada.

## Fase 4 — Primer arranque

- Usuario y contraseña del live: **kali / kali**.
- Todo lo que hagas se pierde al apagar, salvo que configures
  persistencia (Fase 7). El disco de Windows no se toca.
- Conéctate a tu WiFi desde el icono de red para tener internet
  (hará falta si quieres actualizar o instalar algo extra).

Puerta de salida: sesión iniciada y WiFi conectado.

## Fase 5 — Identificar tu tarjeta y probar modo monitor

Esto decide qué herramientas van a funcionar de verdad. En una terminal:

```bash
lspci | grep -i network        # qué chip WiFi traes (Realtek modelo)
iw list | grep -A 10 "Supported interface modes"   # busca "monitor"
sudo airmon-ng start wlan0     # pone la tarjeta en modo monitor
sudo aireplay-ng --test wlan0mon   # prueba de inyección
sudo airmon-ng stop wlan0mon   # regresa a modo normal
```

Qué esperar según el chip (las HP 205 traen Realtek de varias generaciones):

| Chip típico | Modo monitor | Inyección |
|---|---|---|
| RTL8821CE / RTL8822CE (G4/G8, WiFi ac) | Sí, con driver rtw88 | Irregular |
| RTL8723BE (modelos b/g/n) | Sí | Limitada |
| Ralink/MediaTek (algunas G1/G2) | Sí | Buena |

**Tu tarjeta (verificado 2026-12-11): Ralink RT3290 1T/1R PCIe.**
Buena noticia: es de las que mejor se llevan con Kali. Driver `rt2800pci`
incluido en el kernel, modo monitor e inyección funcionando, y modo AP
para portal/Karma. Límites: solo banda 2.4 GHz (no ves redes 5 GHz) y
una sola antena (1T/1R), así que alcance y velocidad son modestos.
El punto débil es su Bluetooth integrado: en Linux suele fallar o ni
aparecer. Compruébalo con `bluetoothctl list`; si no sale ningún
controlador, lo BLE se queda en el teléfono/ESP32 y la PC se dedica
a WiFi, que es donde esta tarjeta rinde.

Si `iw list` no muestra `monitor`, el escaneo normal y BLE siguen
funcionando, pero deauth/captura de handshake quedan fuera con esa
tarjeta; la salida sería un adaptador USB WiFi con chip Atheros o
MediaTek MT7612U, que son los clásicos para esto.

Puerta de salida: sabes tu chip y si el modo monitor + inyección pasan.

## Fase 6 — Equivalencias con la lista del ESP32-DIV

Todo sobre **tu propia red** para practicar:

| Herramienta DIV | En Kali | Comando de arranque |
|---|---|---|
| Escáner WiFi | airodump-ng | `sudo airodump-ng wlan0mon` |
| Escáner ARP | arp-scan / nmap | `sudo arp-scan --localnet` |
| Escáner WPS | wash (reaver) | `sudo wash -i wlan0mon` |
| Deauth | aireplay-ng | `sudo aireplay-ng --deauth 5 -a <MAC_AP> wlan0mon` |
| Detector de deauth | Kismet / Wireshark | `sudo kismet -c wlan0mon` |
| Beacon spammer | mdk4 | `sudo mdk4 wlan0mon b` |
| Flood de probes | mdk4 | `sudo mdk4 wlan0mon p` |
| Evil Portal | bettercap / hostapd + portal | `sudo bettercap -iface wlan0` |
| Ataque Karma | bettercap / hostapd-mana | módulo `wifi.ap` de bettercap |
| Monitor + handshake | airodump-ng | `sudo airodump-ng -c <canal> --bssid <MAC_AP> -w captura wlan0mon` |
| PMKID | hcxdumptool | `sudo hcxdumptool -i wlan0mon -o captura.pcapng` |
| Escáner BLE | bluetoothctl / bettercap | `bluetoothctl scan on` |
| BLE spam | bettercap / herramientas BLE | módulo `ble.recon` de bettercap |
| Wardriving | Kismet | `sudo kismet -c wlan0mon` (GPS USB si quieres coordenadas) |

Notas honestas:
- Deauth, beacon spam, evil portal y karma necesitan inyección
  funcionando (Fase 5). Sin inyección, te quedas con escaneo,
  monitor y captura pasiva, que ya es bastante para aprender.
- El BLE spam de la PC es más limitado que el del ESP32: el
  Bluetooth integrado sirve para escanear y conectar, no todo el
  spam de anuncios sale igual.

## Fase 7 — Persistencia (opcional)

Para que Kali guarde cambios, capturas y ajustes entre arranques:

1. En el USB ya grabado, crea una partición ext4 en el espacio libre
   (con GParted desde el propio Kali live) y etiquétala `persistence`.
2. Móntala y crea el archivo `persistence.conf` con la línea `/ union`.
3. Arranca eligiendo **Live USB Persistence** en el menú de Kali.

Con un USB de 32 GB queda espacio de sobra para capturas.

## Lo que la PC no puede (y ya tienes cubierto)

- **Sub-GHz**: sin CC1101 no hay transmisión; en recepción ya tienes
  tu RTL-SDR con el kit de Termux (433/868/915).
- **NFC**: el teléfono con tu registro NFC.
- **Infrarrojo y espectro 2.4 GHz NRF24**: hardware dedicado, fuera
  de la PC.

## Checklist final

- [ ] ISO live verificada por SHA256
- [ ] USB grabado en modo DD
- [ ] Kali arranca con F9 sin tocar el disco
- [ ] Chip WiFi identificado
- [ ] Modo monitor probado (`airmon-ng` + `aireplay-ng --test`)
- [ ] Primera captura en tu propia red guardada

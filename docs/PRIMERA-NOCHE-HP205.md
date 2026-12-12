# Primera noche HP 205 — secuencia corta (RT3290 + RTL2832 + Panel v3)

Objetivo: en una sola sesión, probar con hardware real lo que hoy solo
está verificado con autoprueba sintética (43/43). Solo en tu red y
dispositivos propios.

## 0. Antes de arrancar
- [ ] USB de Kali listo (ver `GUIA-KALI-USB-HP205.md`, Fases 0-2)
- [ ] Carpeta `kali-usb-hp205/` copiada a un segundo USB o al escritorio
      del live: trae `panel-pc.py`, su README y esta checklist
- [ ] Dongle RTL2832 a la mano

## 1. Arranca y entra
1. HP 205 apagada, USB conectado → enciende pulsando **F9**
2. Elige el USB → menú de Kali → **Live** (no *Install*)
3. Usuario/contraseña del live: **kali / kali**
- [ ] Escritorio de Kali visible, Windows intacto

## 2. Foto del hardware (1 comando)
```bash
python3 panel-pc.py estado
python3 panel-pc.py drivers
```
Qué debe salir:
- WiFi: chip Ralink RT3290, driver `rt2800pci`, monitor y AP soportados
- SDR: dongle `0bda:2838` por USB, blacklist DVB presente, `rtl-sdr`
- BT: si no aparece controlador, es lo esperado en la RT3290;
  lo BLE se queda en el teléfono

## 3. Instala herramientas (si faltan)
```bash
python3 panel-pc.py instalar
```
- [ ] Instala aircrack-ng, mdk4, kismet, bettercap, rtl-sdr, rtl_433,
      dump1090-mutability, alsa-utils y escribe la blacklist del DVB
- [ ] Desconecta y reconecta el dongle para que surta efecto

## 4. Primera prueba WiFi en vivo
1. `python3 panel-pc.py` → tecla **m** (modo monitor) o menú clásico
2. Tecla **w**: escáner en vivo con tabla de redes
- [ ] Ves tu red en 2.4 GHz (la RT3290 no ve 5 GHz: es el límite normal)

## 5. Primera prueba SDR
1. Calibra PPM una vez: opción **22** del menú clásico
2. Tecla **c** en la TUI: cascada en vivo; o menú → espectro FM (15)
- [ ] Se ve el espectro y picos de FM; el PPM queda guardado en config

## 6. Cierre de la noche
- [ ] Menú clásico opción **30**: informe de sesión en Markdown
- [ ] Pásame la salida de `estado` y `drivers`: con eso te digo qué
      quedó listo y qué falta, sin adivinar

## Si algo falla
- **No arranca el USB**: BIOS con F10 → USB Boot activo, Secure Boot fuera
- **Dongle no aparece**: `lsusb` debe mostrar `0bda:2838`; si el DVB
  lo bloquea, el panel SDR lo marca [FALLO] con el arreglo
- **Sin modo monitor**: `iw list` debe listar `monitor`; si no,
  el panel WiFi lo marca y revisamos el driver antes de seguir

# Evidencia — NiceMCU Media OS 1.1 en Panel Tkinter (2026-12-24)

## Antes
- Media OS 1.0: visor JPG + MJPEG, sin unzip en placa; panel sin herramienta de flasheo.

## Ahora
- **Firmware 1.1 con UNZIP dentro del SO**: tocar un `.zip` en `/media` lo
  descomprime a `/media/<nombre>/` en la SD. Stored + deflate (tinfl ROM),
  CRC32 verificado por archivo, anti path-traversal, sin zip64/cifrado.
  Fuente: `nicemcu-media-os/src/main.cpp`.
- **Panel Tkinter**, pestaña «NiceMCU Media OS»: firmware incluido
  (base64 en `panel/firmware/`, SHA verificado al reconstruir), unzip de
  ZIP externo, respaldo completo 4 MB y flasheo esptool con confirmación
  y selector de puerto. Lógica en `panel/nicemcu_media.py`.

## Verificación
- PlatformIO `pio run`: SUCCESS. Flash 401,604 B (12.8%), RAM 81,204 B (24.8%).
- SHA-256 merged.bin: `93e69196bb4c1b6a9430213585ca249db85bfd988ac164a66b2da5ad50d56e4a`
- `python3 panel/nicemcu_media.py`: self-test OK (unzip, traversal rechazado,
  comandos respaldo/flasheo).
- Firmware incluido reconstruido desde base64: SHA coincide.
- `py_compile` panel + módulo: OK.
- **No se flasheó ninguna placa**; sin probar en hardware real.

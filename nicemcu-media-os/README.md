# Frijol Media OS 1.1 — NiceMCU_32S

SO/firmware multimedia para ESP32 clásico (sin PSRAM), ST7789 240×320, CST816D, SD exFAT.

## Qué hace
- Menú táctil de archivos en `/media` de la SD.
- Visor JPG/JPEG (320×240 recomendado).
- Reproductor de video **MJPEG** a ~12 fps, tocar pantalla o BOOT para salir.
- **UNZIP en placa**: toca un `.zip` en `/media` y se descomprime a `/media/<nombre>/` (stored + deflate, CRC32 verificado, anti path-traversal; sin zip64 ni cifrado).
- Conversor en PC: MP4/MOV/MKV/WebM → `.mjpeg`; PNG/JPG → `.jpg` 320×240.

## Honesto sobre MP4
**MP4/H.264 no se reproduce directo** en un ESP32 clásico sin PSRAM: no hay decodificador H.264 por hardware ni RAM suficiente. Por eso el MP4 se convierte antes en la PC a MJPEG (cada frame es un JPG). Sin audio en v1.

## Uso
1. En la PC: `python3 tools/convertir.py video.mp4 foto.png` (requiere ffmpeg).
2. Copia la carpeta `media/` resultante a la raíz de la SD. **No formatees la SD**: exFAT tal cual.
3. Flashea (ver abajo), enciende, toca un archivo; tocar de nuevo o BOOT lo abre.

## ⚠️ Antes de flashear
Flashear **reemplaza Marauder/Bruce** en la placa. Haz respaldo completo primero
(`esptool.py read_flash 0x0 0x400000 respaldo.bin`) para poder volver.

```bash
esptool.py --chip esp32 --port /dev/ttyUSB0 write_flash 0x0 frijol-media-os-merged.bin
```

## Estado
- Compilado en verde: Flash 401,604 bytes (12.8%), RAM 81,204 bytes (24.8%).
- SHA-256 merged: `93e69196bb4c1b6a9430213585ca249db85bfd988ac164a66b2da5ad50d56e4a`
- **Sin probar en placa real**: orientación táctil y colores se confirman al primer arranque.
- Ejemplo en `sd-ejemplo/media/` (prueba.jpg + prueba.mjpeg).

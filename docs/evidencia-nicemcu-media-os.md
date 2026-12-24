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

## Corrección visibilidad pestaña (2026-12-24, reporte Manuel «no se ve»)
- **Causa:** la pestaña sí estaba en `main` (`fd4f2b2`, blob `124da4f`),
  pero era la 7ª con etiquetas largas («Filtro rtl_433: un sensor»,
  «Calibrar ganancia / ruido»…): `ttk.Notebook` no desplaza pestañas y
  NiceMCU Media OS quedaba cortada fuera de pantalla en ventanas
  <1280 px o con fuente más grande. A 1280 px apenas cabía al borde.
- **Arreglo en `panel/panel_rf_tkinter.py`:**
  - Etiquetas cortas (`TAB_LABELS`): Panel RF / Filtro rtl_433 /
    Calibrar / Escaneo / Automatización / Historial / NiceMCU Media OS,
    padding y fuente de pestaña reducidos. Self-test exige que la
    pestaña exista y que el total de etiquetas quepa (≤90 caracteres).
  - Botón «▶ NiceMCU Media OS» en el encabezado, siempre visible,
    salta directo a la pestaña.
  - Arranque directo: `python3 main.py tkinter --media`
    (o `python3 panel/panel_rf_tkinter.py --media`).
  - Botones de la pestaña en su propia fila con etiquetas cortas:
    «2) Flashear Media OS» ya no se sale a 1024 px.
- **Verificación (Xvfb, ventana real):** a 1024×700 y a 880×600 las
  7 pestañas responden al barrido `identify tab` (índices 0–6),
  `--media` abre con NiceMCU Media OS seleccionada, captura revisada.
  `--self-test` OK, `nicemcu_media.py` self-test OK, `py_compile` OK.
- En la HP 205: `git pull` y `python3 main.py tkinter --media`.

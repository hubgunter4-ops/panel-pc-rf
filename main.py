#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py — Punto de entrada del Panel PC RF.

Crea las carpetas de trabajo que el panel necesita (capturas/) y ejecuta
panel/panel-pc.py pasándole los argumentos tal cual.

Uso:
  python3 main.py              interfaz multipanel (TUI)
  python3 main.py menu         menú ASCII clásico
  python3 main.py estado       foto del hardware y herramientas
  python3 main.py drivers      comprobadores de driver por panel
  python3 main.py instalar [--si]   instala herramientas (apt)
  python3 main.py perfiles     lista los perfiles automáticos
  python3 main.py perfil <nombre> [--si]
  python3 main.py probar       autoprueba sin hardware
  python3 main.py servidor     control remoto desde Android (red local)
  python3 main.py todo3d       live 3D + localhost 8770 en una terminal
  python3 main.py tkinter      panel RF Tkinter 433/868/915 + HF
  python3 main.py auto-rf <receta> [--dry-run]   receta de automatización
  python3 main.py auto-rf --auto-lista           lista las recetas

Todo se usa solo en redes y dispositivos propios o con permiso explícito.
"""

import os
import runpy
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PANEL_DIR = os.path.join(BASE, "panel")
PANEL_SCRIPT = os.path.join(PANEL_DIR, "panel-pc.py")
REMOTO_SCRIPT = os.path.join(PANEL_DIR, "remoto.py")
TKINTER_SCRIPT = os.path.join(PANEL_DIR, "panel_rf_tkinter.py")


def preparar_carpetas():
    """Cada parte genera su carpeta correspondiente antes de arrancar."""
    for carpeta in (os.path.join(PANEL_DIR, "capturas"),):
        os.makedirs(carpeta, exist_ok=True)


def main():
    preparar_carpetas()
    if len(sys.argv) > 1 and sys.argv[1] in ("tkinter", "auto-rf"):
        resto = sys.argv[2:]
        if sys.argv[1] == "auto-rf" and resto and not resto[0].startswith("--"):
            resto = ["--auto", resto[0]] + resto[1:]
        if sys.argv[1] == "auto-rf" and "--salida" not in resto:
            resto = resto + ["--salida", os.path.join(PANEL_DIR, "capturas")]
        sys.argv = [TKINTER_SCRIPT] + resto
        runpy.run_path(TKINTER_SCRIPT, run_name="__main__")
        return
    if len(sys.argv) > 1 and sys.argv[1] == "servidor":
        sys.argv = [REMOTO_SCRIPT] + sys.argv[2:]
        runpy.run_path(REMOTO_SCRIPT, run_name="__main__")
        return
    sys.argv = [PANEL_SCRIPT] + sys.argv[1:]
    runpy.run_path(PANEL_SCRIPT, run_name="__main__")


if __name__ == "__main__":
    main()

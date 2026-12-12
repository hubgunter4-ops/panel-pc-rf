#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cliente-remoto.py — Cliente Termux del control remoto del Panel PC RF.

Ejecuta acciones del panel en la HP 205 (Ubuntu) desde Android y
sincroniza los CSV del kit Termux con la carpeta capturas/ de la PC.

Primera vez (en Termux):
  python3 cliente-remoto.py configurar 192.168.1.50 <token>
  (la IP y el token los muestra `python3 main.py servidor` en la PC)

Uso:
  python3 cliente-remoto.py estado
  python3 cliente-remoto.py drivers
  python3 cliente-remoto.py perfiles
  python3 cliente-remoto.py perfil reconocimiento
  python3 cliente-remoto.py monitor on|off
  python3 cliente-remoto.py escaner [segundos]
  python3 cliente-remoto.py espectro [fm|433|868|915|gsm]
  python3 cliente-remoto.py historial
  python3 cliente-remoto.py informe
  python3 cliente-remoto.py subir registro-entorno-rf.csv
  python3 cliente-remoto.py bajar historial-redes.csv

La configuración queda en ~/.panel-remoto.json (host, puerto, token).
Solo biblioteca estándar.
"""

import json
import os
import sys
import urllib.error
import urllib.request

RUTA_CFG = os.path.expanduser("~/.panel-remoto.json")


def cargar_cfg():
    try:
        with open(RUTA_CFG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def pedir(cfg, ruta, datos=None, crudo=None):
    url = f"http://{cfg['host']}:{cfg.get('puerto', 8765)}{ruta}"
    req = urllib.request.Request(url)
    req.add_header("X-Token", cfg.get("token", ""))
    cuerpo = crudo
    if datos is not None:
        cuerpo = json.dumps(datos).encode("utf-8")
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=cuerpo, timeout=180) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except OSError as e:
        print(f"[!] Sin conexión con {url}: {e}")
        print("    ¿Está corriendo `python3 main.py servidor` en la PC "
              "y ambos en la misma red WiFi?")
        return 0, b""


def accion(cfg, nombre, params=None):
    codigo, cuerpo = pedir(cfg, "/api/accion",
                           {"accion": nombre, "params": params or {}})
    if not codigo:
        return 1
    try:
        datos = json.loads(cuerpo)
    except ValueError:
        print(cuerpo.decode("utf-8", "ignore"))
        return 1
    print(datos.get("salida") or datos.get("error") or datos)
    return 0 if codigo == 200 else 1


def main(argv):
    if len(argv) > 1 and argv[1] == "configurar":
        if len(argv) < 4:
            print("Uso: cliente-remoto.py configurar <ip-de-la-pc> <token> [puerto]")
            return 2
        cfg = {"host": argv[2], "token": argv[3],
               "puerto": int(argv[4]) if len(argv) > 4 else 8765}
        with open(RUTA_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        print(f"Guardado en {RUTA_CFG}: {cfg['host']}:{cfg['puerto']}")
        return accion(cfg, "estado")

    cfg = cargar_cfg()
    if not cfg.get("host"):
        print("Primero configura: python3 cliente-remoto.py configurar "
              "<ip-de-la-pc> <token>")
        return 2
    if len(argv) < 2:
        print(__doc__)
        return 2

    cmd = argv[1].lower()
    if cmd in ("estado", "drivers", "perfiles", "historial", "informe"):
        return accion(cfg, cmd)
    if cmd == "perfil" and len(argv) > 2:
        return accion(cfg, "perfil", {"nombre": argv[2]})
    if cmd == "monitor" and len(argv) > 2 and argv[2] in ("on", "off"):
        return accion(cfg, f"monitor_{argv[2]}")
    if cmd == "escaner":
        return accion(cfg, "escaner",
                      {"segundos": int(argv[2]) if len(argv) > 2 else 10})
    if cmd == "espectro":
        return accion(cfg, "espectro",
                      {"banda": argv[2] if len(argv) > 2 else "fm"})
    if cmd == "subir" and len(argv) > 2:
        ruta = argv[2]
        with open(ruta, "rb") as f:
            datos = f.read()
        codigo, cuerpo = pedir(cfg, f"/api/csv/{os.path.basename(ruta)}",
                               crudo=datos)
        print(cuerpo.decode("utf-8", "ignore") if codigo else "")
        return 0 if codigo == 200 else 1
    if cmd == "bajar" and len(argv) > 2:
        nombre = os.path.basename(argv[2])
        codigo, cuerpo = pedir(cfg, f"/api/csv/{nombre}")
        if codigo == 200:
            with open(nombre, "wb") as f:
                f.write(cuerpo)
            print(f"{nombre} descargado ({len(cuerpo)} bytes)")
            return 0
        print(cuerpo.decode("utf-8", "ignore"))
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

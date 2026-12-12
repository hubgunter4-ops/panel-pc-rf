#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cliente-remoto.py — Cliente Termux del control remoto del Panel PC RF.

Ejecuta acciones del panel en la HP 205 (Ubuntu) desde Android y
sincroniza los CSV del kit Termux con la carpeta capturas/ de la PC.

Primera vez (en Termux), con autodetección por red local:
  python3 cliente-remoto.py emparejar <codigo-de-6-digitos>
  (el código lo muestra `python3 main.py servidor` en la PC; el cliente
  encuentra solo la IP escuchando el beacon UDP del panel)

O manual:
  python3 cliente-remoto.py configurar 192.168.1.50 <token>

Uso:
  python3 cliente-remoto.py buscar      busca el panel en la red local
  python3 cliente-remoto.py sesiones    sesiones conectadas al panel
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
Si la IP guardada deja de responder (el router le dio otra a la PC),
el cliente vuelve a buscar el panel por el beacon y reintenta solo.
Solo biblioteca estándar.
"""

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request

RUTA_CFG = os.path.expanduser("~/.panel-remoto.json")
PUERTO_BEACON = 8766


def buscar_panel(segundos=6):
    """Escucha el beacon UDP del panel y devuelve [(ip, puerto, equipo)]."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", PUERTO_BEACON))
    sock.settimeout(1)
    encontrados = {}
    fin = time.time() + segundos
    while time.time() < fin:
        # Consulta activa además del beacon periódico del servidor.
        try:
            sock.sendto(json.dumps({"buscar": "panel-pc-rf"}).encode(),
                        ("255.255.255.255", PUERTO_BEACON))
        except OSError:
            pass
        try:
            datos, (ip, _) = sock.recvfrom(2048)
        except socket.timeout:
            continue
        except OSError:
            break
        try:
            anuncio = json.loads(datos)
        except ValueError:
            continue
        if anuncio.get("servicio") == "panel-pc-rf":
            encontrados[ip] = (ip, int(anuncio.get("puerto", 8765)),
                               anuncio.get("equipo", "?"))
    sock.close()
    return list(encontrados.values())


def cargar_cfg():
    try:
        with open(RUTA_CFG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def guardar_cfg(cfg):
    with open(RUTA_CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f)


def pedir(cfg, ruta, datos=None, crudo=None, _reintento=True):
    url = f"http://{cfg['host']}:{cfg.get('puerto', 8765)}{ruta}"
    req = urllib.request.Request(url)
    req.add_header("X-Token", cfg.get("token", ""))
    req.add_header("X-Cliente", cfg.get("nombre", "android"))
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
        # La IP guardada puede estar vieja (DHCP): rebuscar por el
        # beacon y reintentar una vez con la dirección actual.
        if _reintento:
            print(f"[!] Sin conexión con {url}; buscando el panel "
                  "en la red local…")
            paneles = buscar_panel(segundos=5)
            if paneles:
                ip, puerto, equipo = paneles[0]
                if ip != cfg.get("host") or puerto != cfg.get("puerto", 8765):
                    print(f"    Panel encontrado: {equipo} en {ip}:{puerto} "
                          "(actualizo la configuración)")
                    cfg["host"], cfg["puerto"] = ip, puerto
                    if cfg.get("token"):
                        guardar_cfg(cfg)
                    return pedir(cfg, ruta, datos, crudo, _reintento=False)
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
    if len(argv) > 1 and argv[1] == "buscar":
        print("Buscando el panel en la red local…")
        paneles = buscar_panel(segundos=8) or buscar_panel(segundos=8)
        if not paneles:
            print("No se encontró ningún panel. ¿Está corriendo "
                  "`python3 main.py servidor` y ambos en la misma WiFi?")
            return 1
        for ip, puerto, equipo in paneles:
            print(f"  {equipo}: http://{ip}:{puerto}/")
        cfg = cargar_cfg()
        cfg.update({"host": paneles[0][0], "puerto": paneles[0][1]})
        guardar_cfg(cfg)
        print("Dirección guardada para emparejar.")
        return 0
    if len(argv) > 1 and argv[1] == "emparejar":
        if len(argv) < 3:
            print("Uso: cliente-remoto.py emparejar <codigo> [nombre]")
            return 2
        nombre = argv[3] if len(argv) > 3 else "android"
        cfg = cargar_cfg()
        # Buscar siempre primero: una IP guardada puede estar vieja.
        print("Buscando el panel en la red local…")
        paneles = buscar_panel(segundos=8) or buscar_panel(segundos=8)
        if paneles:
            ip, puerto, equipo = paneles[0]
            print(f"Panel encontrado: {equipo} en {ip}:{puerto}")
            cfg = {"host": ip, "puerto": puerto}
        elif not cfg.get("host"):
            print("No se encontró el panel; revisa la WiFi y que el "
                  "servidor esté corriendo.")
            return 1
        else:
            print(f"No respondió el beacon; pruebo la dirección "
                  f"guardada {cfg['host']}:{cfg.get('puerto', 8765)}")
        cfg["nombre"] = nombre
        codigo, cuerpo = pedir(cfg, "/api/emparejar",
                               {"codigo": argv[2], "nombre": nombre})
        if codigo != 200:
            print(cuerpo.decode("utf-8", "ignore"))
            return 1
        cfg["token"] = json.loads(cuerpo)["token"]
        guardar_cfg(cfg)
        print(f"Emparejado como {nombre}; configuración guardada.")
        return accion(cfg, "estado")
    if len(argv) > 1 and argv[1] == "configurar":
        if len(argv) < 4:
            print("Uso: cliente-remoto.py configurar <ip-de-la-pc> <token> [puerto]")
            return 2
        cfg = cargar_cfg()
        cfg.update({"host": argv[2], "token": argv[3],
                    "puerto": int(argv[4]) if len(argv) > 4 else 8765})
        guardar_cfg(cfg)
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
    if cmd == "sesiones":
        codigo, cuerpo = pedir(cfg, "/api/sesiones")
        if codigo != 200:
            print(cuerpo.decode("utf-8", "ignore"))
            return 1
        for s in json.loads(cuerpo)["sesiones"]:
            estado_s = "viva" if s["viva"] else "ausente"
            print(f"  {s['nombre']:20} {s['ip']:15} {estado_s} "
                  f"(hace {s['hace_segundos']}s, {s['acciones']} acciones)")
        return 0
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

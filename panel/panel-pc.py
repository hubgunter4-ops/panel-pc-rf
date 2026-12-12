#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
panel-pc.py v2 — Panel multimodal tipo btop para la HP 205 (Kali/Ubuntu)

Interfaz de terminal multipanel en vivo (curses, sin dependencias):
  CPU por núcleo con gráfica · memoria · discos · red · procesos
  WiFi RT3290 con comprobador de driver · SDR RTL2832 con comprobador
  de driver · Bluetooth · herramientas · perfiles automáticos

Además:
  * Instalador de herramientas para Kali y Ubuntu (detecta la distro)
  * Comprobadores de driver por panel, con arreglo guiado
  * Perfiles de ejecución automática con parámetros preestablecidos
    (panel-pc-config.json), integrando WiFi + SDR

Uso:
  python3 panel-pc.py              interfaz multipanel (TUI)
  python3 panel-pc.py menu         menú ASCII clásico
  python3 panel-pc.py estado       foto del hardware y herramientas
  python3 panel-pc.py drivers      comprobadores de driver por panel
  python3 panel-pc.py instalar [--si]   instala herramientas (apt)
  python3 panel-pc.py perfiles     lista los perfiles automáticos
  python3 panel-pc.py perfil <nombre> [--si]
  python3 panel-pc.py probar       autoprueba sin hardware

Teclas en la TUI: q salir · 1-4 perfiles · i instalar · d drivers
                  m monitor on/off · e espectro SDR · r refrescar
                  g live 3D de registros con identificadores · l live
                  v visuales · f frecuencias · k calibración · s sintonizar

Todo se usa solo en redes y dispositivos propios o con permiso explícito.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE, "panel-pc-config.json")
LOG_DIR = os.path.join(BASE, "capturas")

CONFIG_DEFECTO = {
    "interfaz_wifi": "wlp2s0f0",
    "interfaz_monitor": "wlp2s0f0mon",
    "carpeta_capturas": LOG_DIR,
    "ppm": None,
    "rtl_tcp_host": "127.0.0.1",
    "rtl_tcp_puerto": 1234,
    "limpiar_pantalla": True,   # el menú se pinta una vez, sin apilar copias
    "ssid_portal": "WiFi-Gratis",       # SSID del Evil Portal / Karma
    "freq_fm_mhz": 98.5,               # emisora para escucha FM
    "carpeta_kit_termux": "",          # carpeta del kit RTL (sincronizar)
    "notificaciones": {"telegram_token": None, "telegram_chat": None,
                       "ntfy_tema": None},
    "timeout_paso": 300,  # segundos por paso en perfiles (0 = sin límite);
                          # cada paso puede traer su propio "timeout"
    "programados": [],  # [{"perfil": "vigilancia", "cada_minutos": 60},
                        #  {"perfil": "entorno_rf", "hora": "23:00"}]
    "perfiles": {
        "reconocimiento": {
            "descripcion": "Foto rápida: escáner WiFi + espectro SDR + registro corto",
            "pasos": [
                {"tipo": "wifi_escaneo", "segundos": 60},
                {"tipo": "sdr_espectro", "banda": "fm"},
                {"tipo": "sdr_espectro", "banda": "915"},
                {"tipo": "sdr_registro", "perfil": "rapido"},
            ],
        },
        "auditoria_propia": {
            "descripcion": "Auditoría de tu red: monitor, WPS, PMKID, ARP",
            "pasos": [
                {"tipo": "wifi_monitor", "accion": "on"},
                {"tipo": "wifi_wps", "segundos": 30},
                {"tipo": "wifi_pmkid", "segundos": 60},
                {"tipo": "wifi_arp"},
                {"tipo": "wifi_monitor", "accion": "off"},
            ],
        },
        "entorno_rf": {
            "descripcion": "Entorno de radio: registro completo + exposición + espectro 433",
            "pasos": [
                {"tipo": "sdr_registro", "perfil": "completo"},
                {"tipo": "sdr_exposicion"},
                {"tipo": "sdr_espectro", "banda": "433"},
            ],
        },
        "vigilancia": {
            "descripcion": "Vigilancia: detector de deauth + ELRS 915",
            "pasos": [
                {"tipo": "wifi_monitor", "accion": "on"},
                {"tipo": "wifi_detector_deauth", "segundos": 120},
                {"tipo": "sdr_elrs", "segundos": 30},
                {"tipo": "wifi_monitor", "accion": "off"},
            ],
        },
    },
}

BANDAS_SDR = {
    "fm":  (88e6, 108e6, "FM comercial"),
    "433": (430e6, 440e6, "70 cm / ISM 433"),
    "868": (863e6, 870e6, "ISM 868"),
    "915": (902e6, 928e6, "ISM 915 (ELRS/Crossfire MX)"),
    "gsm": (869e6, 960e6, "GSM 850/900 bajada"),
}

HERRAMIENTAS = ["iw", "airmon-ng", "airodump-ng", "aireplay-ng", "mdk4",
                "wash", "hcxdumptool", "kismet", "bettercap", "arp-scan",
                "tshark", "rtl_test", "rtl_power", "rtl_tcp", "rtl_sdr",
                "lsusb", "lspci", "bluetoothctl"]

# Paquetes apt por distro. En Ubuntu algunos viven en universe; kismet no
# está en los repos oficiales de Ubuntu (repo propio), queda opcional.
PAQUETES = {
    "kali": ["aircrack-ng", "mdk4", "reaver", "hcxdumptool", "hcxtools",
             "kismet", "bettercap", "arp-scan", "tshark", "rtl-sdr",
             "rtl-433", "dump1090-mutability", "alsa-utils",
             "iw", "usbutils", "pciutils", "bluez"],
    "ubuntu": ["aircrack-ng", "mdk4", "reaver", "hcxdumptool", "hcxtools",
               "bettercap", "arp-scan", "tshark", "rtl-sdr",
               "rtl-433", "dump1090-mutability", "alsa-utils",
               "iw", "usbutils", "pciutils", "bluez"],
    "debian": ["aircrack-ng", "mdk4", "reaver", "hcxdumptool", "hcxtools",
               "bettercap", "arp-scan", "tshark", "rtl-sdr",
               "rtl-433", "dump1090-mutability", "alsa-utils",
               "iw", "usbutils", "pciutils", "bluez"],
}


# ---------------------------------------------------------------- utilidades

def cargar_config():
    cfg = json.loads(json.dumps(CONFIG_DEFECTO))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                guardada = json.load(f)
            for k, v in guardada.items():
                if k == "perfiles" and isinstance(v, dict):
                    cfg["perfiles"].update(v)
                else:
                    cfg[k] = v
        except (OSError, json.JSONDecodeError) as e:
            print(f"[!] Config ilegible ({e}); uso valores por defecto.")
    # La config guardada puede traer un nombre viejo (wlan0) que ya no
    # existe en esta máquina: los nombres reales de `iw dev` mandan sobre
    # el archivo en cada arranque, sin necesidad de editarlo a mano.
    # detectar_interfaces_wifi se define más abajo; en tiempo de llamada
    # ya existe. Si `iw` falta, deja la config tal cual.
    try:
        detectar_interfaces_wifi(cfg)
    except Exception:
        pass
    return cfg


def guardar_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)


_DEADLINE_PASO = [None]  # límite del paso en curso (dashboard de ejecución)


def correr(cmd, timeout=15):
    # El timeout del paso (dashboard) manda sobre el de cada comando.
    if _DEADLINE_PASO[0] is not None:
        restante = _DEADLINE_PASO[0] - time.time()
        if restante <= 0:
            return -2, "timeout del paso alcanzado"
        timeout = min(timeout, max(1, int(restante)))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        if _DEADLINE_PASO[0] is not None and time.time() >= _DEADLINE_PASO[0]:
            return -2, "timeout del paso alcanzado"
        return -1, f"timeout de {timeout}s"
    except OSError as e:
        return -1, str(e)


def caja(titulo, lineas, ancho=72):
    borde = "+" + "-" * (ancho - 2) + "+"
    out = [borde, f"| {titulo:<{ancho - 4}} |", borde]
    for ln in lineas:
        out.append(f"| {ln[:ancho - 4]:<{ancho - 4}} |")
    out.append(borde)
    return "\n".join(out)


def barra(valor, maximo, ancho=30):
    if maximo <= 0:
        maximo = 1
    lleno = max(0, min(ancho, int(ancho * valor / maximo)))
    return "[" + "#" * lleno + "." * (ancho - lleno) + "]"


def limpiar_pantalla():
    """Borra la terminal y vuelve arriba: el menú se pinta una sola vez
    en vez de apilar una copia tras otra al hacer scroll."""
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def detectar_distro():
    """Devuelve (id, nombre) desde /etc/os-release."""
    datos = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for ln in f:
                if "=" in ln:
                    k, v = ln.strip().split("=", 1)
                    datos[k] = v.strip('"')
    except OSError:
        pass
    return datos.get("ID", "desconocida").lower(), datos.get(
        "PRETTY_NAME", "desconocida")


# ---------------------------------------------------------------- detección

def detectar_wifi(cfg):
    info = {"chip": "no detectado", "interfaz": cfg["interfaz_wifi"],
            "monitor": False, "presente": False}
    if shutil.which("lspci"):
        _, out = correr(["lspci"])
        for ln in out.splitlines():
            if re.search(r"network|wireless", ln, re.I):
                info["chip"] = ln.split(": ", 1)[-1].strip()
                info["presente"] = True
    if shutil.which("iw"):
        _, out = correr(["iw", "dev"])
        if cfg["interfaz_monitor"] in out:
            info["monitor"] = True
            info["presente"] = True
        elif cfg["interfaz_wifi"] in out:
            info["presente"] = True
    return info


def detectar_sdr(cfg):
    info = {"dongle": False, "usb_id": None, "rtl_tcp": False}
    if shutil.which("lsusb"):
        _, out = correr(["lsusb"])
        m = re.search(r"0bda:(2838|2832)", out)
        if m:
            info["dongle"] = True
            info["usb_id"] = "0bda:" + m.group(1)
    try:
        with socket.create_connection(
                (cfg["rtl_tcp_host"], cfg["rtl_tcp_puerto"]), timeout=1):
            info["rtl_tcp"] = True
    except OSError:
        pass
    return info


def estado(cfg):
    wifi = detectar_wifi(cfg)
    sdr = detectar_sdr(cfg)
    distro_id, distro_nombre = detectar_distro()
    lineas = [
        f"Sistema: {distro_nombre}",
        f"WiFi   : {wifi['chip']}",
        f"         interfaz {wifi['interfaz']}"
        + ("  [MODO MONITOR ACTIVO]" if wifi["monitor"] else "  [modo normal]"),
        f"SDR    : dongle RTL2832 "
        + (f"detectado ({sdr['usb_id']})" if sdr["dongle"] else "NO detectado por USB"),
        f"         rtl_tcp {cfg['rtl_tcp_host']}:{cfg['rtl_tcp_puerto']} "
        + ("respondiendo" if sdr["rtl_tcp"] else "sin respuesta"),
        f"PPM    : {cfg['ppm'] if cfg['ppm'] is not None else 'sin calibrar'}",
        "",
        "Herramientas:",
    ]
    fila = []
    for h in HERRAMIENTAS:
        fila.append(f"{'[x]' if shutil.which(h) else '[ ]'} {h}")
        if len(fila) == 3:
            lineas.append("  " + "   ".join(f"{c:<22}" for c in fila))
            fila = []
    if fila:
        lineas.append("  " + "   ".join(f"{c:<22}" for c in fila))
    print(caja("ESTADO DEL EQUIPO — HP 205 + RTL2832", lineas))
    return wifi, sdr


# ------------------------------------------------------- comprobadores driver
# Cada comprobador devuelve lista de (estado, texto) con estado en
# {"ok", "fallo", "aviso"} para pintarlo igual en TUI y en consola.

def _modulo_cargado(nombre):
    try:
        with open("/proc/modules", encoding="utf-8") as f:
            return any(ln.startswith(nombre + " ") for ln in f)
    except OSError:
        return False


def comprobar_wifi(cfg):
    res = []
    wifi = detectar_wifi(cfg)
    if wifi["presente"]:
        res.append(("ok", f"chip: {wifi['chip']}"))
    else:
        res.append(("fallo", "chip WiFi no detectado (lspci)"))
    if _modulo_cargado("rt2800pci"):
        res.append(("ok", "driver rt2800pci cargado"))
    elif wifi["presente"]:
        res.append(("aviso", "rt2800pci no aparece en /proc/modules "
                             "(¿otro driver? revisa con lspci -k)"))
    if shutil.which("iw"):
        _, out = correr(["iw", "list"])
        if re.search(r"^\s*\*\s*monitor", out, re.M):
            res.append(("ok", "modo monitor soportado"))
        else:
            res.append(("fallo", "modo monitor NO soportado por el driver"))
        if re.search(r"^\s*\*\s*AP\b", out, re.M):
            res.append(("ok", "modo AP soportado (portal/Karma)"))
    else:
        res.append(("fallo", "iw no instalado -> opción instalar"))
    res.append(("ok" if wifi["monitor"] else "aviso",
                "modo monitor activo" if wifi["monitor"]
                else "modo monitor apagado (tecla m / airmon-ng start)"))
    if shutil.which("airmon-ng"):
        res.append(("ok", "aircrack-ng presente"))
    else:
        res.append(("fallo", "aircrack-ng no instalado -> opción instalar"))
    return res


def comprobar_sdr(cfg):
    res = []
    sdr = detectar_sdr(cfg)
    if sdr["dongle"]:
        res.append(("ok", f"dongle RTL2832 por USB ({sdr['usb_id']})"))
    else:
        res.append(("fallo", "dongle no detectado por USB (lsusb 0bda:2838)"))
    if _modulo_cargado("dvb_usb_rtl28xxu"):
        res.append(("fallo", "driver DVB cargado: bloquea el dongle. "
                             "Arreglo: blacklist + reconectar (opción instalar)"))
    else:
        res.append(("ok", "driver DVB no está bloqueando"))
    blacklist = False
    try:
        for nombre in os.listdir("/etc/modprobe.d"):
            with open(os.path.join("/etc/modprobe.d", nombre),
                      encoding="utf-8", errors="ignore") as f:
                if "blacklist dvb_usb_rtl28xxu" in f.read():
                    blacklist = True
    except OSError:
        pass
    res.append(("ok" if blacklist else "aviso",
                "blacklist dvb_usb_rtl28xxu presente" if blacklist
                else "sin blacklist DVB (se crea al instalar)"))
    if shutil.which("rtl_power") and shutil.which("rtl_tcp"):
        res.append(("ok", "paquete rtl-sdr presente"))
    else:
        res.append(("fallo", "rtl-sdr no instalado -> opción instalar"))
    res.append(("ok" if sdr["rtl_tcp"] else "aviso",
                "rtl_tcp respondiendo en 127.0.0.1:1234" if sdr["rtl_tcp"]
                else "rtl_tcp apagado (arranca con: rtl_tcp -a 127.0.0.1)"))
    res.append(("ok" if cfg.get("ppm") is not None else "aviso",
                f"PPM calibrado: {cfg['ppm']}" if cfg.get("ppm") is not None
                else "PPM sin calibrar (calibrar-ppm-rtl.py del kit)"))
    return res


def comprobar_bt(cfg):
    res = []
    if not shutil.which("bluetoothctl"):
        return [("fallo", "bluez no instalado -> opción instalar")]
    _, out = correr(["bluetoothctl", "list"], timeout=10)
    if "Controller" in out:
        res.append(("ok", "controlador Bluetooth presente"))
    else:
        res.append(("fallo", "sin controlador Bluetooth "
                             "(el BT de la RT3290 suele fallar en Linux)"))
    if shutil.which("systemctl"):
        codigo, out = correr(["systemctl", "is-active", "bluetooth"],
                             timeout=10)
        res.append(("ok" if out.strip() == "active" else "aviso",
                    f"servicio bluetooth: {out.strip() or 'desconocido'}"))
    return res


def comprobar_sistema(cfg):
    res = []
    distro_id, distro_nombre = detectar_distro()
    res.append(("ok", f"distro: {distro_nombre}"))
    res.append(("ok", f"kernel: {os.uname().release}"))
    faltan = [h for h in HERRAMIENTAS if not shutil.which(h)]
    if faltan:
        res.append(("aviso", f"herramientas faltantes: {', '.join(faltan)}"))
    else:
        res.append(("ok", "todas las herramientas presentes"))
    return res


COMPROBADORES = [
    ("WiFi RT3290", comprobar_wifi),
    ("SDR RTL2832", comprobar_sdr),
    ("Bluetooth", comprobar_bt),
    ("Sistema", comprobar_sistema),
]

MARCA = {"ok": "[OK]  ", "fallo": "[FALLO]", "aviso": "[!]   "}


def mostrar_drivers(cfg):
    for nombre, funcion in COMPROBADORES:
        lineas = [f"{MARCA[est]} {txt}" for est, txt in funcion(cfg)]
        print(caja(f"DRIVER — {nombre}", lineas))
    return 0


# ---------------------------------------------------------------- instalador

def comando_instalacion():
    distro_id, _ = detectar_distro()
    paquetes = PAQUETES.get(distro_id, PAQUETES["debian"])
    return distro_id, paquetes


def instalar(cfg, confirmar=True, log=print):
    distro_id, paquetes = comando_instalacion()
    _, distro_nombre = detectar_distro()
    log(f"Distro detectada: {distro_nombre} ({distro_id})")
    if distro_id == "ubuntu":
        log("Nota: en Ubuntu hace falta el repo universe; kismet no está "
            "en los repos oficiales (queda fuera, el resto sí).")
    pasos = [
        ["sudo", "apt", "update"],
        ["sudo", "apt", "install", "-y"] + paquetes,
    ]
    for cmd in pasos:
        log("$ " + " ".join(cmd))
    log("Además: blacklist del driver DVB para liberar el dongle RTL2832.")
    if confirmar:
        r = input("¿Instalar ahora? [s/N] ").strip().lower()
        if r not in ("s", "si", "sí", "y"):
            log("Cancelado.")
            return 0
    for cmd in pasos:
        log(f"Ejecutando: {' '.join(cmd[:4])} ...")
        codigo = subprocess.call(cmd)
        if codigo != 0:
            log(f"[!] Terminó con código {codigo}. En Ubuntu revisa que "
                f"universe esté activo: sudo add-apt-repository universe")
            return codigo
    # Blacklist DVB: sin esto el kernel se queda el dongle como sintonizador TV
    ruta = "/etc/modprobe.d/blacklist-rtl2832.conf"
    codigo = subprocess.call(
        ["sudo", "sh", "-c",
         f"echo 'blacklist dvb_usb_rtl28xxu' > {ruta} && "
         f"echo 'blacklist rtl2832' >> {ruta}"])
    if codigo == 0:
        log(f"Blacklist escrita en {ruta}. Desconecta y reconecta el "
            f"dongle (o reinicia) para que surta efecto.")
    else:
        log("[!] No pude escribir la blacklist; hazlo a mano: "
            f"echo 'blacklist dvb_usb_rtl28xxu' | sudo tee {ruta}")
    log("Instalación terminada. Verifica con: python3 panel-pc.py drivers")
    return 0


# ---------------------------------------------------------------- pasos WiFi

def detectar_interfaces_wifi(cfg, texto=None):
    """Lee `iw dev` y actualiza cfg con los nombres reales de interfaz.

    airmon-ng responde «Run without any arguments...» cuando el nombre
    configurado (wlan0) no existe; en Ubuntu suele ser wlpXsY.
    `texto` permite probar el parseo sin hardware (autoprueba).
    """
    if texto is None:
        codigo, out = correr(["iw", "dev"], timeout=10)
    else:
        out = texto
    actual, tipo = None, None
    for linea in out.splitlines():
        linea = linea.strip()
        if linea.startswith("Interface "):
            actual = linea.split()[1]
        elif linea.startswith("type ") and actual:
            tipo = linea.split()[1]
            if tipo == "monitor":
                cfg["interfaz_monitor"] = actual
            elif tipo in ("managed", "AP"):
                cfg["interfaz_wifi"] = actual
    return cfg


def paso_wifi_monitor(cfg, paso, log):
    accion = paso.get("accion", "on")
    if not shutil.which("airmon-ng"):
        return "airmon-ng no está instalado (opción instalar)"
    detectar_interfaces_wifi(cfg)
    if accion == "on":
        codigo, out = correr(["iw", "dev", cfg["interfaz_monitor"], "info"],
                             timeout=10)
        if "type monitor" in out:
            return (f"monitor ya activo en {cfg['interfaz_monitor']}")
        cmd = ["sudo", "airmon-ng", "start", cfg["interfaz_wifi"]]
    else:
        cmd = ["sudo", "airmon-ng", "stop", cfg["interfaz_monitor"]]
    log(f"$ {' '.join(cmd)}")
    codigo, out = correr(cmd, timeout=30)
    detectar_interfaces_wifi(cfg)
    if accion == "on":
        codigo2, out2 = correr(["iw", "dev", cfg["interfaz_monitor"], "info"],
                               timeout=10)
        if "type monitor" in out2:
            return f"monitor activo en {cfg['interfaz_monitor']}"
        return ("no se pudo activar monitor en "
                f"{cfg['interfaz_wifi']}: "
                + (out.splitlines()[-1] if out else f"código {codigo}"))
    return out.splitlines()[-1] if out else f"código {codigo}"


def paso_wifi_escaneo(cfg, paso, log):
    seg = int(paso.get("segundos", 60))
    if not shutil.which("airodump-ng"):
        return "airodump-ng no está instalado"
    destino = os.path.join(cfg["carpeta_capturas"],
                           "escaneo-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    cmd = ["sudo", "timeout", str(seg), "airodump-ng",
           "--write", destino, "--output-format", "csv",
           cfg["interfaz_monitor"]]
    log(f"$ {' '.join(cmd)}  (Ctrl+C para cortar)")
    correr(cmd, timeout=seg + 15)
    return f"escaneo de {seg}s guardado en {destino}-01.csv"


def paso_wifi_wps(cfg, paso, log):
    seg = int(paso.get("segundos", 30))
    if not shutil.which("wash"):
        return "wash no está instalado (paquete reaver)"
    cmd = ["sudo", "timeout", str(seg), "wash", "-i", cfg["interfaz_monitor"]]
    log(f"$ {' '.join(cmd)}")
    _, out = correr(cmd, timeout=seg + 15)
    redes = [ln for ln in out.splitlines() if re.search(r"([0-9A-F]{2}:){5}", ln)]
    return f"{len(redes)} redes con WPS en {seg}s"


def paso_wifi_pmkid(cfg, paso, log):
    seg = int(paso.get("segundos", 60))
    if not shutil.which("hcxdumptool"):
        return "hcxdumptool no está instalado"
    destino = os.path.join(cfg["carpeta_capturas"],
                           "pmkid-" + datetime.now().strftime("%Y%m%d-%H%M%S")
                           + ".pcapng")
    cmd = ["sudo", "timeout", str(seg), "hcxdumptool",
           "-i", cfg["interfaz_monitor"], "-o", destino]
    log(f"$ {' '.join(cmd)}")
    correr(cmd, timeout=seg + 15)
    return f"captura PMKID de {seg}s en {destino}"


def paso_wifi_arp(cfg, paso, log):
    if not shutil.which("arp-scan"):
        return "arp-scan no está instalado"
    cmd = ["sudo", "arp-scan", "--localnet"]
    log(f"$ {' '.join(cmd)}")
    _, out = correr(cmd, timeout=60)
    hosts = [ln for ln in out.splitlines()
             if re.match(r"\d+\.\d+\.\d+\.\d+", ln)]
    return f"{len(hosts)} equipos en tu red local"


def paso_wifi_detector_deauth(cfg, paso, log):
    seg = int(paso.get("segundos", 120))
    if not shutil.which("tshark"):
        return "tshark no está instalado (o usa Kismet para el detector)"
    destino = os.path.join(cfg["carpeta_capturas"],
                           "deauth-" + datetime.now().strftime("%Y%m%d-%H%M%S")
                           + ".log")
    cmd = ["sudo", "timeout", str(seg), "tshark",
           "-i", cfg["interfaz_monitor"],
           "-Y", "wlan.fc.type_subtype==0x0c",
           "-T", "fields", "-e", "frame.time", "-e", "wlan.sa", "-e", "wlan.da"]
    log(f"$ {' '.join(cmd)}")
    _, out = correr(cmd, timeout=seg + 15)
    tramas = [ln for ln in out.splitlines() if ln.strip()]
    with open(destino, "w", encoding="utf-8") as f:
        f.write("\n".join(tramas))
    return f"{len(tramas)} tramas deauth en {seg}s -> {destino}"


# ---------------------------------------------------------------- pasos SDR

def espectro_ascii(cfg, banda, log):
    if banda not in BANDAS_SDR:
        return f"banda desconocida: {banda} (usa {', '.join(BANDAS_SDR)})"
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    ini, fin, nombre = BANDAS_SDR[banda]
    destino = os.path.join(cfg["carpeta_capturas"],
                           f"espectro-{banda}-"
                           + datetime.now().strftime("%Y%m%d-%H%M%S") + ".csv")
    cmd = ["rtl_power", "-f", f"{ini/1e6:.0f}M:{fin/1e6:.0f}M:100k",
           "-g", "40", "-i", "1", "-1", destino]
    if cfg.get("ppm") is not None:
        cmd[1:1] = ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    codigo, out = correr(cmd, timeout=120)
    if codigo != 0 or not os.path.exists(destino):
        return f"rtl_power falló: {out.splitlines()[-1] if out else codigo}"
    puntos = leer_rtl_power(destino)
    if not puntos:
        return "sin datos del dongle (¿conectado? ¿driver DVB en uso?)"
    dibujar_espectro(puntos, nombre)
    pico = max(puntos, key=lambda p: p[1])
    return f"{nombre}: pico {pico[1]:.1f} dB en {pico[0]/1e6:.2f} MHz -> {destino}"


def leer_rtl_power(ruta):
    puntos = []
    with open(ruta, encoding="utf-8", errors="ignore") as f:
        for ln in f:
            campos = [c.strip() for c in ln.split(",")]
            if len(campos) < 7:
                continue
            try:
                f_ini, paso = float(campos[2]), float(campos[4])
                valores = [float(v) for v in campos[6:] if v]
            except ValueError:
                continue
            for i, db in enumerate(valores):
                puntos.append((f_ini + i * paso, db))
            break
    return puntos


def dibujar_espectro(puntos, titulo, columnas=60, filas=10):
    grupo = max(1, len(puntos) // columnas)
    cols = []
    for i in range(0, len(puntos), grupo):
        trozo = puntos[i:i + grupo]
        cols.append(max(trozo, key=lambda p: p[1]))
    cols = cols[:columnas]
    dbs = [db for _, db in cols]
    lo, hi = min(dbs), max(dbs)
    if hi - lo < 1:
        hi = lo + 1
    print(caja(f"ESPECTRO {titulo}  ({lo:.0f} a {hi:.0f} dB)", []))
    for nivel in range(filas, 0, -1):
        umbral = lo + (hi - lo) * nivel / filas
        print("  " + "".join("#" if db >= umbral else " " for db in dbs))
    print("  " + "-" * len(cols))
    print(f"  {cols[0][0]/1e6:.1f} MHz" + " " * (len(cols) - 18)
          + f"{cols[-1][0]/1e6:.1f} MHz")


_RTL_TCP_PROCESO = [None]


def asegurar_rtl_tcp(cfg, log):
    """Si rtl_tcp no responde, lo arranca solo (connection refused)."""
    host, puerto = cfg["rtl_tcp_host"], cfg["rtl_tcp_puerto"]
    try:
        with socket.create_connection((host, puerto), timeout=1):
            return True
    except OSError:
        pass
    if not shutil.which("rtl_tcp"):
        log("[!] rtl_tcp no está instalado (opción instalar)")
        return False
    log(f"rtl_tcp no respondía; lo arranco: rtl_tcp -a {host} -p {puerto}")
    try:
        _RTL_TCP_PROCESO[0] = subprocess.Popen(
            ["rtl_tcp", "-a", host, "-p", str(puerto)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log(f"[!] no pude arrancar rtl_tcp: {e}")
        return False
    for _ in range(20):
        time.sleep(0.25)
        try:
            with socket.create_connection((host, puerto), timeout=1):
                return True
        except OSError:
            continue
    log("[!] rtl_tcp arrancó pero no responde; revisa que el dongle "
        "esté conectado y libre (ningún rtl_power/dump1090 usándolo)")
    return False


def liberar_dongle(cfg):
    """Libera el dongle para pasos que lo abren directo (rtl_power, etc.).

    Si el rtl_tcp lo arrancó el panel, lo detiene y devuelve None.
    Si responde un rtl_tcp ajeno (manual), devuelve el aviso para abortar
    con mensaje claro en vez de que rtl_power falle sin explicar.
    """
    proc = _RTL_TCP_PROCESO[0]
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        _RTL_TCP_PROCESO[0] = None
        return None
    _RTL_TCP_PROCESO[0] = None
    try:
        with socket.create_connection(
                (cfg["rtl_tcp_host"], cfg["rtl_tcp_puerto"]), timeout=1):
            return ("un rtl_tcp manual está ocupando el dongle en "
                    f"{cfg['rtl_tcp_host']}:{cfg['rtl_tcp_puerto']}; "
                    "ciérralo (Ctrl+C en su terminal) y reintenta")
    except OSError:
        return None


def paso_sdr_externo(cfg, paso, log, script, args):
    ruta = os.path.join(BASE, script)
    if not os.path.exists(ruta):
        return (f"{script} no está junto al panel; copia el kit RTL "
                f"a esta carpeta o usa el espectro integrado")
    if not asegurar_rtl_tcp(cfg, log):
        return ("sin rtl_tcp: arráncalo con "
                f"rtl_tcp -a {cfg['rtl_tcp_host']} -p {cfg['rtl_tcp_puerto']}")
    cmd = [sys.executable, ruta] + args
    log(f"$ {' '.join(cmd)}")
    codigo, out = correr(cmd, timeout=900)
    return out.splitlines()[-1] if out else f"código {codigo}"


def paso_sdr_registro(cfg, paso, log):
    return paso_sdr_externo(cfg, paso, log, "registro-entorno-rf.py",
                            ["capturar", "--perfil", paso.get("perfil", "rapido")])


def paso_sdr_exposicion(cfg, paso, log):
    return paso_sdr_externo(cfg, paso, log, "exposicion-rf.py", ["medir"])


def paso_sdr_elrs(cfg, paso, log):
    seg = int(paso.get("segundos", 30))
    return paso_sdr_externo(cfg, paso, log, "elrs-crossfire-rtl.py",
                            ["watch", "--freq", "915", "--seconds", str(seg)])


PASOS = {
    "wifi_monitor": paso_wifi_monitor,
    "wifi_escaneo": paso_wifi_escaneo,
    "wifi_wps": paso_wifi_wps,
    "wifi_pmkid": paso_wifi_pmkid,
    "wifi_arp": paso_wifi_arp,
    "wifi_detector_deauth": paso_wifi_detector_deauth,
    "sdr_espectro": lambda cfg, paso, log: espectro_ascii(
        cfg, paso.get("banda", "fm"), log),
    "sdr_registro": paso_sdr_registro,
    "sdr_exposicion": paso_sdr_exposicion,
    "sdr_elrs": paso_sdr_elrs,
}


# ------------------------------------------------- propuestas complementarias
# 1 escáner vivo · 2 handshake dirigido · 3 beacon/probe flood ·
# 4 evil portal/karma · 5 mapa de canales · 6 historial de redes ·
# 7 espectro en vivo (cascada) · 8 ADS-B · 9 escucha FM · 10 rtl_433 ·
# 11 calibrador PPM · 12 grabación IQ · 13 temperaturas ·
# 14 informe de sesión · 15 programador · 16 notificaciones ·
# 17 sincronizar kit Termux

def parsear_airodump_csv(texto):
    """CSV de airodump-ng -> lista de redes dict."""
    redes = []
    en_redes = False
    for ln in texto.splitlines():
        if ln.startswith("BSSID"):
            en_redes = True
            continue
        if ln.startswith("Station MAC"):
            break
        if not en_redes or not ln.strip():
            continue
        c = [x.strip() for x in ln.split(",")]
        if len(c) < 14 or not re.match(r"([0-9A-F]{2}:){5}", c[0]):
            continue
        try:
            redes.append({"bssid": c[0], "canal": int(c[3]),
                          "senal": int(c[8]), "cifrado": c[5],
                          "ssid": c[13] or "(oculta)"})
        except ValueError:
            continue
    return sorted(redes, key=lambda r: r["senal"], reverse=True)


def _lanzar_airodump(cfg, extra=None):
    destino = os.path.join(cfg["carpeta_capturas"],
                           "vivo-" + datetime.now().strftime("%H%M%S"))
    cmd = ["sudo", "airodump-ng", "--write", destino,
           "--output-format", "csv", "--write-interval", "2"]
    if extra:
        cmd += extra
    cmd.append(cfg["interfaz_monitor"])
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    return proc, destino + "-01.csv"


def escaner_vivo(cfg, segundos=0):
    """1. Tabla de redes refrescándose (Ctrl+C para salir)."""
    if not shutil.which("airodump-ng"):
        return "airodump-ng no está instalado"
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    proc, csv_path = _lanzar_airodump(cfg)
    inicio = time.time()
    redes = []
    try:
        while True:
            time.sleep(2)
            if os.path.exists(csv_path):
                with open(csv_path, encoding="utf-8", errors="ignore") as f:
                    redes = parsear_airodump_csv(f.read())
            if cfg.get("limpiar_pantalla", True):
                limpiar_pantalla()
            lineas = [f"{'SSID':<24} {'BSSID':<18} {'Canal':>5} "
                      f"{'Señal':>6}  Cifrado", "-" * 68]
            for r in redes[:20]:
                lineas.append(f"{r['ssid'][:24]:<24} {r['bssid']:<18} "
                              f"{r['canal']:>5} {r['senal']:>5}  {r['cifrado']}")
            lineas.append(f"\n{len(redes)} redes · Ctrl+C para salir")
            print(caja("ESCÁNER WIFI EN VIVO", lineas))
            if segundos and time.time() - inicio >= segundos:
                break
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()
    registrar_redes(cfg, redes)
    return f"{len(redes)} redes vistas; registradas en el historial"


def detectar_handshake_texto(texto):
    """Salida de aircrack-ng -> True si hay handshake capturado."""
    m = re.search(r"\((\d+) handshake", texto)
    return bool(m and int(m.group(1)) > 0)


def paso_wifi_handshake(cfg, paso, log):
    """2. Captura dirigida: BSSID + canal fijos hasta ver el handshake."""
    bssid, canal = paso.get("bssid"), paso.get("canal")
    seg = int(paso.get("segundos", 180))
    if not bssid or not canal:
        return "falta bssid/canal (elige la red en el menú)"
    if not shutil.which("airodump-ng"):
        return "airodump-ng no está instalado"
    destino = os.path.join(cfg["carpeta_capturas"],
                           "handshake-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    cmd = ["sudo", "airodump-ng", "--bssid", bssid, "--channel", str(canal),
           "--write", destino, cfg["interfaz_monitor"]]
    log(f"$ {' '.join(cmd)}  (esperando handshake, máx {seg}s)")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    inicio = time.time()
    encontrado = False
    try:
        while time.time() - inicio < seg:
            time.sleep(5)
            cap = destino + "-01.cap"
            if os.path.exists(cap) and shutil.which("aircrack-ng"):
                _, out = correr(["aircrack-ng", cap], timeout=20)
                if detectar_handshake_texto(out):
                    encontrado = True
                    break
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()
    if encontrado:
        notificar(cfg, f"Handshake capturado de {bssid}")
        return f"handshake capturado -> {destino}-01.cap"
    return f"sin handshake en {seg}s (captura en {destino}-01.cap)"


def paso_wifi_mdk4(cfg, paso, log, modo, nombre):
    """3. Beacon spam (b) y probe flood (p) con mdk4."""
    seg = int(paso.get("segundos", 30))
    if not shutil.which("mdk4"):
        return "mdk4 no está instalado (opción instalar)"
    cmd = ["sudo", "timeout", str(seg), "mdk4", cfg["interfaz_monitor"], modo]
    log(f"$ {' '.join(cmd)}")
    correr(cmd, timeout=seg + 15)
    return f"{nombre} durante {seg}s terminado"


def paso_wifi_bettercap(cfg, paso, log, modo):
    """4. Evil Portal / Karma con bettercap (caplet temporal)."""
    seg = int(paso.get("segundos", 120))
    if not shutil.which("bettercap"):
        return "bettercap no está instalado (opción instalar)"
    ssid = paso.get("ssid", cfg.get("ssid_portal", "WiFi-Gratis"))
    if modo == "portal":
        caplet = (f"set wifi.ap.ssid {ssid}\nset wifi.ap.channel 6\n"
                  f"wifi.recon on\nwifi.ap on\n")
        nombre = f"Evil Portal «{ssid}»"
    else:
        caplet = "set wifi.karma.enabled true\nwifi.recon on\n"
        nombre = "Karma"
    ruta = os.path.join(cfg["carpeta_capturas"], f"bettercap-{modo}.cap")
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(caplet)
    cmd = ["sudo", "timeout", str(seg), "bettercap",
           "-iface", cfg["interfaz_wifi"], "-caplet", ruta]
    log(f"$ {' '.join(cmd)}")
    correr(cmd, timeout=seg + 15)
    return f"{nombre} activo {seg}s (caplet en {ruta})"


def mapa_canales(redes):
    """5. Ocupación por canal 1-14 desde la lista de redes."""
    por_canal = {}
    for r in redes:
        por_canal.setdefault(r["canal"], []).append(r["senal"])
    lineas = []
    for canal in range(1, 15):
        senales = por_canal.get(canal, [])
        media = sum(senales) / len(senales) if senales else 0
        lineas.append(f"Canal {canal:>2}: {len(senales):>2} redes "
                      f"{barra(len(senales), 10, 20)} "
                      f"{'media ' + format(media, '.0f') + ' dBm' if senales else 'libre'}")
    return lineas


def _ruta_historial(cfg):
    return os.path.join(cfg["carpeta_capturas"], "historial-redes.csv")


def registrar_redes(cfg, redes):
    """6. Añade las redes vistas al historial con fecha."""
    if not redes:
        return 0
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    ruta = _ruta_historial(cfg)
    nuevo = not os.path.exists(ruta)
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(ruta, "a", encoding="utf-8") as f:
        if nuevo:
            f.write("fecha,bssid,ssid,canal,senal,cifrado\n")
        for r in redes:
            ssid = r["ssid"].replace(",", " ")
            f.write(f"{ahora},{r['bssid']},{ssid},{r['canal']},"
                    f"{r['senal']},{r['cifrado']}\n")
    return len(redes)


def resumen_historial(cfg):
    ruta = _ruta_historial(cfg)
    if not os.path.exists(ruta):
        return ["Sin historial todavía: corre el escáner en vivo."]
    vistas, fechas = {}, set()
    with open(ruta, encoding="utf-8", errors="ignore") as f:
        next(f, None)
        for ln in f:
            c = ln.strip().split(",")
            if len(c) < 6:
                continue
            fechas.add(c[0][:10])
            vistas.setdefault(c[1], {"ssid": c[2], "dias": set()})
            vistas[c[1]]["dias"].add(c[0][:10])
    siempre = [v["ssid"] for v in vistas.values()
               if len(v["dias"]) == len(fechas) and len(fechas) > 1]
    return [f"{len(vistas)} redes distintas en {len(fechas)} día(s).",
            f"Siempre presentes: {', '.join(siempre) if siempre else '—'}"]


def fila_cascada(puntos, ancho=64):
    """7. Una fila de cascada: intensidad -> carácter."""
    if not puntos:
        return " " * ancho
    grupo = max(1, len(puntos) // ancho)
    cols = [max(puntos[i:i + grupo], key=lambda p: p[1])[1]
            for i in range(0, len(puntos), grupo)][:ancho]
    lo, hi = min(cols), max(cols)
    if hi - lo < 1:
        hi = lo + 1
    escala = " .:-=+*#%@"
    return "".join(escala[min(9, int((db - lo) / (hi - lo) * 10))]
                   for db in cols)


def espectro_vivo(cfg, banda="fm"):
    """7. Cascada ASCII continua con rtl_power (Ctrl+C para salir)."""
    if banda not in BANDAS_SDR:
        return f"banda desconocida: {banda}"
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    ini, fin, nombre = BANDAS_SDR[banda]
    print(caja(f"ESPECTRO EN VIVO — {nombre} (Ctrl+C para salir)", []))
    filas = 0
    try:
        while True:
            destino = "/tmp/panel-espectro-vivo.csv"
            cmd = ["rtl_power", "-f", f"{ini/1e6:.0f}M:{fin/1e6:.0f}M:100k",
                   "-g", "40", "-i", "1", "-1", destino]
            if cfg.get("ppm") is not None:
                cmd[1:1] = ["-p", str(cfg["ppm"])]
            codigo, _ = correr(cmd, timeout=30)
            if codigo != 0 or not os.path.exists(destino):
                return "rtl_power falló (¿dongle conectado? ¿driver DVB?)"
            puntos = leer_rtl_power(destino)
            print(f"{datetime.now().strftime('%H:%M:%S')} |"
                  f"{fila_cascada(puntos)}|")
            filas += 1
    except KeyboardInterrupt:
        pass
    return f"cascada de {banda} terminada ({filas} filas)"


def parsear_sbs(linea):
    """8. Línea SBS-1 de dump1090 -> dict avión o None."""
    c = linea.strip().split(",")
    if len(c) < 22 or c[0] != "MSG":
        return None
    return {"icao": c[4], "vuelo": c[10].strip(), "altitud": c[11],
            "velocidad": c[12], "lat": c[14], "lon": c[15]}


def _dir_adsb(cfg):
    return os.path.join(cfg["carpeta_capturas"], "adsb")


def _rutas_aircraft(cfg):
    import glob as _glob
    return [os.path.join(_dir_adsb(cfg), "aircraft.json")] + \
        _glob.glob("/run/dump1090*/aircraft.json") + \
        _glob.glob("/tmp/dump1090*/aircraft.json")


def paso_sdr_adsb(cfg, paso, log):
    """8. ADS-B 1090 MHz con dump1090/readsb si están instalados."""
    seg = int(paso.get("segundos", 60))
    binario = next((b for b in ("dump1090", "readsb", "dump1090-fa",
                                 "dump1090-mutability")
                    if shutil.which(b)), None)
    if not binario:
        return ("dump1090 no está instalado: opción instalar "
                "(paquete dump1090-mutability)")
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    os.makedirs(_dir_adsb(cfg), exist_ok=True)
    cmd = ["timeout", str(seg), binario, "--net", "--quiet",
           "--write-json", _dir_adsb(cfg), "--write-json-every", "1"]
    log(f"$ {' '.join(cmd)}  (aviones en http://localhost:8080)")
    correr(cmd, timeout=seg + 15)
    return f"ADS-B escuchando {seg}s en 1090 MHz"


def paso_sdr_fm(cfg, paso, log):
    """9. Escucha FM con audio por el altavoz de la PC."""
    freq = float(paso.get("freq_mhz", cfg.get("freq_fm_mhz", 98.5)))
    seg = int(paso.get("segundos", 60))
    if not shutil.which("rtl_fm"):
        return "rtl_fm no está instalado (paquete rtl-sdr)"
    if not shutil.which("aplay"):
        return "aplay no está instalado (paquete alsa-utils)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    ppm = f" -p {cfg['ppm']}" if cfg.get("ppm") is not None else ""
    orden = (f"timeout {seg} rtl_fm -f {freq}M -M wbfm -s 200k -r 48k"
             f"{ppm} - | aplay -r 48000 -f S16_LE -t raw -q")
    log(f"$ {orden}")
    subprocess.call(orden, shell=True)
    return f"escucha FM {freq} MHz durante {seg}s terminada"


def parsear_rtl433(linea):
    """10. Línea JSON de rtl_433 -> dict o None."""
    try:
        datos = json.loads(linea)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(datos, dict) or "model" not in datos:
        return None
    return datos


def paso_sdr_433(cfg, paso, log):
    """10. Decodificador 433 MHz (sensores, mandos, meteo)."""
    seg = int(paso.get("segundos", 60))
    if not shutil.which("rtl_433"):
        return "rtl_433 no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    cmd = ["timeout", str(seg), "rtl_433", "-f", "433.92M", "-F", "json"]
    if cfg.get("ppm") is not None:
        cmd += ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    _, out = correr(cmd, timeout=seg + 15)
    dispositivos = {}
    for ln in out.splitlines():
        d = parsear_rtl433(ln)
        if d:
            clave = f"{d.get('model')} id={d.get('id', '?')}"
            dispositivos[clave] = dispositivos.get(clave, 0) + 1
    if not dispositivos:
        return f"sin dispositivos 433 decodificados en {seg}s"
    detalle = ", ".join(f"{k} x{v}" for k, v in dispositivos.items())
    return f"{len(dispositivos)} dispositivos 433: {detalle}"


def centroide_ppm(puntos, freq_objetivo_hz):
    """11. PPM desde el centroide de potencia alrededor de una emisora."""
    if not puntos:
        return None
    pico = max(puntos, key=lambda p: p[1])
    ventana = [(f, 10 ** (db / 10)) for f, db in puntos
               if abs(f - pico[0]) <= 100e3]
    total = sum(p for _, p in ventana)
    if total <= 0:
        return None
    centro = sum(f * p for f, p in ventana) / total
    return (centro - freq_objetivo_hz) / freq_objetivo_hz * 1e6


def calibrar_ppm(cfg, freq_mhz=None):
    """11. Mide el desfase del cristal contra una FM conocida y lo guarda."""
    freq = float(freq_mhz or cfg.get("freq_fm_mhz", 98.5))
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    destino = "/tmp/panel-ppm.csv"
    cmd = ["rtl_power", "-f", f"{freq-0.5:.1f}M:{freq+0.5:.1f}M:5k",
           "-g", "40", "-i", "1", "-1", destino]
    codigo, out = correr(cmd, timeout=60)
    if codigo != 0 or not os.path.exists(destino):
        return f"rtl_power falló: {out.splitlines()[-1] if out else codigo}"
    ppm = centroide_ppm(leer_rtl_power(destino), freq * 1e6)
    if ppm is None:
        return "sin señal suficiente para calibrar"
    cfg["ppm"] = round(ppm)
    guardar_config(cfg)
    return f"PPM medido contra {freq} MHz: {cfg['ppm']} (guardado en config)"



def detectar_emisoras_fm(puntos, maximo=5):
    """Emisoras FM fuertes: picos en la rejilla de 0.2 MHz (décimas impares)."""
    if not puntos:
        return []
    dbs = sorted(db for _, db in puntos)
    umbral = dbs[len(dbs) // 2] + 12
    candidatas = []
    freq = 88.1
    while freq <= 107.9:
        ventana = [db for f, db in puntos if abs(f / 1e6 - freq) <= 0.1]
        if ventana and max(ventana) >= umbral:
            candidatas.append((round(freq, 1), max(ventana)))
        freq = round(freq + 0.2, 1)
    candidatas.sort(key=lambda c: c[1], reverse=True)
    elegidas = []
    for freq, db in candidatas:
        if all(abs(freq - e[0]) >= 0.6 for e in elegidas):
            elegidas.append((freq, db))
        if len(elegidas) >= maximo:
            break
    return elegidas


def modo_calibracion_rtl(cfg, log=print):
    """Modo calibración RTL: PPM multi-emisora con verificación.

    1. Busca las emisoras FM más fuertes del entorno.
    2. Mide el desfase del cristal contra cada una (centroide).
    3. Guarda la mediana en config y en ppm.txt (compatible kit Termux).
    4. Verifica el residual re-midiendo con la corrección aplicada.
    """
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    log("Calibración RTL: buscando emisoras FM fuertes…")
    destino = "/tmp/panel-calibracion-fm.csv"
    codigo, out = correr(["rtl_power", "-f", "88M:108M:100k", "-g", "40",
                          "-i", "1", "-1", destino], timeout=90)
    if codigo != 0 or not os.path.exists(destino):
        return f"rtl_power falló: {out.splitlines()[-1] if out else codigo}"
    emisoras = detectar_emisoras_fm(leer_rtl_power(destino))
    if not emisoras:
        return ("sin emisoras FM suficientes para calibrar; "
                "acerca la antena o prueba la calibración simple (opción 22)")
    log(f"Emisoras candidatas: "
        + ", ".join(f"{f} MHz ({db:.0f} dB)" for f, db in emisoras))
    mediciones = []
    for freq, _db in emisoras:
        destino = "/tmp/panel-calibracion-fina.csv"
        codigo, _ = correr(
            ["rtl_power", "-f", f"{freq-0.5:.1f}M:{freq+0.5:.1f}M:5k",
             "-g", "40", "-i", "1", "-1", destino], timeout=60)
        if codigo != 0 or not os.path.exists(destino):
            continue
        ppm = centroide_ppm(leer_rtl_power(destino), freq * 1e6)
        if ppm is not None and abs(ppm) < 300:
            mediciones.append((freq, ppm))
            log(f"  {freq} MHz -> {ppm:+.1f} ppm")
    if not mediciones:
        return "ninguna medición válida; revisa antena y ganancia"
    valores = sorted(p for _, p in mediciones)
    mediana = valores[len(valores) // 2]
    dispersion = valores[-1] - valores[0]
    cfg["ppm"] = round(mediana)
    guardar_config(cfg)
    try:
        with open(os.path.join(BASE, "ppm.txt"), "w", encoding="utf-8") as f:
            f.write(f"{cfg['ppm']}\n")
    except OSError:
        pass
    # Verificación: re-medir la emisora más fuerte con corrección aplicada.
    freq = mediciones[0][0]
    destino = "/tmp/panel-calibracion-verifica.csv"
    codigo, _ = correr(
        ["rtl_power", "-f", f"{freq-0.5:.1f}M:{freq+0.5:.1f}M:5k",
         "-g", "40", "-p", str(cfg["ppm"]), "-i", "1", "-1", destino],
        timeout=60)
    residual = None
    if codigo == 0 and os.path.exists(destino):
        residual = centroide_ppm(leer_rtl_power(destino), freq * 1e6)
    lineas = [f"{f} MHz: {p:+.1f} ppm" for f, p in mediciones]
    lineas += ["",
               f"PPM adoptado (mediana): {cfg['ppm']}  "
               f"(dispersión {dispersion:.1f} ppm, "
               f"{len(mediciones)} emisoras)",
               "Guardado en config y en panel/ppm.txt",
               (f"Residual tras corregir en {freq} MHz: {residual:+.1f} ppm"
                if residual is not None else
                "Residual no verificado (rtl_power sin datos)"),
               "Nota: el cristal deriva con la temperatura; "
               "recalibra tras 10 min de uso continuo."]
    return caja("MODO CALIBRACIÓN RTL", lineas)

def paso_sdr_iq(cfg, paso, log):
    """12. Grabación IQ cruda .cu8 con fecha."""
    freq = float(paso.get("freq_mhz", 915))
    seg = int(paso.get("segundos", 10))
    if not shutil.which("rtl_sdr"):
        return "rtl_sdr no está instalado (paquete rtl-sdr)"
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    destino = os.path.join(
        cfg["carpeta_capturas"],
        f"iq-{freq:.0f}mhz-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".cu8")
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    cmd = ["timeout", str(seg), "rtl_sdr", "-f", f"{freq}M",
           "-s", "2.4M", "-g", "40", destino]
    if cfg.get("ppm") is not None:
        cmd[2:2] = ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    correr(cmd, timeout=seg + 15)
    tam = os.path.getsize(destino) if os.path.exists(destino) else 0
    return f"IQ grabado: {destino} ({fmt_bytes(tam)})"


def leer_temperaturas():
    """13. Temperaturas de /sys/class/thermal y hwmon, en °C."""
    temps = {}
    base = "/sys/class/thermal"
    try:
        for zona in sorted(os.listdir(base)):
            if not zona.startswith("thermal_zone"):
                continue
            try:
                with open(os.path.join(base, zona, "type"),
                          encoding="utf-8") as f:
                    nombre = f.read().strip()
                with open(os.path.join(base, zona, "temp"),
                          encoding="utf-8") as f:
                    temps[nombre] = int(f.read().strip()) / 1000
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return temps


def generar_informe(cfg):
    """14. Informe de sesión en Markdown dentro de capturas/."""
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    destino = os.path.join(
        cfg["carpeta_capturas"],
        "informe-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".md")
    distro_id, distro_nombre = detectar_distro()
    lineas = [f"# Informe de sesión — {datetime.now():%Y-%m-%d %H:%M}",
              "", f"- Sistema: {distro_nombre} · kernel {os.uname().release}",
              f"- PPM del dongle: {cfg.get('ppm')}", ""]
    for nombre, funcion in COMPROBADORES:
        lineas.append(f"## Driver — {nombre}")
        for est, txt in funcion(cfg):
            lineas.append(f"- {MARCA[est].strip()} {txt}")
        lineas.append("")
    lineas.append("## Historial de redes")
    lineas += [f"- {ln}" for ln in resumen_historial(cfg)] + [""]
    lineas.append("## Capturas y registros")
    try:
        archivos = sorted(os.listdir(cfg["carpeta_capturas"]))
    except OSError:
        archivos = []
    for a in archivos:
        ruta = os.path.join(cfg["carpeta_capturas"], a)
        lineas.append(f"- {a} ({fmt_bytes(os.path.getsize(ruta))})")
    with open(destino, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    return f"informe generado: {destino}"


def toca_correr(entrada, ahora, ultima):
    """15. ¿Toca ejecutar esta entrada programada?"""
    if "cada_minutos" in entrada:
        if ultima is None:
            return True
        return (ahora - ultima).total_seconds() >= entrada["cada_minutos"] * 60
    if "hora" in entrada:
        hh, mm = (int(x) for x in entrada["hora"].split(":"))
        objetivo = ahora.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if ahora < objetivo:
            return False
        return ultima is None or ultima < objetivo
    return False


def programador(cfg):
    """15. Ejecuta los perfiles programados en config (Ctrl+C para salir)."""
    programados = cfg.get("programados", [])
    if not programados:
        return ("sin perfiles programados: añade entradas a "
                "'programados' en panel-pc-config.json")
    print(caja("PROGRAMADOR", [str(p) for p in programados]
               + ["", "Ctrl+C para salir"]))
    ultimas = {}
    try:
        while True:
            ahora = datetime.now()
            for i, entrada in enumerate(programados):
                if toca_correr(entrada, ahora, ultimas.get(i)):
                    print(f"[{ahora:%H:%M:%S}] Ejecutando {entrada['perfil']}")
                    ejecutar_perfil(cfg, entrada["perfil"], confirmar=False)
                    ultimas[i] = ahora
            time.sleep(20)
    except KeyboardInterrupt:
        pass
    return "programador detenido"


def notificar(cfg, mensaje):
    """16. Aviso al teléfono por Telegram o ntfy, si está configurado."""
    conf = cfg.get("notificaciones", {})
    token, chat = conf.get("telegram_token"), conf.get("telegram_chat")
    tema = conf.get("ntfy_tema")
    if not token and not tema:
        return "notificaciones sin configurar (config: notificaciones)"
    import urllib.parse
    import urllib.request
    try:
        if token and chat:
            datos = urllib.parse.urlencode(
                {"chat_id": chat, "text": mensaje}).encode()
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=datos, timeout=10)
            return "aviso enviado por Telegram"
        req = urllib.request.Request(
            f"https://ntfy.sh/{tema}", data=mensaje.encode())
        urllib.request.urlopen(req, timeout=10)
        return "aviso enviado por ntfy"
    except Exception as e:
        return f"aviso no enviado: {e}"


def sincronizar_kit(cfg):
    """17. Fusiona los CSV de registro entre esta carpeta y la del kit."""
    carpeta_kit = cfg.get("carpeta_kit_termux", "")
    if not carpeta_kit or not os.path.isdir(carpeta_kit):
        return ("configura 'carpeta_kit_termux' con la carpeta del kit "
                "de Termux para sincronizar")
    nombres = ["registro-entorno-rf.csv", "exposicion-rf.csv",
               "historial-redes.csv", "vigilante-rf.csv"]
    total = 0
    for nombre in nombres:
        rutas = [os.path.join(cfg["carpeta_capturas"], nombre),
                 os.path.join(carpeta_kit, nombre)]
        lineas, cabecera = set(), None
        for ruta in rutas:
            if os.path.exists(ruta):
                with open(ruta, encoding="utf-8", errors="ignore") as f:
                    contenido = f.read().splitlines()
                if contenido:
                    cabecera = contenido[0]
                    lineas.update(contenido[1:])
        if cabecera is None:
            continue
        os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
        for ruta in rutas:
            with open(ruta, "w", encoding="utf-8") as f:
                f.write(cabecera + "\n")
                f.write("\n".join(sorted(lineas)) + "\n")
        total += len(lineas)
    return f"sincronizados {total} registros entre PC y kit Termux"


PASOS.update({
    "wifi_handshake": paso_wifi_handshake,
    "wifi_beacon_spam": lambda cfg, paso, log: paso_wifi_mdk4(
        cfg, paso, log, "b", "beacon spam"),
    "wifi_probe_flood": lambda cfg, paso, log: paso_wifi_mdk4(
        cfg, paso, log, "p", "probe flood"),
    "wifi_evil_portal": lambda cfg, paso, log: paso_wifi_bettercap(
        cfg, paso, log, "portal"),
    "wifi_karma": lambda cfg, paso, log: paso_wifi_bettercap(
        cfg, paso, log, "karma"),
    "sdr_adsb": paso_sdr_adsb,
    "sdr_fm": paso_sdr_fm,
    "sdr_433": paso_sdr_433,
    "sdr_iq": paso_sdr_iq,
})


# ---------------------------------------------------------------- perfiles

def seleccionar_pasos(pasos, solo):
    """solo=None -> todos; solo=int (1..n) o tipo -> solo ese paso."""
    if solo is None:
        return list(enumerate(pasos, 1))
    if isinstance(solo, int) or str(solo).isdigit():
        i = int(solo)
        return [(i, pasos[i - 1])] if 1 <= i <= len(pasos) else []
    return [(i, p) for i, p in enumerate(pasos, 1)
            if p.get("tipo") == solo][:1]


def timeout_de_paso(cfg, paso, timeout):
    """Prioridad: argumento > paso['timeout'] > cfg['timeout_paso']."""
    if timeout is not None:
        return timeout
    if paso.get("timeout") is not None:
        return paso["timeout"]
    return cfg.get("timeout_paso", 300)


class DashboardEjecucion:
    """Estado vivo de una ejecución: un dashboard propio por corrida."""

    def __init__(self, nombre, seleccion):
        self.nombre = nombre
        self.inicio = time.time()
        self.pasos = [{"indice": i, "tipo": p.get("tipo", "?"),
                       "estado": "pendiente", "resultado": "",
                       "inicio": None, "fin": None, "timeout": None}
                      for i, p in seleccion]
        self.actual = None
        self.lineas = []
        self.abortar = False

    def log(self, msg):
        self.lineas.append(msg)
        del self.lineas[:-8]

    def foto(self):
        ahora = time.time()
        return {"perfil": self.nombre,
                "transcurrido": ahora - self.inicio,
                "pasos": [dict(p, transcurrido=(
                    (p["fin"] or ahora) - p["inicio"] if p["inicio"] else 0))
                          for p in self.pasos],
                "lineas": list(self.lineas)}


def _correr_pasos(cfg, dash, seleccion, timeout, log):
    """Ejecuta los pasos seleccionados actualizando el dashboard."""
    resultados = []
    for entrada, (i, paso) in zip(dash.pasos, seleccion):
        if dash.abortar:
            entrada["estado"] = "omitido"
            continue
        tipo = paso.get("tipo", "?")
        limite = timeout_de_paso(cfg, paso, timeout)
        entrada.update(estado="corriendo", inicio=time.time(),
                       timeout=limite or None)
        dash.actual = entrada
        _DEADLINE_PASO[0] = (time.time() + limite) if limite else None
        funcion = PASOS.get(tipo)
        try:
            if funcion is None:
                resultado = f"tipo de paso desconocido: {tipo}"
            else:
                resultado = funcion(cfg, paso, log)
        except KeyboardInterrupt:
            resultado = "interrumpido por el usuario"
            dash.abortar = True
        except Exception as e:
            resultado = f"error: {e}"
        finally:
            _DEADLINE_PASO[0] = None
        entrada.update(fin=time.time(), resultado=str(resultado),
                       estado=("timeout" if "timeout del paso" in str(resultado)
                               else "ok"))
        resultados.append((tipo, resultado))
    dash.actual = None
    return resultados


def ejecutar_perfil(cfg, nombre, confirmar=True, solo=None, timeout=None,
                    en_vivo=None):
    """Ejecuta un perfil con su dashboard propio.

    solo: None = todas las opciones; número o tipo = solo esa.
    timeout: segundos por paso (0 = sin límite); None = config/paso.
    en_vivo: callable(foto) opcional para pintar el dashboard (TUI).
    """
    perfiles = cfg["perfiles"]
    if nombre not in perfiles:
        print(f"[!] Perfil desconocido: {nombre}. "
              f"Disponibles: {', '.join(perfiles)}")
        return 1
    perfil = perfiles[nombre]
    pasos = perfil.get("pasos", [])
    seleccion = seleccionar_pasos(pasos, solo)
    if not seleccion:
        print(f"[!] Paso no válido: {solo!r}. Hay {len(pasos)} pasos: "
              + ", ".join(f"{i}.{p.get('tipo')}"
                          for i, p in enumerate(pasos, 1)))
        return 1
    limite_txt = timeout if timeout is not None else cfg.get("timeout_paso", 300)
    print(caja(f"PERFIL: {nombre}", [
        perfil.get("descripcion", ""),
        f"Ejecución: {'solo el paso ' + str(seleccion[0][0]) if solo else 'todas las opciones'}"
        f" · timeout por paso: {limite_txt or 'sin límite'}"
        + ("s" if limite_txt else ""),
        "",
    ] + [f"{i}. {p['tipo']}  { {k: v for k, v in p.items() if k != 'tipo'} }"
         for i, p in seleccion]))
    if confirmar:
        r = input("¿Ejecutar esta cadena automáticamente? [s/N] ").strip().lower()
        if r not in ("s", "si", "sí", "y"):
            print("Cancelado.")
            return 0
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    log_path = os.path.join(
        cfg["carpeta_capturas"],
        f"perfil-{nombre}-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".log")
    dash = DashboardEjecucion(nombre, seleccion)
    lineas_log = []

    def log(msg):
        lineas_log.append(msg)
        dash.log(msg)
        if en_vivo:
            en_vivo(dash.foto())
        else:
            print("   " + msg)

    if en_vivo:
        en_vivo(dash.foto())
    inicio = time.time()
    resultados = _correr_pasos(cfg, dash, seleccion, timeout, log)
    duracion = time.time() - inicio
    for entrada in dash.pasos:
        lineas_log.append(f"[{entrada['tipo']}] {entrada['resultado']}")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas_log))
    print(caja(f"RESUMEN {nombre} ({duracion:.0f}s)",
               [f"{p['indice']}. {p['tipo']} [{p['estado']}]: {p['resultado']}"
                for p in dash.pasos]
               + ["", f"Registro completo: {log_path}"]))
    return 0


def dashboard_en_vivo(win, cfg, nombre, solo=None, timeout=None):
    """Dashboard de ejecución integrado en el panel en vivo (curses).

    Corre los pasos en un hilo y pinta su estado en la misma pantalla.
    Teclas: q abortar · s saltar paso actual · +/- timeout ±30 s.
    """
    import curses
    import threading
    perfil = cfg["perfiles"][nombre]
    seleccion = seleccionar_pasos(perfil.get("pasos", []), solo)
    dash = DashboardEjecucion(nombre, seleccion)
    lineas_log = []

    def log(msg):
        lineas_log.append(msg)
        dash.log(msg)

    hilo = threading.Thread(
        target=_correr_pasos, args=(cfg, dash, seleccion, timeout, log),
        daemon=True)
    hilo.start()
    win.timeout(200)
    simbolos = {"pendiente": "·", "corriendo": "▶", "ok": "✓",
                "timeout": "⏱", "omitido": "—"}
    while hilo.is_alive():
        tecla = win.getch()
        if tecla in (ord("q"), ord("Q")):
            dash.abortar = True
            _DEADLINE_PASO[0] = time.time()
        elif tecla in (ord("s"), ord("S")):
            _DEADLINE_PASO[0] = time.time()
        elif tecla in (ord("+"), ord("-")) and _DEADLINE_PASO[0]:
            _DEADLINE_PASO[0] += 30 if tecla == ord("+") else -30
        foto = dash.foto()
        alto, ancho = win.getmaxyx()
        win.erase()
        try:
            win.addstr(0, 1, f"DASHBOARD · {nombre} · "
                             f"{foto['transcurrido']:.0f}s"
                             f"   q abortar · s saltar · +/- timeout",
                       curses.A_BOLD)
            y = 2
            for p in foto["pasos"]:
                restante = ""
                if p["estado"] == "corriendo" and p["timeout"]:
                    restante = f" · quedan {max(0, p['timeout'] - p['transcurrido']):.0f}s"
                win.addstr(y, 1, f"{simbolos.get(p['estado'], '?')} "
                                 f"{p['indice']}. {p['tipo']:<24} "
                                 f"{p['estado']:<10} {p['transcurrido']:.0f}s"
                                 f"{restante}"[:ancho - 2])
                y += 1
                if p["resultado"]:
                    win.addstr(y, 5, f"-> {p['resultado']}"[:ancho - 6])
                    y += 1
            y += 1
            for linea in foto["lineas"][-6:]:
                if y < alto - 1:
                    win.addstr(y, 1, linea[:ancho - 2])
                    y += 1
        except curses.error:
            pass
        win.refresh()
    win.timeout(-1)
    return dash


def selector_ejecucion_tui(win, cfg, nombre):
    """Selector en el panel en vivo: todas o solo una + timeout.

    Devuelve (solo, timeout) o None si se cancela.
    Teclas: a = todas · 1-9 = solo ese paso · t = timeout · q cancelar.
    """
    import curses
    perfil = cfg["perfiles"][nombre]
    pasos = perfil.get("pasos", [])
    timeout = cfg.get("timeout_paso", 300)
    win.timeout(-1)
    while True:
        alto, ancho = win.getmaxyx()
        win.erase()
        try:
            win.addstr(0, 1, f"EJECUTAR · {nombre}", curses.A_BOLD)
            win.addstr(1, 1, perfil.get("descripcion", "")[:ancho - 2])
            win.addstr(3, 1, f"Timeout por paso: {timeout or 'sin límite'}"
                             + ("s" if timeout else "")
                             + "   (t para cambiar, 0 = sin límite)")
            y = 5
            for i, p in enumerate(pasos, 1):
                win.addstr(y, 1, f"  {i}. {p.get('tipo')}"[:ancho - 2])
                y += 1
            win.addstr(y + 1, 1, "a = ejecutar todas · número = solo esa "
                                 "opción · t timeout · q cancelar")
        except curses.error:
            pass
        win.refresh()
        tecla = win.getch()
        if tecla in (ord("q"), ord("Q")):
            return None
        if tecla in (ord("a"), ord("A")):
            return (None, timeout)
        if ord("1") <= tecla <= ord("9"):
            solo = tecla - ord("0")
            if 1 <= solo <= len(pasos):
                return (solo, timeout)
        if tecla in (ord("t"), ord("T")):
            curses.echo()
            try:
                win.addstr(alto - 2, 1, "Timeout en segundos: ")
                texto = win.getstr(alto - 2, 23, 6).decode().strip()
                if texto.isdigit():
                    timeout = int(texto)
            except curses.error:
                pass
            curses.noecho()


# ------------------------------------------------------------- métricas /proc

def leer_cpu():
    """{cpu: (total, idle)} desde /proc/stat."""
    datos = {}
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            for ln in f:
                if ln.startswith("cpu"):
                    partes = ln.split()
                    valores = [int(v) for v in partes[1:]]
                    datos[partes[0]] = (sum(valores), valores[3] + valores[4])
    except OSError:
        pass
    return datos


def uso_cpu(anterior, actual):
    """{cpu: porcentaje} entre dos lecturas."""
    uso = {}
    for nombre, (total, idle) in actual.items():
        if nombre in anterior:
            dt = total - anterior[nombre][0]
            di = idle - anterior[nombre][1]
            uso[nombre] = 100.0 * (1 - di / dt) if dt > 0 else 0.0
    return uso


def leer_memoria():
    datos = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for ln in f:
                k, v = ln.split(":", 1)
                datos[k] = int(v.split()[0]) * 1024
    except OSError:
        pass
    total = datos.get("MemTotal", 0)
    libre = datos.get("MemAvailable", datos.get("MemFree", 0))
    return {"total": total, "usada": total - libre,
            "cache": datos.get("Cached", 0),
            "swap_total": datos.get("SwapTotal", 0),
            "swap_usada": datos.get("SwapTotal", 0) - datos.get("SwapFree", 0)}


def leer_discos():
    discos = []
    vistos = set()
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            for ln in f:
                dev, punto, tipo = ln.split()[:3]
                if not dev.startswith("/dev/") or punto in vistos:
                    continue
                vistos.add(punto)
                try:
                    u = shutil.disk_usage(punto)
                except OSError:
                    continue
                discos.append((punto, u.total, u.used))
    except OSError:
        pass
    return discos[:5]


def leer_red():
    """{interfaz: (rx_bytes, tx_bytes)} desde /proc/net/dev."""
    datos = {}
    try:
        with open("/proc/net/dev", encoding="utf-8") as f:
            for ln in f.readlines()[2:]:
                nombre, resto = ln.split(":", 1)
                campos = resto.split()
                datos[nombre.strip()] = (int(campos[0]), int(campos[8]))
    except OSError:
        pass
    return datos


def leer_procesos(n=8):
    """Top procesos por CPU desde /proc (aproximado por tiempo acumulado)."""
    procs = []
    hz = os.sysconf("SC_CLK_TCK")
    for nombre in os.listdir("/proc"):
        if not nombre.isdigit():
            continue
        try:
            with open(f"/proc/{nombre}/stat", encoding="utf-8") as f:
                campos = f.read().rsplit(") ", 1)
            comm = campos[0].split("(", 1)[1]
            resto = campos[1].split()
            utime, stime = int(resto[11]), int(resto[12])
            rss = int(resto[21]) * 4096
            procs.append((int(nombre), comm, (utime + stime) / hz, rss))
        except (OSError, IndexError, ValueError):
            continue
    procs.sort(key=lambda p: p[2], reverse=True)
    return procs[:n]


def fmt_bytes(n):
    for unidad in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unidad}"
        n /= 1024
    return f"{n:.1f} PiB"


# Gráfica braille estilo btop: cada carácter = 2 columnas x 4 filas de puntos
_BRAILLE = [[0x01, 0x08], [0x02, 0x10], [0x04, 0x20], [0x40, 0x80]]


def grafica_braille(valores, ancho, alto, maximo=None):
    """valores -> lista de `alto` cadenas de `ancho` caracteres braille."""
    if maximo is None:
        maximo = max(valores) if valores else 1
    if maximo <= 0:
        maximo = 1
    puntos = ancho * 2
    serie = list(valores)[-puntos:]
    serie = [0] * (puntos - len(serie)) + serie
    filas = []
    for fila in range(alto):
        umbral_base = (alto - 1 - fila) * 4  # en cuartos de carácter
        chars = []
        for col in range(ancho):
            codigo = 0x2800
            for sub in range(2):
                nivel = serie[col * 2 + sub] / maximo * alto * 4
                for dy in range(4):
                    if nivel > umbral_base + (3 - dy):
                        codigo |= _BRAILLE[dy][sub]
            chars.append(chr(codigo))
        filas.append("".join(chars))
    return filas


# ---------------------------------------------------------------- TUI (curses)

def tui(cfg):
    try:
        import curses
    except ImportError:
        print("curses no disponible; uso el menú ASCII.")
        return menu(cfg)

    def dibujar_panel(win, y, x, h, w, titulo, color):
        if h < 3 or w < 10:
            return
        win.attron(color)
        # addstr en la última columna/fila lanza curses.error en muchas
        # terminales (no puede avanzar el cursor): cada trazo va protegido.
        trazos = [(y, x, "╭" + "─" * (w - 2) + "╮"),
                  (y + h - 1, x, "╰" + "─" * (w - 2) + "╯"),
                  (y, x + 2, f" {titulo} ")]
        for i in range(1, h - 1):
            trazos.append((y + i, x, "│"))
            trazos.append((y + i, x + w - 1, "│"))
        for ty, tx, s in trazos:
            try:
                win.addstr(ty, tx, s)
            except Exception:
                pass
        win.attroff(color)

    def texto(win, y, x, s, color=0, ancho=None):
        if ancho:
            s = s[:ancho]
        try:
            win.addstr(y, x, s, color)
        except Exception:
            pass

    def barra_tui(win, y, x, ancho, pct, color):
        lleno = max(0, min(ancho, int(ancho * pct / 100)))
        texto(win, y, x, "█" * lleno, color)
        texto(win, y, x + lleno, "░" * (ancho - lleno))

    def principal(win):
        curses.curs_set(0)
        win.nodelay(True)
        win.timeout(1000)
        curses.start_color()
        curses.use_default_colors()
        pares = {"borde": 1, "titulo": 2, "ok": 3, "fallo": 4,
                 "aviso": 5, "grafica": 6, "acento": 7}
        curses.init_pair(1, curses.COLOR_CYAN, -1)
        curses.init_pair(2, curses.COLOR_WHITE, -1)
        curses.init_pair(3, curses.COLOR_GREEN, -1)
        curses.init_pair(4, curses.COLOR_RED, -1)
        curses.init_pair(5, curses.COLOR_YELLOW, -1)
        curses.init_pair(6, curses.COLOR_GREEN, -1)
        curses.init_pair(7, curses.COLOR_MAGENTA, -1)
        C = {k: curses.color_pair(v) for k, v in pares.items()}
        C["titulo"] |= curses.A_BOLD

        cpu_prev = leer_cpu()
        red_prev = leer_red()
        t_prev = time.time()
        hist_cpu, hist_rx, hist_tx = [], [], []
        drivers = {n: f(cfg) for n, f in COMPROBADORES}
        wifi = detectar_wifi(cfg)
        sdr = detectar_sdr(cfg)
        mensaje = ("Listo. q salir · 1-4 perfiles · i instalar · d drivers "
                   "· m monitor · w escáner · c cascada · g live 3D "
                   "registros · l live · v visuales")
        tick = 0

        while True:
            tecla = win.getch()
            if tecla in (ord("q"), ord("Q")):
                return 0
            if tecla in (ord("1"), ord("2"), ord("3"), ord("4")):
                nombre = list(cfg["perfiles"])[tecla - ord("1")]
                eleccion = selector_ejecucion_tui(win, cfg, nombre)
                if eleccion is not None:
                    solo, timeout = eleccion
                    dashboard_en_vivo(win, cfg, nombre, solo=solo,
                                      timeout=timeout)
                    mensaje = (f"Perfil {nombre} terminado. "
                               "q salir · 1-4 perfiles")
                win.clear()
                drivers = {n: f(cfg) for n, f in COMPROBADORES}
            elif tecla in (ord("i"), ord("I")):
                curses.endwin()
                instalar(cfg)
                input("\nEnter para volver al panel...")
                win.clear()
                drivers = {n: f(cfg) for n, f in COMPROBADORES}
            elif tecla in (ord("d"), ord("D"), ord("r"), ord("R")):
                drivers = {n: f(cfg) for n, f in COMPROBADORES}
                wifi, sdr = detectar_wifi(cfg), detectar_sdr(cfg)
                mensaje = "Comprobadores actualizados."
            elif tecla in (ord("m"), ord("M")):
                curses.endwin()
                accion = "off" if wifi["monitor"] else "on"
                print(paso_wifi_monitor(cfg, {"accion": accion}, print))
                input("\nEnter para volver al panel...")
                win.clear()
                wifi = detectar_wifi(cfg)
                drivers = {n: f(cfg) for n, f in COMPROBADORES}
            elif tecla in (ord("e"), ord("E")):
                curses.endwin()
                os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
                print(espectro_ascii(cfg, "fm", print))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("w"), ord("W")):
                curses.endwin()
                print(escaner_vivo(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("c"), ord("C")):
                curses.endwin()
                print(espectro_vivo(cfg, "fm"))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("x"), ord("X")):
                curses.endwin()
                print(lanzar_sdrangel(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("y"), ord("Y")):
                curses.endwin()
                print(lanzar_gqrx(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("g"), ord("G")):
                curses.endwin()
                dashboard_live_3d(cfg)
                win.clear()
            elif tecla in (ord("l"), ord("L")):
                curses.endwin()
                dashboard_live(cfg)
                win.clear()
            elif tecla in (ord("v"), ord("V")):
                curses.endwin()
                print(modo_visuales_rtl(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("s"), ord("S")):
                curses.endwin()
                print(modo_sintonizador(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("k"), ord("K")):
                curses.endwin()
                print(modo_calibracion_rtl(cfg))
                input("\nEnter para volver al panel...")
                win.clear()
            elif tecla in (ord("f"), ord("F")):
                curses.endwin()
                print(mostrar_frecuencias(cfg, limite=40))
                input("\nEnter para volver al panel...")
                win.clear()

            alto, ancho = win.getmaxyx()
            if alto < 24 or ancho < 90:
                win.erase()
                texto(win, 0, 0, f"Terminal pequeña ({ancho}x{alto}); "
                                 f"agranda a 90x24 o usa: panel-pc.py menu")
                win.refresh()
                continue

            ahora = time.time()
            dt = max(0.1, ahora - t_prev)
            cpu_act = leer_cpu()
            uso = uso_cpu(cpu_prev, cpu_act)
            cpu_prev = cpu_act
            red_act = leer_red()
            rx = tx = 0
            for iface, (r, t) in red_act.items():
                if iface == "lo" or iface not in red_prev:
                    continue
                rx += max(0, r - red_prev[iface][0]) / dt
                tx += max(0, t - red_prev[iface][1]) / dt
            red_prev = red_act
            t_prev = ahora
            hist_cpu.append(uso.get("cpu", 0))
            hist_rx.append(rx)
            hist_tx.append(tx)
            hist_cpu, hist_rx, hist_tx = hist_cpu[-200:], hist_rx[-200:], hist_tx[-200:]
            tick += 1
            if tick % 10 == 0:  # refresco lento de hardware
                wifi, sdr = detectar_wifi(cfg), detectar_sdr(cfg)

            win.erase()
            # cabecera
            distro_id, distro_nombre = detectar_distro()
            try:
                with open("/proc/uptime", encoding="utf-8") as f:
                    up = int(float(f.read().split()[0]))
            except OSError:
                up = 0
            cab = (f" panel-pc · {distro_nombre} · {os.uname().nodename} "
                   f"· up {up//3600:02d}:{(up%3600)//60:02d}:{up%60:02d} "
                   f"· {datetime.now().strftime('%H:%M:%S')} ")
            texto(win, 0, 0, cab[:ancho], C["titulo"])
            texto(win, 0, max(0, ancho - len(mensaje) - 1), mensaje, C["aviso"])

            col_izq = ancho * 55 // 100
            col_der = ancho - col_izq - 1  # -1: no tocar la última columna

            # --- panel CPU (izquierda arriba)
            nucleos = sorted([k for k in uso if k != "cpu"],
                             key=lambda k: int(k[3:]))
            h_cpu = 4 + min(len(nucleos), 8)
            dibujar_panel(win, 1, 0, h_cpu, col_izq, "cpu", C["borde"])
            graf = grafica_braille(hist_cpu, col_izq - 22, 3, maximo=100)
            for i, fila in enumerate(graf):
                texto(win, 2 + i, 2, fila, C["grafica"])
            texto(win, 2, col_izq - 18, f"total {uso.get('cpu', 0):5.1f}%", C["titulo"])
            temps = leer_temperaturas()
            if temps:
                t_max = max(temps.values())
                texto(win, 3, col_izq - 18, f"temp  {t_max:5.1f}°C",
                      C["fallo"] if t_max >= 85 else C["aviso"] if t_max >= 70
                      else C["ok"])
            for i, nucleo in enumerate(nucleos[:8]):
                y = 5 + i
                if y >= 1 + h_cpu - 1:
                    break
                texto(win, y, 2, f"{nucleo.upper():<5}{uso[nucleo]:5.1f}%")
                barra_tui(win, y, 14, col_izq - 16, uso[nucleo], C["grafica"])

            # --- panel memoria + discos (izquierda medio)
            mem = leer_memoria()
            discos = leer_discos()
            y0 = 1 + h_cpu
            h_mem = 5 + len(discos)
            dibujar_panel(win, y0, 0, h_mem, col_izq, "mem · discos", C["borde"])
            pct = 100 * mem["usada"] / mem["total"] if mem["total"] else 0
            texto(win, y0 + 1, 2,
                  f"RAM  {fmt_bytes(mem['usada'])} / {fmt_bytes(mem['total'])}  {pct:.0f}%")
            barra_tui(win, y0 + 1, 34, col_izq - 36, pct, C["acento"])
            pct_s = 100 * mem["swap_usada"] / mem["swap_total"] if mem["swap_total"] else 0
            texto(win, y0 + 2, 2,
                  f"Swap {fmt_bytes(mem['swap_usada'])} / {fmt_bytes(mem['swap_total'])}  {pct_s:.0f}%")
            barra_tui(win, y0 + 2, 34, col_izq - 36, pct_s, C["acento"])
            for i, (punto, total, usado) in enumerate(discos):
                pct_d = 100 * usado / total if total else 0
                texto(win, y0 + 4 + i, 2,
                      f"{punto:<12} {fmt_bytes(usado):>9} / {fmt_bytes(total):>9} {pct_d:3.0f}%")
                barra_tui(win, y0 + 4 + i, 40, col_izq - 42, pct_d, C["grafica"])

            # --- panel red (izquierda abajo)
            y0 = y0 + h_mem
            h_red = max(6, alto - y0 - 1)
            dibujar_panel(win, y0, 0, h_red, col_izq, "red", C["borde"])
            texto(win, y0 + 1, 2,
                  f"▼ {fmt_bytes(rx)}/s   ▲ {fmt_bytes(tx)}/s")
            graf_rx = grafica_braille(hist_rx, col_izq - 4, max(1, h_red - 3))
            for i, fila in enumerate(graf_rx):
                texto(win, y0 + 2 + i, 2, fila, C["grafica"])

            # --- panel WiFi (derecha arriba) con comprobador
            x0 = col_izq
            checks_wifi = drivers["WiFi RT3290"]
            h_wifi = 3 + len(checks_wifi)
            dibujar_panel(win, 1, x0, h_wifi, col_der,
                          f"wifi {cfg['interfaz_wifi']}"
                          + (" [MONITOR]" if wifi["monitor"] else ""),
                          C["borde"])
            for i, (est, txt) in enumerate(checks_wifi):
                texto(win, 2 + i, x0 + 2, MARCA[est], C[est])
                texto(win, 2 + i, x0 + 10, txt, 0, col_der - 12)

            # --- panel SDR con comprobador
            y0 = 1 + h_wifi
            checks_sdr = drivers["SDR RTL2832"]
            h_sdr = 3 + len(checks_sdr)
            dibujar_panel(win, y0, x0, h_sdr, col_der, "sdr RTL2832", C["borde"])
            for i, (est, txt) in enumerate(checks_sdr):
                texto(win, y0 + 1 + i, x0 + 2, MARCA[est], C[est])
                texto(win, y0 + 1 + i, x0 + 10, txt, 0, col_der - 12)

            # --- panel RF: frecuencias recibidas en el entorno
            y0 = y0 + h_sdr
            frecuencias = frecuencias_entorno(cfg, limite=5)
            h_rf = 3 + max(1, len(frecuencias))
            dibujar_panel(win, y0, x0, h_rf, col_der,
                          "rf · frecuencias del entorno [f]", C["borde"])
            if frecuencias:
                for i, e in enumerate(frecuencias):
                    texto(win, y0 + 1 + i, x0 + 2,
                          f"{e['freq_mhz']:>9.2f} MHz  {e['pico_db']:>6.1f} dB"
                          f"  x{e['veces']}  {e['servicio']}",
                          0, col_der - 4)
            else:
                texto(win, y0 + 1, x0 + 2,
                      "sin registro RF: corre entorno_rf", C["aviso"],
                      col_der - 4)

            # --- panel perfiles + herramientas
            y0 = y0 + h_rf
            h_perf = 3 + len(cfg["perfiles"]) + 2
            dibujar_panel(win, y0, x0, h_perf, col_der,
                          "perfiles automáticos", C["borde"])
            for i, (nombre, perfil) in enumerate(cfg["perfiles"].items()):
                texto(win, y0 + 1 + i, x0 + 2, f"[{i+1}] {nombre}", C["titulo"])
                texto(win, y0 + 1 + i, x0 + 24,
                      perfil.get("descripcion", ""), 0, col_der - 26)
            faltan = [h for h in HERRAMIENTAS if not shutil.which(h)]
            texto(win, y0 + 1 + len(cfg["perfiles"]), x0 + 2,
                  f"[i] instalar herramientas ({distro_id})"
                  + (f" — faltan {len(faltan)}" if faltan else " — completas"),
                  C["aviso"] if faltan else C["ok"], col_der - 4)

            # --- panel opciones (derecha)
            y0 = y0 + h_perf
            h_op = 8
            dibujar_panel(win, y0, x0, h_op, col_der,
                          "opciones", C["borde"])
            opciones = [
                "[g] live 3D registros   [l] dashboard live",
                "[v] visuales RTL        [f] frecuencias",
                "[k] calibración PPM     [s] sintonizador",
                "[x] SDRangel gráfico    [y] GQRX gráfico",
                "[w] escáner WiFi        [c] cascada SDR",
                "[m] monitor on/off      [d] drivers",
            ]
            for i, linea in enumerate(opciones):
                texto(win, y0 + 1 + i, x0 + 2, linea, C["titulo"],
                      col_der - 4)

            # --- panel procesos (derecha abajo)
            y0 = y0 + h_perf
            h_proc = max(4, alto - y0 - 1)
            dibujar_panel(win, y0, x0, h_proc, col_der, "procesos", C["borde"])
            texto(win, y0 + 1, x0 + 2, f"{'PID':>6} {'Programa':<18} {'CPU s':>8} {'Mem':>9}")
            for i, (pid, comm, cpu_s, rss) in enumerate(
                    leer_procesos(h_proc - 3)):
                texto(win, y0 + 2 + i, x0 + 2,
                      f"{pid:>6} {comm[:18]:<18} {cpu_s:8.1f} {fmt_bytes(rss):>9}",
                      0, col_der - 4)

            win.refresh()

    return curses.wrapper(principal)


# ------------------------------------------------- frecuencias del entorno

SERVICIOS_RF = [
    (24, 30, "HF / CB"), (50, 54, "6 m radioaficionado"),
    (54, 88, "TV VHF"), (88, 108, "FM comercial"),
    (108, 118, "VOR aeronáutico"), (118, 137, "Aviación VHF"),
    (137, 138, "Satélites NOAA"), (144, 148, "2 m radioaficionado"),
    (156, 158, "Marina VHF"), (162, 163, "NOAA meteorológico"),
    (174, 216, "TV VHF alta"), (430, 440, "70 cm / ISM 433"),
    (462, 468, "FRS/GMRS"), (470, 608, "TV UHF"),
    (608, 614, "Radioastronomía"), (614, 698, "TV UHF / LTE 600"),
    (698, 806, "LTE 700"), (806, 824, "Trunking 800"),
    (824, 849, "GSM850 subida"), (869, 894, "GSM850 bajada"),
    (902, 928, "ISM 915 (ELRS/Crossfire MX)"),
    (925, 960, "GSM900 bajada"), (1087, 1093, "ADS-B 1090"),
    (1164, 1300, "GPS/GNSS L5-L2"), (1525, 1610, "GPS L1 / satelital"),
]


def servicio_rf(freq_mhz):
    for lo, hi, nombre in SERVICIOS_RF:
        if lo <= freq_mhz < hi:
            return nombre
    return "sin atribuir"


def frecuencias_entorno(cfg, limite=30):
    """Listado de frecuencias recibidas en el entorno (registro RF).

    Lee registro-entorno-rf.csv (junto al panel o en capturas/), agrupa
    por frecuencia y devuelve las más fuertes con servicio y última vez.
    """
    filas = _filas_registro(cfg)
    if not filas:
        return []
    picos = []
    for fila in filas:
        try:
            picos.append(float(fila["pico_db"]))
        except (KeyError, TypeError, ValueError):
            pass
    if not picos:
        return []
    picos.sort()
    umbral = picos[len(picos) // 2] + 10  # mediana + 10 dB
    agrupadas = {}
    for fila in filas:
        try:
            pico = float(fila["pico_db"])
            freq = float(fila.get("pico_freq_mhz") or fila["freq_mhz"])
        except (KeyError, TypeError, ValueError):
            continue
        if pico < umbral:
            continue
        clave = round(freq, 2)
        entrada = agrupadas.setdefault(clave, {
            "freq_mhz": clave, "pico_db": pico, "veces": 0,
            "ultima_vez": "", "servicio": servicio_rf(clave)})
        entrada["pico_db"] = max(entrada["pico_db"], pico)
        entrada["veces"] += 1
        entrada["ultima_vez"] = max(entrada["ultima_vez"],
                                    fila.get("fecha_hora", ""))
    return sorted(agrupadas.values(),
                  key=lambda e: e["pico_db"], reverse=True)[:limite]


def mostrar_frecuencias(cfg, limite=30):
    frecuencias = frecuencias_entorno(cfg, limite)
    if not frecuencias:
        return ("Sin registro RF todavía: corre el registro del entorno "
                "(opción 16 o perfil entorno_rf) y vuelve aquí.")
    lineas = [f"{'MHz':>10}  {'pico dB':>8}  {'veces':>5}  "
              f"{'última vez':<16}  servicio"]
    for e in frecuencias:
        lineas.append(f"{e['freq_mhz']:>10.2f}  {e['pico_db']:>8.1f}  "
                      f"{e['veces']:>5}  {e['ultima_vez'][:16]:<16}  "
                      f"{e['servicio']}")
    return caja(f"FRECUENCIAS RECIBIDAS EN EL ENTORNO ({len(frecuencias)})",
                lineas)


def espectro_zoom(cfg, freq_mhz, ancho_mhz=2.0, log=print):
    """Espectro ASCII centrado en una frecuencia recibida."""
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    lo = max(24.0, freq_mhz - ancho_mhz / 2)
    hi = min(1766.0, freq_mhz + ancho_mhz / 2)
    destino = "/tmp/panel-sintonizador.csv"
    cmd = ["rtl_power", "-f", f"{lo:.2f}M:{hi:.2f}M:10k", "-g", "40",
           "-i", "1", "-1", destino]
    if cfg.get("ppm") is not None:
        cmd[1:1] = ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    codigo, out = correr(cmd, timeout=60)
    if codigo != 0 or not os.path.exists(destino):
        return f"rtl_power falló: {out.splitlines()[-1] if out else codigo}"
    puntos = leer_rtl_power(destino)
    if not puntos:
        return "sin datos de espectro"
    pico = max(puntos, key=lambda p: p[1])
    return (dibujar_espectro(puntos, f"{freq_mhz:.2f} MHz · "
                             f"{servicio_rf(freq_mhz)}")
            + f"\nPico: {pico[1]:.1f} dB en {pico[0]/1e6:.3f} MHz")


def accion_sugerida(freq_mhz):
    """Qué hacer al sintonizar según la banda de la frecuencia recibida."""
    if 88 <= freq_mhz < 108:
        return "fm"
    if 430 <= freq_mhz < 440:
        return "433"
    if 1087 <= freq_mhz < 1093:
        return "adsb"
    return "espectro"


def sintonizar(cfg, freq_mhz, log=print, segundos=60):
    """Sintoniza una frecuencia recibida y actúa según su banda."""
    accion = accion_sugerida(freq_mhz)
    log(f"Sintonizando {freq_mhz:.2f} MHz ({servicio_rf(freq_mhz)}) "
        f"-> {accion}")
    if accion == "fm":
        return paso_sdr_fm(cfg, {"freq_mhz": freq_mhz,
                                 "segundos": segundos}, log)
    if accion == "433":
        return paso_sdr_433(cfg, {"segundos": segundos}, log)
    if accion == "adsb":
        return paso_sdr_adsb(cfg, {"segundos": segundos}, log)
    return espectro_zoom(cfg, freq_mhz, log=log)


def modo_sintonizador(cfg, log=print):
    """Sintonizador por frecuencia recibida: elige del listado y sintoniza."""
    frecuencias = frecuencias_entorno(cfg, limite=20)
    if frecuencias:
        print(caja("SINTONIZADOR · FRECUENCIAS RECIBIDAS", [
            f"{i:>2}. {e['freq_mhz']:>9.2f} MHz  {e['pico_db']:>6.1f} dB"
            f"  x{e['veces']}  {e['servicio']}"
            for i, e in enumerate(frecuencias, 1)]))
    else:
        print("Sin registro RF todavía; escribe la frecuencia a mano.")
    eleccion = input("Número del listado o frecuencia en MHz: ").strip()
    if not eleccion:
        return "cancelado"
    if eleccion.isdigit() and 1 <= int(eleccion) <= len(frecuencias):
        freq = frecuencias[int(eleccion) - 1]["freq_mhz"]
    else:
        try:
            freq = float(eleccion.replace(",", "."))
        except ValueError:
            return f"frecuencia no válida: {eleccion!r}"
    if not 24 <= freq <= 1766:
        return f"fuera del rango del dongle (24-1766 MHz): {freq}"
    print(espectro_zoom(cfg, freq, log=log))
    accion = accion_sugerida(freq)
    if accion != "espectro":
        r = input(f"¿Ejecutar acción de banda ({accion}) 60s? [s/N] ")
        if r.strip().lower() in ("s", "si", "sí", "y"):
            return sintonizar(cfg, freq, log=log)
    return f"sintonizado {freq:.2f} MHz ({servicio_rf(freq)})"


# ------------------------------------------------------- visuales RTL

def color_potencia(db, lo, hi):
    """ANSI 256: azul (frío) -> cian -> verde -> amarillo -> rojo."""
    if hi <= lo:
        hi = lo + 1
    t = max(0.0, min(1.0, (db - lo) / (hi - lo)))
    escala = [17, 21, 27, 33, 39, 45, 51, 50, 49, 48, 47, 46,
              82, 118, 154, 190, 226, 220, 214, 208, 202, 196]
    return escala[int(t * (len(escala) - 1))]


def cascada_color(cfg, banda="fm", log=print):
    """1. Cascada en color con max-hold (Ctrl+C para salir)."""
    if banda not in BANDAS_SDR:
        return f"banda desconocida: {banda} (usa {', '.join(BANDAS_SDR)})"
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    lo, hi, titulo = BANDAS_SDR[banda]
    print(f"CASCADA {titulo} ({lo/1e6:.0f}-{hi/1e6:.0f} MHz) · Ctrl+C salir")
    max_hold = None
    try:
        while True:
            destino = "/tmp/panel-cascada.csv"
            cmd = ["rtl_power", "-f",
                   f"{lo/1e6:.0f}M:{hi/1e6:.0f}M:100k", "-g", "40",
                   "-i", "1", "-1", destino]
            if cfg.get("ppm") is not None:
                cmd[1:1] = ["-p", str(cfg["ppm"])]
            codigo, _ = correr(cmd, timeout=60)
            if codigo != 0 or not os.path.exists(destino):
                return "rtl_power falló"
            puntos = leer_rtl_power(destino)
            if not puntos:
                continue
            dbs = [db for _, db in puntos]
            if max_hold is None or len(max_hold) != len(dbs):
                max_hold = list(dbs)
            max_hold = [max(a, b) for a, b in zip(max_hold, dbs)]
            piso, techo = min(dbs), max(max_hold)
            fila = "".join(
                f"\033[48;5;{color_potencia(db, piso, techo)}m "
                for db in dbs) + "\033[0m"
            marca = "".join("^" if db >= mh - 0.5 else " "
                            for db, mh in zip(dbs, max_hold))
            print(fila)
            print(marca + f"  pico {techo:.0f} dB")
    except KeyboardInterrupt:
        return "cascada detenida"


def _filas_registro(cfg):
    import csv as _csv
    filas = []
    for ruta in (os.path.join(BASE, "registro-entorno-rf.csv"),
                 os.path.join(cfg["carpeta_capturas"],
                              "registro-entorno-rf.csv")):
        if os.path.exists(ruta):
            try:
                with open(ruta, newline="", encoding="utf-8") as f:
                    filas = list(_csv.DictReader(f))
            except OSError:
                filas = []
            if filas:
                break
    # Señales del live 3D: mismo formato, para que todos los modos
    # (frecuencias, calor, radar, ocupación, mapa, gemelo) las vean.
    ruta_s = os.path.join(cfg["carpeta_capturas"], "senales-registro.csv")
    if os.path.exists(ruta_s):
        try:
            with open(ruta_s, newline="", encoding="utf-8") as f:
                for s in _csv.DictReader(f):
                    filas.append({
                        "fecha_hora": s.get("fecha_hora", ""),
                        "sweep_id": "live3d-" + s.get("fecha_hora", "")[:16],
                        "freq_mhz": s.get("freq_mhz", ""),
                        "pico_db": s.get("potencia_db", ""),
                        "pico_freq_mhz": s.get("freq_mhz", "")})
        except OSError:
            pass
    return filas


def mapa_calor_banda_hora(cfg):
    """2. Mapa de calor: bandas x horas desde el registro RF."""
    filas = _filas_registro(cfg)
    if not filas:
        return "Sin registro RF: corre el registro del entorno primero."
    bandas = [(88, 108, "FM"), (118, 137, "Aviación"),
              (430, 440, "433"), (470, 608, "TV UHF"),
              (698, 806, "LTE700"), (824, 960, "GSM"),
              (902, 928, "915"), (1087, 1093, "ADS-B")]
    rejilla = {nombre: [[] for _ in range(24)] for _, _, nombre in bandas}
    for fila in filas:
        try:
            freq = float(fila.get("pico_freq_mhz") or fila["freq_mhz"])
            pico = float(fila["pico_db"])
            hora = int(fila["fecha_hora"][11:13])
        except (KeyError, TypeError, ValueError):
            continue
        for lo, hi, nombre in bandas:
            if lo <= freq < hi:
                rejilla[nombre][hora].append(pico)
    lineas = ["     " + "".join(f"{h:>3}" for h in range(24))]
    for _, _, nombre in bandas:
        celdas = []
        for hora in range(24):
            valores = rejilla[nombre][hora]
            if not valores:
                celdas.append("  .")
            else:
                media = sum(valores) / len(valores)
                celdas.append(
                    f"\033[48;5;{color_potencia(media, 0, 60)}m  \033[0m ")
        lineas.append(f"{nombre:>6} " + "".join(celdas))
    return caja("MAPA DE CALOR BANDA x HORA (potencia media)",
                lineas, ancho=86)


def constelacion_iq(cfg, freq_mhz, log=print):
    """3. Constelación IQ: nube I/Q de una captura corta."""
    if not shutil.which("rtl_sdr"):
        return "rtl_sdr no está instalado (paquete rtl-sdr)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    destino = "/tmp/panel-constelacion.cu8"
    cmd = ["timeout", "2", "rtl_sdr", "-f", f"{freq_mhz}M",
           "-s", "1.024M", "-g", "40", destino]
    if cfg.get("ppm") is not None:
        cmd[2:2] = ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    correr(cmd, timeout=15)
    if not os.path.exists(destino):
        return "sin captura IQ"
    with open(destino, "rb") as f:
        datos = f.read(200000)
    ancho, alto = 61, 25
    rejilla = [[" "] * ancho for _ in range(alto)]
    for i in range(0, len(datos) - 1, 20):
        x = (datos[i] - 127.5) / 127.5
        y = (datos[i + 1] - 127.5) / 127.5
        cx = int((x + 1) / 2 * (ancho - 1))
        cy = int((1 - (y + 1) / 2) * (alto - 1))
        if 0 <= cx < ancho and 0 <= cy < alto:
            rejilla[cy][cx] = "·" if rejilla[cy][cx] == " " else "•"
    rejilla[alto // 2] = ["-" if c == " " else c for c in rejilla[alto // 2]]
    for fila in rejilla:
        fila[ancho // 2] = "|" if fila[ancho // 2] == " " else fila[ancho // 2]
    return caja(f"CONSTELACIÓN IQ · {freq_mhz:.2f} MHz "
                f"({servicio_rf(freq_mhz)})",
                ["".join(f) for f in rejilla], ancho=ancho + 4)


def radar_frecuencias(cfg):
    """4. Radar: frecuencias recibidas en círculo log 24-1766 MHz."""
    import math
    frecuencias = frecuencias_entorno(cfg, limite=40)
    if not frecuencias:
        return "Sin registro RF: corre el registro del entorno primero."
    ancho, alto = 61, 25
    rejilla = [[" "] * ancho for _ in range(alto)]
    for fila in rejilla:
        fila[ancho // 2] = "|"
    rejilla[alto // 2] = ["-"] * ancho
    rejilla[alto // 2][ancho // 2] = "+"
    lo, hi = math.log10(24), math.log10(1766)
    for e in frecuencias:
        angulo = (math.log10(max(24, e["freq_mhz"])) - lo) / (hi - lo) \
            * 2 * math.pi - math.pi / 2
        radio = 0.35 + 0.6 * max(0.0, min(1.0, e["pico_db"] / 60))
        cx = int(ancho // 2 + math.cos(angulo) * radio * (ancho // 2 - 1))
        cy = int(alto // 2 + math.sin(angulo) * radio * (alto // 2 - 1))
        if 0 <= cx < ancho and 0 <= cy < alto:
            rejilla[cy][cx] = "•" if e["pico_db"] >= 40 else "·"
    leyenda = [f"{e['freq_mhz']:.2f} MHz {e['pico_db']:.0f} dB "
               f"{e['servicio']}" for e in frecuencias[:5]]
    return caja("RADAR DE FRECUENCIAS (ángulo=frecuencia, radio=potencia)",
                ["".join(f) for f in rejilla] + [""] + leyenda,
                ancho=ancho + 4)


def ocupacion_servicios(cfg):
    """5. Barras de ocupación por servicio desde el registro RF."""
    filas = _filas_registro(cfg)
    if not filas:
        return "Sin registro RF: corre el registro del entorno primero."
    picos = []
    for fila in filas:
        try:
            picos.append(float(fila["pico_db"]))
        except (KeyError, TypeError, ValueError):
            pass
    if not picos:
        return "Registro sin datos de potencia."
    picos.sort()
    umbral = picos[len(picos) // 2] + 10
    total, activos = {}, {}
    for fila in filas:
        try:
            freq = float(fila.get("pico_freq_mhz") or fila["freq_mhz"])
            pico = float(fila["pico_db"])
        except (KeyError, TypeError, ValueError):
            continue
        servicio = servicio_rf(freq)
        total[servicio] = total.get(servicio, 0) + 1
        if pico >= umbral:
            activos[servicio] = activos.get(servicio, 0) + 1
    lineas = []
    for servicio in sorted(total, key=lambda s: -activos.get(s, 0)):
        pct = 100 * activos.get(servicio, 0) / total[servicio]
        lineas.append(f"{servicio:<28} {barra(pct, 100, 24)} {pct:5.1f}% "
                      f"({activos.get(servicio, 0)}/{total[servicio]})")
    return caja("OCUPACIÓN POR SERVICIO", lineas)


def smeter_en_vivo(cfg, freq_mhz, log=print):
    """6. S-meter grande en vivo para orientar la antena (Ctrl+C salir)."""
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    print(f"S-METER {freq_mhz:.2f} MHz ({servicio_rf(freq_mhz)}) · "
          "mueve la antena buscando el máximo · Ctrl+C salir")
    mejor = -999
    try:
        while True:
            destino = "/tmp/panel-smeter.csv"
            cmd = ["rtl_power", "-f",
                   f"{freq_mhz-0.1:.2f}M:{freq_mhz+0.1:.2f}M:10k",
                   "-g", "40", "-i", "1", "-1", destino]
            if cfg.get("ppm") is not None:
                cmd[1:1] = ["-p", str(cfg["ppm"])]
            codigo, _ = correr(cmd, timeout=30)
            if codigo != 0 or not os.path.exists(destino):
                return "rtl_power falló"
            puntos = leer_rtl_power(destino)
            if not puntos:
                continue
            pico = max(db for _, db in puntos)
            mejor = max(mejor, pico)
            nivel = max(0.0, min(1.0, (pico + 20) / 80))
            color = color_potencia(pico, -20, 60)
            print(f"\r\033[48;5;{color}m{'█' * int(nivel * 50):<50}\033[0m "
                  f"{pico:6.1f} dB  máx {mejor:.1f}", end="", flush=True)
    except KeyboardInterrupt:
        print()
        return f"S-meter detenido; máximo {mejor:.1f} dB en {freq_mhz} MHz"


def mapa_adsb(cfg, segundos=30):
    """7. Mapa ASCII de aviones ADS-B (dump1090 aircraft.json)."""
    import glob as _glob
    import json as _json
    rutas = _rutas_aircraft(cfg)
    aviones = []
    for ruta in rutas:
        try:
            with open(ruta, encoding="utf-8") as f:
                aviones = _json.load(f).get("aircraft", [])
            if aviones:
                break
        except (OSError, ValueError):
            continue
    if not aviones:
        return ("Sin datos ADS-B: arranca dump1090 (opción 19) y vuelve; "
                "el mapa lee su aircraft.json.")
    con_pos = [a for a in aviones if a.get("lat") and a.get("lon")]
    if not con_pos:
        return f"{len(aviones)} aviones sin posición todavía."
    lat0 = sum(a["lat"] for a in con_pos) / len(con_pos)
    lon0 = sum(a["lon"] for a in con_pos) / len(con_pos)
    ancho, alto = 61, 21
    rejilla = [[" "] * ancho for _ in range(alto)]
    rejilla[alto // 2][ancho // 2] = "+"
    for a in con_pos:
        cx = int(ancho // 2 + (a["lon"] - lon0) * 20)
        cy = int(alto // 2 - (a["lat"] - lat0) * 20)
        if 0 <= cx < ancho and 0 <= cy < alto:
            rejilla[cy][cx] = "✈"
    lista = [f"{a.get('flight', a.get('hex', '?')).strip():<10} "
             f"{a.get('alt_baro', '?')} ft  {a.get('gs', '?')} kt"
             for a in con_pos[:8]]
    return caja(f"MAPA ADS-B ({len(con_pos)} aviones con posición)",
                ["".join(f) for f in rejilla] + [""] + lista,
                ancho=ancho + 4)


VISUALES_RTL = {
    "cascada": "Cascada en color con max-hold",
    "calor": "Mapa de calor banda x hora",
    "constelacion": "Constelación IQ del sintonizador",
    "radar": "Radar de frecuencias recibidas",
    "ocupacion": "Barras de ocupación por servicio",
    "smeter": "S-meter en vivo (orientar antena)",
    "adsb": "Mapa ASCII de aviones ADS-B",
}


def modo_visuales_rtl(cfg, log=print):
    print(caja("VISUALES RTL", [f"{i}. {nombre} — {desc}"
                                for i, (nombre, desc)
                                in enumerate(VISUALES_RTL.items(), 1)]))
    eleccion = input("Visual (número o nombre): ").strip().lower()
    nombres = list(VISUALES_RTL)
    if eleccion.isdigit() and 1 <= int(eleccion) <= len(nombres):
        eleccion = nombres[int(eleccion) - 1]
    return ejecutar_visual(cfg, eleccion, log=log)


def ejecutar_visual(cfg, nombre, freq_mhz=None, log=print):
    if nombre == "cascada":
        banda = input(f"Banda {list(BANDAS_SDR)} [fm]: ").strip().lower() \
            if freq_mhz is None else "fm"
        return cascada_color(cfg, banda or "fm", log)
    if nombre == "calor":
        return mapa_calor_banda_hora(cfg)
    if nombre == "radar":
        return radar_frecuencias(cfg)
    if nombre == "ocupacion":
        return ocupacion_servicios(cfg)
    if nombre == "adsb":
        return mapa_adsb(cfg)
    if nombre in ("constelacion", "smeter"):
        if freq_mhz is None:
            frecuencias = frecuencias_entorno(cfg, limite=10)
            for i, e in enumerate(frecuencias, 1):
                print(f"  {i}. {e['freq_mhz']:.2f} MHz  {e['servicio']}")
            eleccion = input("Número o frecuencia MHz: ").strip()
            if eleccion.isdigit() and 1 <= int(eleccion) <= len(frecuencias):
                freq_mhz = frecuencias[int(eleccion) - 1]["freq_mhz"]
            else:
                try:
                    freq_mhz = float(eleccion.replace(",", "."))
                except ValueError:
                    return f"frecuencia no válida: {eleccion!r}"
        if nombre == "constelacion":
            return constelacion_iq(cfg, freq_mhz, log)
        return smeter_en_vivo(cfg, freq_mhz, log)
    return f"visual desconocida: {nombre} (usa {', '.join(VISUALES_RTL)})"


def dashboard_live(cfg):
    """Dashboard modo live: espectro + cascada + frecuencias en vivo.

    Teclas: b cambiar banda · q salir. Actualiza con rtl_power continuo.
    """
    import curses
    import threading
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    estado = {"banda": "fm", "puntos": [], "cascada": [], "error": "",
              "seguir": True, "actualizado": None}

    def barrer():
        while estado["seguir"]:
            lo, hi, _ = BANDAS_SDR[estado["banda"]]
            destino = "/tmp/panel-live.csv"
            cmd = ["rtl_power", "-f",
                   f"{lo/1e6:.0f}M:{hi/1e6:.0f}M:100k", "-g", "40",
                   "-i", "1", "-1", destino]
            if cfg.get("ppm") is not None:
                cmd[1:1] = ["-p", str(cfg["ppm"])]
            codigo, out = correr(cmd, timeout=60)
            if codigo != 0 or not os.path.exists(destino):
                estado["error"] = out.splitlines()[-1] if out else "rtl_power falló"
                time.sleep(2)
                continue
            puntos = leer_rtl_power(destino)
            if puntos:
                estado["puntos"] = puntos
                estado["cascada"] = (estado["cascada"] + [puntos])[-12:]
                estado["actualizado"] = time.time()
                estado["error"] = ""

    def principal(win):
        curses.curs_set(0)
        win.timeout(250)
        hilo = threading.Thread(target=barrer, daemon=True)
        hilo.start()
        bandas = list(BANDAS_SDR)
        while True:
            tecla = win.getch()
            if tecla in (ord("q"), ord("Q")):
                estado["seguir"] = False
                return 0
            if tecla in (ord("b"), ord("B")):
                i = bandas.index(estado["banda"])
                estado["banda"] = bandas[(i + 1) % len(bandas)]
                estado["cascada"] = []
            alto, ancho = win.getmaxyx()
            win.erase()
            lo, hi, titulo = BANDAS_SDR[estado["banda"]]
            try:
                win.addstr(0, 1, f"DASHBOARD LIVE · {titulo} "
                                 f"({lo/1e6:.0f}-{hi/1e6:.0f} MHz) · "
                                 f"PPM {cfg.get('ppm')} · b banda · q salir",
                           curses.A_BOLD)
                puntos = estado["puntos"]
                if estado["error"]:
                    win.addstr(2, 1, f"[!] {estado['error']}"[:ancho - 2])
                if puntos:
                    dbs = [db for _, db in puntos]
                    piso, techo = min(dbs), max(dbs)
                    cols = max(10, ancho - 34)
                    grupo = max(1, len(dbs) // cols)
                    barras = [max(dbs[i:i + grupo])
                              for i in range(0, len(dbs), grupo)][:cols]
                    for nivel in range(8, 0, -1):
                        umbral = piso + (techo - piso) * nivel / 8
                        fila = "".join("#" if db >= umbral else " "
                                       for db in barras)
                        win.addstr(2 + 8 - nivel, 1, fila[:ancho - 2])
                    pico = max(puntos, key=lambda p: p[1])
                    win.addstr(11, 1, f"Pico {pico[1]:.1f} dB en "
                                      f"{pico[0]/1e6:.2f} MHz "
                                      f"({servicio_rf(pico[0]/1e6)})")
                    y = 13
                    for fila_puntos in estado["cascada"]:
                        fdbs = [db for _, db in fila_puntos]
                        grupo = max(1, len(fdbs) // cols)
                        celdas = [max(fdbs[i:i + grupo])
                                  for i in range(0, len(fdbs), grupo)][:cols]
                        linea = "".join(
                            " .:-=+*#%@"[max(0, min(9, int(
                                (db - piso) / max(1, techo - piso) * 9)))]
                            for db in celdas)
                        if y < alto - 8:
                            win.addstr(y, 1, linea[:ancho - 2])
                        y += 1
                frecuencias = frecuencias_entorno(cfg, limite=5)
                y = alto - 7
                win.addstr(y, 1, "Frecuencias del entorno:", curses.A_BOLD)
                for i, e in enumerate(frecuencias):
                    win.addstr(y + 1 + i, 1,
                               f"  {e['freq_mhz']:>9.2f} MHz "
                               f"{e['pico_db']:>6.1f} dB  {e['servicio']}"
                               [:ancho - 2])
                if not frecuencias:
                    win.addstr(y + 1, 1, "  sin registro RF todavía")
            except curses.error:
                pass
            win.refresh()

    return curses.wrapper(principal)


# ------------------------------------------- registro NFC y dispositivos RTL

def mostrar_registro_nfc(cfg, limite=20):
    """Registro NFC leído por el teléfono (el dongle no llega a 13.56 MHz).

    Lee nfc-registro.csv sincronizado desde Termux (panel/ o capturas/).
    """
    import csv as _csv
    for ruta in (os.path.join(BASE, "nfc-registro.csv"),
                 os.path.join(cfg["carpeta_capturas"], "nfc-registro.csv")):
        if os.path.exists(ruta):
            try:
                with open(ruta, newline="", encoding="utf-8") as f:
                    filas = list(_csv.DictReader(f))
            except OSError:
                filas = []
            if filas:
                lineas = [f"{f.get('fecha_hora', '')[:16]:<16} "
                          f"{f.get('id', '?'):<16} {f.get('tipo_tag', '')} "
                          f"{(f.get('uri') or f.get('payloads') or '')[:30]}"
                          for f in filas[-limite:]]
                return caja(f"REGISTRO NFC ({len(filas)} lecturas)", lineas)
    return ("Sin registro NFC todavía. El RTL2832 no recibe 13.56 MHz; "
            "el NFC lo lee tu teléfono: en Termux corre nfc-registro.py "
            "del kit y sincroniza nfc-registro.csv (opción 32 o control "
            "remoto subir), y aquí aparecerá el listado.")


def _ruta_dispositivos(cfg):
    return os.path.join(cfg["carpeta_capturas"], "dispositivos-rtl.csv")


def leer_dispositivos_rtl(cfg):
    import csv as _csv
    ruta = _ruta_dispositivos(cfg)
    if not os.path.exists(ruta):
        return {}
    try:
        with open(ruta, newline="", encoding="utf-8") as f:
            return {f["clave"]: f for f in _csv.DictReader(f)}
    except OSError:
        return {}


def registrar_dispositivos_rtl(cfg, segundos=60, log=print):
    """Escucha rtl_433 y registra dispositivos inalámbricos del entorno.

    Registro persistente en capturas/dispositivos-rtl.csv: primera vez,
    última vez, conteo y último dato (temperatura, batería, etc.).
    """
    import csv as _csv
    if not shutil.which("rtl_433"):
        return "rtl_433 no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    cmd = ["timeout", str(segundos), "rtl_433", "-f", "433.92M",
           "-f", "868M", "-f", "915M", "-H", "10", "-F", "json"]
    if cfg.get("ppm") is not None:
        cmd += ["-p", str(cfg["ppm"])]
    log(f"$ {' '.join(cmd)}")
    _, out = correr(cmd, timeout=segundos + 15)
    dispositivos = leer_dispositivos_rtl(cfg)
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    nuevos = 0
    for linea in out.splitlines():
        datos = parsear_rtl433(linea)
        if not datos:
            continue
        clave = f"{datos.get('model')}|{datos.get('id', '?')}|" \
                f"{datos.get('channel', '')}"
        dato = ", ".join(f"{k}={v}" for k, v in datos.items()
                         if k not in ("time", "model", "id", "channel",
                                      "mic", "mod", "freq", "rssi", "snr",
                                      "noise"))[:60]
        if clave in dispositivos:
            entrada = dispositivos[clave]
            entrada["ultima_vez"] = ahora
            entrada["veces"] = str(int(entrada.get("veces", 0)) + 1)
            entrada["ultimo_dato"] = dato
        else:
            dispositivos[clave] = {
                "clave": clave, "modelo": datos.get("model", "?"),
                "id": str(datos.get("id", "?")),
                "primera_vez": ahora, "ultima_vez": ahora,
                "veces": "1", "ultimo_dato": dato}
            nuevos += 1
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    campos = ["clave", "modelo", "id", "primera_vez", "ultima_vez",
              "veces", "ultimo_dato"]
    with open(_ruta_dispositivos(cfg), "w", newline="",
              encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        for entrada in dispositivos.values():
            w.writerow({c: entrada.get(c, "") for c in campos})
    return (f"{nuevos} dispositivos nuevos; registro total "
            f"{len(dispositivos)} en {_ruta_dispositivos(cfg)}\n"
            + mostrar_dispositivos_rtl(cfg))


def mostrar_dispositivos_rtl(cfg, limite=25):
    dispositivos = leer_dispositivos_rtl(cfg)
    if not dispositivos:
        return ("Sin dispositivos registrados: corre el registro RTL "
                "(menú 39) cerca de sensores/mandos 433-915 MHz.")
    ordenados = sorted(dispositivos.values(),
                       key=lambda e: e.get("ultima_vez", ""), reverse=True)
    lineas = [f"{e['modelo'][:26]:<26} id={e['id']:<8} x{e['veces']:<4} "
              f"últ. {e['ultima_vez'][:16]}  {e['ultimo_dato'][:28]}"
              for e in ordenados[:limite]]
    return caja(f"DISPOSITIVOS INALÁMBRICOS RTL ({len(dispositivos)})",
                lineas)


def mapa_senales_entorno(cfg):
    """Mapa de señales del entorno: frecuencias + dispositivos + NFC.

    Vista terminal (frecuencia log x potencia) y mapa HTML en capturas/.
    """
    import html as _html
    import math
    frecuencias = frecuencias_entorno(cfg, limite=60)
    dispositivos = leer_dispositivos_rtl(cfg)
    if not frecuencias and not dispositivos:
        return ("Sin señales registradas: corre el registro del entorno "
                "y el registro de dispositivos primero.")
    ancho, alto = 72, 18
    rejilla = [[" "] * ancho for _ in range(alto)]
    lo, hi = math.log10(24), math.log10(1766)
    for e in frecuencias:
        cx = int((math.log10(max(24, e["freq_mhz"])) - lo) / (hi - lo)
                 * (ancho - 1))
        cy = int((1 - max(0.0, min(1.0, e["pico_db"] / 60))) * (alto - 1))
        rejilla[cy][cx] = "•" if e["pico_db"] >= 40 else "·"
    eje = "".join("|" if f in (88, 433, 915, 1090) else "-"
                  for f in [10 ** (lo + (hi - lo) * i / (ancho - 1))
                            for i in range(ancho)])
    lineas = ["".join(f) for f in rejilla] + [eje,
              "24MHz    FM      433        915   ADS-B        1766MHz"]
    # Mapa HTML compartible
    puntos = []
    for e in frecuencias:
        x = (math.log10(max(24, e["freq_mhz"])) - lo) / (hi - lo) * 100
        y = 100 - max(0.0, min(1.0, e["pico_db"] / 60)) * 100
        puntos.append(
            f'<div class="p" style="left:{x:.1f}%;top:{y:.1f}%" '
            f'title="{e["freq_mhz"]:.2f} MHz · {e["pico_db"]:.0f} dB · '
            f'{_html.escape(e["servicio"])}"></div>')
    lista_disp = "".join(
        f"<li>{_html.escape(d['modelo'])} id={_html.escape(d['id'])} "
        f"x{d['veces']} · {_html.escape(d['ultimo_dato'])}</li>"
        for d in dispositivos.values())
    lista_freq = "".join(
        f"<tr><td>{e['freq_mhz']:.2f}</td><td>{e['pico_db']:.1f}</td>"
        f"<td>{e['veces']}</td><td>{_html.escape(e['servicio'])}</td></tr>"
        for e in frecuencias[:30])
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    destino = os.path.join(cfg["carpeta_capturas"], "mapa-senales.html")
    with open(destino, "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>Mapa de señales del entorno</title><style>
body{{background:#0b1020;color:#e8ecf8;font-family:system-ui;margin:24px}}
.mapa{{position:relative;height:420px;background:linear-gradient(#16204a,#0b1020);
border:1px solid #334;border-radius:12px}}
.p{{position:absolute;width:10px;height:10px;border-radius:50%;
background:#4ade80;box-shadow:0 0 12px #4ade80;transform:translate(-50%,-50%)}}
table{{border-collapse:collapse}}td,th{{padding:4px 12px;border-bottom:1px solid #334}}
</style></head><body><h1>Mapa de señales del entorno</h1>
<p>Eje X: frecuencia 24-1766 MHz (log) · Eje Y: potencia</p>
<div class="mapa">{''.join(puntos)}</div>
<h2>Frecuencias recibidas</h2>
<table><tr><th>MHz</th><th>pico dB</th><th>veces</th><th>servicio</th></tr>
{lista_freq}</table>
<h2>Dispositivos inalámbricos RTL ({len(dispositivos)})</h2>
<ul>{lista_disp or '<li>sin dispositivos registrados</li>'}</ul>
</body></html>""")
    resumen = [f"{len(frecuencias)} frecuencias · "
               f"{len(dispositivos)} dispositivos RTL",
               f"Mapa HTML: {destino}"]
    return caja("MAPA DE SEÑALES DEL ENTORNO",
                lineas + [""] + resumen, ancho=ancho + 4)


def gemelo_digital_entorno(cfg):
    """Gemelo digital RF: línea base del entorno + anomalías.

    Línea base por frecuencia (mediana de pico, sesiones, horas activas)
    desde el registro; anomalías = último barrido contra la base.
    Guarda capturas/gemelo-entorno.json.
    """
    import json as _json
    filas = _filas_registro(cfg)
    if not filas:
        return ("Sin registro RF: corre el registro del entorno varias "
                "veces (distintos horarios) y vuelve.")
    por_freq, barridos = {}, {}
    for fila in filas:
        try:
            freq = round(float(fila.get("pico_freq_mhz")
                               or fila["freq_mhz"]), 2)
            pico = float(fila["pico_db"])
        except (KeyError, TypeError, ValueError):
            continue
        entrada = por_freq.setdefault(freq, {"picos": [], "horas": set(),
                                             "ultima_vez": ""})
        entrada["picos"].append(pico)
        if len(fila.get("fecha_hora", "")) >= 13:
            entrada["horas"].add(fila["fecha_hora"][11:13])
        entrada["ultima_vez"] = max(entrada["ultima_vez"],
                                    fila.get("fecha_hora", ""))
        barridos.setdefault(fila.get("sweep_id", "?"), {})[freq] = pico
    picos_todos = sorted(p for e in por_freq.values() for p in e["picos"])
    umbral = picos_todos[len(picos_todos) // 2] + 10
    base = {}
    for freq, e in por_freq.items():
        valores = sorted(e["picos"])
        mediana = valores[len(valores) // 2]
        if mediana >= umbral or max(valores) >= umbral + 10:
            base[str(freq)] = {
                "freq_mhz": freq, "pico_mediano_db": round(mediana, 1),
                "pico_max_db": round(max(valores), 1),
                "mediciones": len(valores),
                "horas_activas": sorted(e["horas"]),
                "ultima_vez": e["ultima_vez"],
                "servicio": servicio_rf(freq)}
    ultimo_id = sorted(barridos)[-1] if barridos else None
    # La línea base excluye el último barrido: así lo nuevo se ve nuevo.
    if ultimo_id and len(barridos) > 1:
        for freq in list(por_freq):
            if freq in barridos[ultimo_id] \
                    and len(por_freq[freq]["picos"]) == 1:
                del por_freq[freq]
                base.pop(str(freq), None)
    anomalias = []
    if ultimo_id and len(barridos) > 1:
        for freq, pico in barridos[ultimo_id].items():
            if pico < umbral:
                continue
            conocida = base.get(str(freq))
            if conocida is None:
                anomalias.append(f"NUEVA {freq:.2f} MHz ({pico:.0f} dB, "
                                 f"{servicio_rf(freq)})")
            elif pico - conocida["pico_mediano_db"] >= 12:
                anomalias.append(
                    f"SUBIÓ {freq:.2f} MHz: {pico:.0f} dB vs mediana "
                    f"{conocida['pico_mediano_db']:.0f} dB "
                    f"({servicio_rf(freq)})")
        for freq_txt, conocida in base.items():
            if float(freq_txt) not in barridos[ultimo_id] \
                    and conocida["mediciones"] >= 3:
                anomalias.append(
                    f"DESAPARECIÓ {conocida['freq_mhz']:.2f} MHz "
                    f"({conocida['servicio']}, vista "
                    f"{conocida['mediciones']} veces)")
    dispositivos = leer_dispositivos_rtl(cfg)
    gemelo = {"generado": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "barridos": len(barridos), "umbral_db": round(umbral, 1),
              "linea_base": base, "anomalias_ultimo_barrido": anomalias,
              "dispositivos": len(dispositivos)}
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    destino = os.path.join(cfg["carpeta_capturas"], "gemelo-entorno.json")
    with open(destino, "w", encoding="utf-8") as f:
        _json.dump(gemelo, f, indent=2, ensure_ascii=False)
    principales = sorted(base.values(),
                         key=lambda e: -e["pico_mediano_db"])[:10]
    lineas = [f"Barridos: {len(barridos)} · frecuencias en línea base: "
              f"{len(base)} · dispositivos: {len(dispositivos)}", ""]
    lineas += [f"{e['freq_mhz']:>9.2f} MHz  mediana "
               f"{e['pico_mediano_db']:>5.1f} dB  x{e['mediciones']:<3} "
               f"horas {','.join(e['horas_activas'][:6])}  {e['servicio']}"
               for e in principales]
    lineas += ["", "ANOMALÍAS (último barrido vs línea base):"]
    lineas += [f"  ! {a}" for a in anomalias] or \
        ["  sin anomalías: el entorno está como siempre"]
    lineas += ["", f"Gemelo guardado: {destino}"]
    return caja("GEMELO DIGITAL DEL ENTORNO RF", lineas)


def resumen_capa_live3d(banda, puntos):
    """Resumen registrable de una capa (barrido) del live 3D."""
    if not puntos:
        return None
    pico_freq, pico_db = max(puntos, key=lambda x: x[1])
    return {"fecha_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "banda": banda, "pico_freq_mhz": round(pico_freq / 1e6, 4),
            "pico_db": round(pico_db, 2),
            "media_db": round(sum(db for _, db in puntos) / len(puntos), 2),
            "puntos": len(puntos)}


def registrar_capa_live3d(cfg, banda, puntos):
    """Añade la capa a capturas/live3d-registro.csv (registro continuo)."""
    resumen = resumen_capa_live3d(banda, puntos)
    if resumen is None:
        return None
    import csv as _csv
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    destino = os.path.join(cfg["carpeta_capturas"], "live3d-registro.csv")
    nuevo = not os.path.exists(destino)
    with open(destino, "a", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=list(resumen))
        if nuevo:
            w.writeheader()
        w.writerow(resumen)
    # Registro por señal recibida: cada pico sobre el ruido, una fila.
    dbs = sorted(db for _, db in puntos)
    umbral = dbs[len(dbs) // 2] + 10
    senales = []
    for i, (freq, db) in enumerate(puntos):
        if db < umbral:
            continue
        if i and puntos[i - 1][1] > db:
            continue
        if i + 1 < len(puntos) and puntos[i + 1][1] > db:
            continue
        senales.append({"fecha_hora": resumen["fecha_hora"],
                        "banda": banda,
                        "freq_mhz": round(freq / 1e6, 4),
                        "potencia_db": round(db, 2),
                        "servicio": servicio_rf(freq / 1e6)})
    if senales:
        ruta_senales = os.path.join(cfg["carpeta_capturas"],
                                    "senales-registro.csv")
        nuevo_s = not os.path.exists(ruta_senales)
        with open(ruta_senales, "a", newline="", encoding="utf-8") as f:
            w = _csv.DictWriter(f, fieldnames=list(senales[0]))
            if nuevo_s:
                w.writeheader()
            w.writerows(senales)
    return destino


def geometria_live3d(alto, ancho, n_capas):
    """Capas/altura que caben sin recortar el terreno en terminales bajas."""
    capas = max(1, min(n_capas, 16, max(4, alto - 18)))
    altura_max = 10 if alto >= 32 else 6
    base_y = max(8, alto - 9)
    cols = max(20, ancho - 8 - 2 * (capas - 1))
    return {"capas": capas, "altura_max": altura_max,
            "base_y": base_y, "cols": cols}


def dashboard_live_3d(cfg):
    """Apartado live 3D continuo: terreno espectral isométrico en vivo.

    Ejes: frecuencia (X), tiempo (profundidad), potencia (altura).
    Integra frecuencias del entorno, dispositivos y anomalías del gemelo.
    Teclas: b banda · q salir.
    """
    import curses
    import threading
    if not shutil.which("rtl_power"):
        return "rtl_power no está instalado (opción instalar)"
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado
    estado = {"banda": "433", "filas": [], "error": "", "seguir": True,
              "generacion": 0, "capas_registradas": 0}

    def barrer():
        while estado["seguir"]:
            banda = estado["banda"]
            generacion = estado["generacion"]
            lo, hi, _ = BANDAS_SDR[banda]
            destino = "/tmp/panel-live3d.csv"
            cmd = ["rtl_power", "-f",
                   f"{lo/1e6:.0f}M:{hi/1e6:.0f}M:50k", "-g", "40",
                   "-i", "1", "-1", destino]
            if cfg.get("ppm") is not None:
                cmd[1:1] = ["-p", str(cfg["ppm"])]
            codigo, out = correr(cmd, timeout=60)
            if codigo != 0 or not os.path.exists(destino):
                estado["error"] = out.splitlines()[-1] if out else "rtl_power falló"
                time.sleep(2)
                continue
            # Barrido de la banda anterior (o tras salir con q): se descarta,
            # no se pinta ni se registra como si fuera de la banda nueva.
            if not estado["seguir"] or generacion != estado["generacion"]:
                continue
            puntos = leer_rtl_power(destino)
            if puntos:
                estado["filas"] = (estado["filas"] + [puntos])[-16:]
                estado["error"] = ""
                if registrar_capa_live3d(cfg, banda, puntos):
                    estado["capas_registradas"] += 1

    def principal(win):
        curses.curs_set(0)
        win.timeout(250)
        threading.Thread(target=barrer, daemon=True).start()
        bandas = list(BANDAS_SDR)
        pie = {"cuando": 0.0, "frecuencias": [], "dispositivos": {}}
        while True:
            tecla = win.getch()
            if tecla in (ord("q"), ord("Q")):
                estado["seguir"] = False
                estado["generacion"] += 1
                return 0
            if tecla in (ord("b"), ord("B")):
                i = bandas.index(estado["banda"])
                estado["banda"] = bandas[(i + 1) % len(bandas)]
                estado["generacion"] += 1
                estado["filas"] = []
            alto, ancho = win.getmaxyx()
            win.erase()
            lo, hi, titulo = BANDAS_SDR[estado["banda"]]
            try:
                win.addstr(0, 1, f"LIVE 3D CONTINUO · {titulo} "
                                 f"({lo/1e6:.0f}-{hi/1e6:.0f} MHz) · "
                                 "X frecuencia · profundidad tiempo · "
                                 "altura potencia · b banda · q salir",
                           curses.A_BOLD)
                if estado["error"]:
                    win.addstr(2, 1, f"[!] {estado['error']}"[:ancho - 2])
                filas = estado["filas"]
                if filas:
                    geo = geometria_live3d(alto, ancho, len(filas))
                    filas = filas[-geo["capas"]:]
                    todos = [db for fila in filas for _, db in fila]
                    piso, techo = min(todos), max(todos)
                    cols = geo["cols"]
                    base_y = geo["base_y"]
                    for prof, fila in enumerate(filas):
                        dbs = [db for _, db in fila]
                        grupo = max(1, len(dbs) // cols)
                        barras = [max(dbs[i:i + grupo])
                                  for i in range(0, len(dbs), grupo)][:cols]
                        despl_x = prof * 2
                        despl_y = -prof
                        for x, db in enumerate(barras):
                            altura = int(max(0.0, (db - piso)
                                             / max(1, techo - piso))
                                         * geo["altura_max"])
                            for nivel in range(altura + 1):
                                yy = base_y + despl_y - nivel
                                xx = 2 + despl_x + x
                                if 2 <= yy < alto - 8 and xx < ancho - 1:
                                    simbolo = "#" if nivel == altura else "|"
                                    win.addch(yy, xx, simbolo)
                    pico = max((p for fila in filas for p in fila),
                               key=lambda p: p[1])
                    # Identificadores: picos de la última capa etiquetados
                    ultima = sorted(filas[-1], key=lambda p: -p[1])[:4]
                    ids = " · ".join(
                        f"[{p[0]/1e6:.2f}MHz {servicio_rf(p[0]/1e6)} "
                        f"{p[1]:.0f}dB]" for p in ultima)
                    win.addstr(base_y + 2, 1,
                               f"Pico {pico[1]:.1f} dB en "
                               f"{pico[0]/1e6:.2f} MHz "
                               f"({servicio_rf(pico[0]/1e6)}) · "
                               f"{len(filas)} capas de tiempo"[:ancho - 2])
                    win.addstr(base_y + 3, 1,
                               f"IDs en vivo: {ids}"[:ancho - 2])
                # El pie lee CSV: refrescar cada 5 s, no en cada frame.
                if time.time() - pie["cuando"] >= 5:
                    pie["cuando"] = time.time()
                    pie["frecuencias"] = frecuencias_entorno(cfg, limite=3)
                    pie["dispositivos"] = leer_dispositivos_rtl(cfg)
                frecuencias = pie["frecuencias"]
                dispositivos = pie["dispositivos"]
                y = alto - 6
                win.addstr(y, 1, "Entorno registrado:", curses.A_BOLD)
                for i, e in enumerate(frecuencias):
                    win.addstr(y + 1 + i, 1,
                               f"  {e['freq_mhz']:>9.2f} MHz "
                               f"{e['pico_db']:>6.1f} dB  {e['servicio']}"
                               [:ancho - 2])
                win.addstr(y + 4, 1,
                           f"  dispositivos RTL: {len(dispositivos)} · "
                           "gemelo: menú 42 · mapa: menú 41"[:ancho - 2])
                ids_disp = " · ".join(
                    f"{d['modelo']}#{d['id']}"
                    for d in list(dispositivos.values())[:4])
                if ids_disp:
                    win.addstr(y + 5, 1,
                               f"  IDs registrados: {ids_disp}"[:ancho - 2])
            except curses.error:
                pass
            win.refresh()

    return curses.wrapper(principal)


def _crear_servidor_web_3d(cfg, puerto=8770):
    """Crea (sin servir todavía) el localhost del visual 3D.

    http://127.0.0.1:8770/ — terreno 3D (canvas) desde
    capturas/live3d-registro.csv + frecuencias + dispositivos,
    refresco cada 2 s.
    """
    import csv as _csv
    import json as _json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    def datos():
        capas = []
        ruta = os.path.join(cfg["carpeta_capturas"], "live3d-registro.csv")
        if os.path.exists(ruta):
            try:
                with open(ruta, newline="", encoding="utf-8") as f:
                    capas = list(_csv.DictReader(f))[-120:]
            except OSError:
                capas = []
        # Correlación: frecuencias que aparecen juntas en los mismos
        # barridos del registro (co-ocurrencia / barridos compartidos).
        correlaciones = []
        por_barrido = {}
        for fila in _filas_registro(cfg):
            try:
                freq = round(float(fila.get("pico_freq_mhz")
                                   or fila["freq_mhz"]), 2)
            except (KeyError, TypeError, ValueError):
                continue
            por_barrido.setdefault(fila.get("sweep_id", "?"),
                                   set()).add(freq)
        conteo, juntos = {}, {}
        for freqs in por_barrido.values():
            for f in freqs:
                conteo[f] = conteo.get(f, 0) + 1
            ordenadas = sorted(freqs)
            for i, a in enumerate(ordenadas):
                for b in ordenadas[i + 1:]:
                    juntos[(a, b)] = juntos.get((a, b), 0) + 1
        for (a, b), n in juntos.items():
            if n >= 2:
                correlaciones.append({
                    "a": a, "b": b,
                    "fuerza": round(n / max(conteo[a], conteo[b]), 2),
                    "juntos": n})
        correlaciones.sort(key=lambda c: -c["fuerza"])
        aviones = []
        import glob as _glob
        for ruta_json in _rutas_aircraft(cfg):
            try:
                with open(ruta_json, encoding="utf-8") as f:
                    aviones = _json.load(f).get("aircraft", [])
                if aviones:
                    break
            except (OSError, ValueError):
                continue
        senales = []
        ruta_s = os.path.join(cfg["carpeta_capturas"],
                              "senales-registro.csv")
        if os.path.exists(ruta_s):
            try:
                with open(ruta_s, newline="", encoding="utf-8") as f:
                    senales = list(_csv.DictReader(f))[-100:]
            except OSError:
                senales = []
        return {
            "senales": senales,
            "aviones": aviones,
            "capas": capas,
            "frecuencias": frecuencias_entorno(cfg, limite=20),
            "dispositivos": list(leer_dispositivos_rtl(cfg).values()),
            "correlaciones": correlaciones[:40],
        }

    pagina = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>PANEL PC RF · Live 3D registro continuo</title><style>
*{box-sizing:border-box}body{background:#05080d;color:#d7e3f4;
font-family:ui-monospace,Menlo,Consolas,monospace;margin:0;padding:14px}
header{display:flex;justify-content:space-between;border:1px solid #1d2b3a;
padding:8px 12px;background:#081019}
header b{color:#ffb454;letter-spacing:2px}.rx{color:#39e6c3}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:10px 0}
.kpi{border:1px solid #1d2b3a;background:#081019;padding:10px}
.kpi .n{font-size:34px;color:#ffb454}.kpi .e{color:#7f96ad;font-size:11px;
letter-spacing:1px}
.rejilla{display:grid;grid-template-columns:2fr 1fr;gap:10px}
.panel{border:1px solid #1d2b3a;background:#081019;padding:10px;margin-bottom:10px}
.panel h2{color:#ffb454;font-size:12px;letter-spacing:2px;margin:0 0 8px}
canvas{width:100%;background:linear-gradient(#0a1626,#05080d)}
table{border-collapse:collapse;width:100%;font-size:12px}
td,th{padding:3px 8px;border-bottom:1px solid #14202e;text-align:left}
th{color:#7f96ad}.id{color:#39e6c3}ul{margin:0;padding-left:16px;font-size:12px}
footer{color:#7f96ad;font-size:11px;border-top:1px solid #1d2b3a;padding-top:8px}
</style></head><body>
<header><div><b>PANEL PC RF</b> · LIVE 3D · REGISTRO CONTINUO</div>
<div><span class="rx">● RX</span> <span id="reloj"></span></div></header>
<div class="kpis">
<div class="kpi"><div class="n" id="k-capas">0</div><div class="e">CAPAS REGISTRADAS</div></div>
<div class="kpi"><div class="n" id="k-freq">0</div><div class="e">FRECUENCIAS ENTORNO</div></div>
<div class="kpi"><div class="n" id="k-disp">0</div><div class="e">DISPOSITIVOS RTL</div></div>
<div class="kpi"><div class="n" id="k-pico">—</div><div class="e">PICO ACTUAL MHz</div></div>
</div>
<div class="rejilla"><div>
<div class="panel"><h2>1 · CONSTELACIÓN 3D DEL REGISTRO · arrastrar para rotar</h2>
<canvas id="c" width="1100" height="400"></canvas></div>
<div class="panel"><h2>2 · LISTADO LIVE · REGISTRO CONTINUO</h2>
<table id="capas"><tr><th>hora</th><th>banda</th><th>pico MHz</th><th>dB</th><th>media</th></tr></table></div>
</div><div>
<div class="panel"><h2>3 · RADAR DE FRECUENCIAS</h2>
<canvas id="radar" width="420" height="300"></canvas></div>
<div class="panel"><h2>4 · FRECUENCIAS DEL ENTORNO</h2>
<table id="freq"><tr><th>MHz</th><th>dB</th><th>servicio</th></tr></table></div>
<div class="panel"><h2>5 · DISPOSITIVOS RTL · IDENTIFICADORES</h2><ul id="disp"></ul></div>
<div class="panel"><h2>6 · CORRELACIONES DEL REGISTRO</h2>
<table id="corr"><tr><th>frecuencia A</th><th>frecuencia B</th><th>fuerza</th><th>juntos</th></tr></table></div>
</div></div>
<div class="rejilla"><div class="panel"><h2>7 · ESPECTRO + CASCADA</h2>
<canvas id="espectro" width="1100" height="300"></canvas></div>
<div class="panel"><h2>8 · MAPA ADS-B · AVIONES</h2>
<canvas id="adsb" width="640" height="300"></canvas>
<ul id="aviones"></ul></div></div>
<div class="panel"><h2>9 · REGISTRO POR SEÑAL RECIBIDA</h2>
<table id="senales"><tr><th>hora</th><th>banda</th><th>MHz</th><th>dB</th><th>servicio</th></tr></table></div>
<div class="panel"><h2>10 · ACCIONES Y ANÁLISIS DEL MODELO 3D</h2>
<div id="acciones"></div><p id="analisis">Pulsa una acción: se ejecuta en la terminal del panel. El análisis resume la constelación actual.</p></div>
<footer>127.0.0.1 · refresco 2 s · alimenta el registro con el live 3D (menú 43 / tecla g)</footer>
<script>
const COLORES_SERVICIO={'FM comercial':'#ffb454','Aviación VHF':'#39e6c3',
'70 cm / ISM 433':'#ff6b9d','ISM 915 (ELRS/Crossfire MX)':'#7CFC98',
'ADS-B 1090':'#6bb8ff','LTE 700':'#c792ff','GSM850 bajada':'#ffd166',
'GSM900 bajada':'#ffd166','2 m radioaficionado':'#4dd0e1'};
function colorServicio(s){return COLORES_SERVICIO[s]||'#9fb4ff';}
// Constelación 3D del registro: arrastrar rotar · rueda zoom
let rotX=-0.4,rotY=0.6,zoom=1,arrastrando=false,px=0,py=0,puntos3d=[],proj3d=[],velY=0.004,ultimoToque=0,downX=0,downY=0;
const lienzo=document.getElementById('c');
lienzo.addEventListener('pointerdown',e=>{arrastrando=true;px=e.clientX;py=e.clientY;downX=e.clientX;downY=e.clientY;});
window.addEventListener('pointerup',()=>arrastrando=false);
window.addEventListener('pointermove',e=>{if(!arrastrando)return;
  velY=(e.clientX-px)*0.01;rotY+=velY;rotX+=(e.clientY-py)*0.01;
  px=e.clientX;py=e.clientY;ultimoToque=Date.now();});
lienzo.addEventListener('wheel',e=>{e.preventDefault();
  zoom=Math.max(0.4,Math.min(2.5,zoom*(e.deltaY<0?1.1:0.9)));},{passive:false});
function proyectar(p,W,H){
  const cy=Math.cos(rotY),sy=Math.sin(rotY),cx=Math.cos(rotX),sx=Math.sin(rotX);
  let x=p.x*cy-p.z*sy,z=p.x*sy+p.z*cy,y=p.y*cx-z*sx;z=p.y*sx+z*cx;
  const esc=340/(340+z)*zoom;return[W/2+x*esc,H/2+y*esc,esc];}
function dibujarConstelacion(d){
  // Inercia al soltar + rotación suave en reposo, como el modelo 3D
  if(!arrastrando){rotY+=velY;velY*=0.95;
    if(Date.now()-ultimoToque>4000&&Math.abs(velY)<0.004)velY=0.004;}
  const ctx=lienzo.getContext('2d'),W=1100,H=400;ctx.clearRect(0,0,W,H);
  puntos3d=[];
  const ordenadas=[...d.frecuencias].sort((a,b)=>b.pico_db-a.pico_db);
  ordenadas.forEach((f,i)=>{
    const a=(Math.log10(Math.max(24,f.freq_mhz))-Math.log10(24))/
      (Math.log10(1766)-Math.log10(24))*Math.PI*2;
    const rad=70+Math.min(1,f.pico_db/70)*300;
    const aa=a+i*2.39996*0.35;puntos3d.push({x:Math.cos(aa)*rad,y:110-i*11,z:Math.sin(aa)*rad,
      etiqueta:i<10?f.freq_mhz.toFixed(1):'',servicio:f.servicio,freq:f.freq_mhz,
      color:colorServicio(f.servicio),db:f.pico_db,veces:f.veces||1,r:2.5+Math.min(6,(f.veces||1))});});
  // Repulsión: separar puntos pegados
  for(let paso=0;paso<24;paso++)for(let i=0;i<puntos3d.length;i++)
    for(let j=i+1;j<puntos3d.length;j++){
      const a=puntos3d[i],b=puntos3d[j];
      let dx=b.x-a.x,dy=b.y-a.y,dz=b.z-a.z;
      const dist=Math.sqrt(dx*dx+dy*dy+dz*dz)||1;
      if(dist<70){const empuje=(70-dist)/dist*0.5;
        a.x-=dx*empuje;a.y-=dy*empuje;a.z-=dz*empuje;
        b.x+=dx*empuje;b.y+=dy*empuje;b.z+=dz*empuje;}}
  const proj=puntos3d.map(p=>proyectar(p,W,H));proj3d=proj;
  // Conexiones solo dentro del mismo servicio
  ctx.strokeStyle='rgba(255,180,84,0.28)';
  for(let i=0;i<puntos3d.length;i++)for(let j=i+1;j<puntos3d.length;j++){
    if(puntos3d[i].servicio!==puntos3d[j].servicio)continue;
    ctx.beginPath();ctx.moveTo(proj[i][0],proj[i][1]);
    ctx.lineTo(proj[j][0],proj[j][1]);ctx.stroke();}
  // Correlación: líneas entre frecuencias que aparecen juntas
  const porFreq={};puntos3d.forEach((p,i)=>porFreq[p.freq]=i);
  (d.correlaciones||[]).forEach(c=>{
    const i=porFreq[c.a],j=porFreq[c.b];
    if(i===undefined||j===undefined)return;
    ctx.strokeStyle=`rgba(255,255,255,${0.15+c.fuerza*0.6})`;
    ctx.lineWidth=0.5+c.fuerza*2.5;ctx.beginPath();
    ctx.moveTo(proj[i][0],proj[i][1]);ctx.lineTo(proj[j][0],proj[j][1]);
    ctx.stroke();ctx.lineWidth=1;});
  // Leyenda de colores por registro/servicio
  let ly=44;ctx.font='10px monospace';
  Object.entries(COLORES_SERVICIO).forEach(([nombre,color])=>{
    if(!d.frecuencias.some(f=>f.servicio===nombre))return;
    ctx.fillStyle=color;ctx.beginPath();ctx.arc(46,ly-3,4,0,7);ctx.fill();
    ctx.fillStyle='#d7e3f4';ctx.fillText(nombre,56,ly);ly+=15;});
  ctx.fillStyle='#9fb4ff';ctx.beginPath();ctx.arc(46,ly-3,4,0,7);ctx.fill();
  ctx.fillStyle='#d7e3f4';ctx.fillText('otros / sin atribuir',56,ly);
  // Estela de capas live en profundidad
  const capas=d.capas.slice(-40).map((c,i)=>proyectar(
    {x:-300+i*15,y:170-(parseFloat(c.pico_db)||0)*2.0,z:-120+i*6},W,H));
  ctx.strokeStyle='rgba(57,230,195,0.7)';ctx.beginPath();
  capas.forEach((p,i)=>i?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]));
  ctx.stroke();
  capas.forEach(p=>{ctx.fillStyle='#39e6c3';ctx.beginPath();
    ctx.arc(p[0],p[1],2.5*p[2],0,7);ctx.fill();});
  // Dispositivos en anillo inferior propio
  d.dispositivos.forEach((x,i)=>{
    const a=i/Math.max(1,d.dispositivos.length)*Math.PI*2;
    const p=proyectar({x:Math.cos(a)*300,y:190,z:Math.sin(a)*300},W,H);
    ctx.fillStyle='#c792ff';ctx.shadowColor='#c792ff';ctx.shadowBlur=12;
    ctx.beginPath();ctx.arc(p[0],p[1],5*p[2],0,7);ctx.fill();ctx.shadowBlur=0;
    ctx.fillStyle='#d7e3f4';ctx.font='10px monospace';
    ctx.fillText(x.modelo,p[0]+7,p[1]-5);});
  puntos3d.forEach((p,i)=>{const[x,y,esc]=proj[i];
    ctx.fillStyle=p.color;ctx.shadowColor=p.color;ctx.shadowBlur=12;
    ctx.beginPath();ctx.arc(x,y,p.r*esc,0,7);ctx.fill();ctx.shadowBlur=0;
    if(p.etiqueta){ctx.fillStyle='#d7e3f4';ctx.font='10px monospace';
      ctx.fillText(p.etiqueta,x+7,y-5);}});
  ctx.fillStyle='#7f96ad';ctx.font='11px monospace';
  ctx.fillText('constelación · ángulo frecuencia · radio potencia · altura recencia · arrastrar rotar · rueda zoom',40,24);
}
let ultimosDatos={frecuencias:[],capas:[],senales:[],aviones:[],dispositivos:[],correlaciones:[]};
async function refrescar(){
  const d=await(await fetch('/api/datos')).json();ultimosDatos=d;
  document.getElementById('reloj').textContent=new Date().toLocaleTimeString();
  document.getElementById('k-capas').textContent=d.capas.length;
  document.getElementById('k-freq').textContent=d.frecuencias.length;
  document.getElementById('k-disp').textContent=d.dispositivos.length;
  const ult=d.capas[d.capas.length-1];
  document.getElementById('k-pico').textContent=ult?ult.pico_freq_mhz:'—';
  dibujarConstelacion(d);
  const r=document.getElementById('radar').getContext('2d');
  r.clearRect(0,0,420,300);r.strokeStyle='#1d2b3a';
  [40,80,120].forEach(rad=>{r.beginPath();r.arc(210,150,rad,0,7);r.stroke();});
  d.frecuencias.forEach(f=>{
    const a=(Math.log10(Math.max(24,f.freq_mhz))-Math.log10(24))/
      (Math.log10(1766)-Math.log10(24))*Math.PI*2-Math.PI/2;
    const rad=30+Math.min(1,f.pico_db/70)*105;
    r.fillStyle='#ffb454';r.beginPath();
    r.arc(210+Math.cos(a)*rad,150+Math.sin(a)*rad,4,0,7);r.fill();});
  r.fillStyle='#39e6c3';r.font='12px monospace';
  r.fillText(new Date().toLocaleTimeString().slice(0,5),192,154);
  document.getElementById('capas').innerHTML=
   '<tr><th>hora</th><th>banda</th><th>pico MHz</th><th>dB</th><th>media</th></tr>'+
   d.capas.slice(-15).reverse().map(c=>`<tr><td>${(c.fecha_hora||'').slice(11,19)}</td><td>${c.banda}</td><td class="id">${c.pico_freq_mhz}</td><td>${c.pico_db}</td><td>${c.media_db||''}</td></tr>`).join('');
  document.getElementById('freq').innerHTML=
   '<tr><th>MHz</th><th>dB</th><th>servicio</th></tr>'+
   d.frecuencias.map(f=>`<tr><td class="id">${f.freq_mhz.toFixed(2)}</td><td>${f.pico_db.toFixed(1)}</td><td>${f.servicio}</td></tr>`).join('');
  // 7 espectro + cascada desde frecuencias y capas
  const e=document.getElementById('espectro').getContext('2d');
  e.clearRect(0,0,1100,300);e.strokeStyle='#14202e';
  for(let i=0;i<5;i++){e.beginPath();e.moveTo(40,20+i*28);
    e.lineTo(1080,20+i*28);e.stroke();}
  const fs=[...d.frecuencias].sort((a,b)=>a.freq_mhz-b.freq_mhz);
  if(fs.length){const lo=Math.log10(24),hi=Math.log10(1766);
    e.strokeStyle='#ffb454';e.lineWidth=2;e.beginPath();
    fs.forEach((f,i)=>{const x=40+(Math.log10(Math.max(24,f.freq_mhz))-lo)/(hi-lo)*1020;
      const y=140-Math.min(120,f.pico_db*1.6);
      i?e.lineTo(x,y):e.moveTo(x,y);
      e.fillStyle=colorServicio(f.servicio);e.fillRect(x-2,y,4,140-y);});
    e.stroke();e.lineWidth=1;}
  d.capas.slice(-24).forEach((c,i)=>{
    const x=40+((Math.log10(Math.max(24,parseFloat(c.pico_freq_mhz)||24))-Math.log10(24))/(Math.log10(1766)-Math.log10(24)))*1020;
    const fuerza=Math.min(1,(parseFloat(c.pico_db)||0)/70);
    e.fillStyle=`hsl(${240-fuerza*240},95%,${25+fuerza*35}%)`;
    e.fillRect(x-14,150+i*6,28,5);});
  e.fillStyle='#7f96ad';e.font='10px monospace';
  e.fillText('espectro por frecuencia (arriba) · cascada de capas live (abajo)',40,296);
  // 8 mapa ADS-B
  const m=document.getElementById('adsb').getContext('2d');
  m.clearRect(0,0,640,300);m.strokeStyle='#14202e';
  for(let i=0;i<6;i++){m.beginPath();m.moveTo(i*128,0);m.lineTo(i*128,300);m.stroke();
    m.beginPath();m.moveTo(0,i*60);m.lineTo(640,i*60);m.stroke();}
  const conPos=(d.aviones||[]).filter(a=>a.lat&&a.lon);
  if(conPos.length){const lat0=conPos.reduce((s,a)=>s+a.lat,0)/conPos.length;
    const lon0=conPos.reduce((s,a)=>s+a.lon,0)/conPos.length;
    conPos.forEach(a=>{const x=320+(a.lon-lon0)*900,y=150-(a.lat-lat0)*900;
      m.fillStyle='#6bb8ff';m.font='16px monospace';m.fillText('✈',x-8,y+5);
      m.fillStyle='#d7e3f4';m.font='10px monospace';
      m.fillText(`ICAO:${a.hex||'?'} ${a.alt_baro||'?'}ft`,x+10,y);});}
  else{m.fillStyle='#7f96ad';m.font='12px monospace';
    m.fillText('sin aviones: arranca dump1090 (menú 19)',150,150);}
  document.getElementById('aviones').innerHTML=
   conPos.slice(0,8).map(a=>`<li>✈ <span class="id">${a.hex||'?'}</span> ${(a.flight||'').trim()} · ${a.alt_baro||'?'} ft · ${a.gs||'?'} kt</li>`).join('');
  const top=[...d.frecuencias].sort((a,b)=>b.pico_db-a.pico_db)[0];
  const corrTop=(d.correlaciones||[])[0];
  if(Date.now()<analisisFijadoHasta){/* selección del usuario: no pisar */}
  else document.getElementById('analisis').textContent=
   `Análisis: ${d.frecuencias.length} frecuencias · ${d.capas.length} capas · `+
   `${(d.senales||[]).length} señales · dominante ${top?top.freq_mhz.toFixed(2)+' MHz '+top.servicio:'—'} · `+
   `correlación mayor ${corrTop?corrTop.a.toFixed(2)+'↔'+corrTop.b.toFixed(2)+' ('+corrTop.fuerza.toFixed(2)+')':'—'}`;
  document.getElementById('senales').innerHTML=
   '<tr><th>hora</th><th>banda</th><th>MHz</th><th>dB</th><th>servicio</th></tr>'+
   (d.senales||[]).slice(-20).reverse().map(s=>`<tr><td>${(s.fecha_hora||'').slice(11,19)}</td><td>${s.banda}</td><td class="id">${s.freq_mhz}</td><td>${s.potencia_db}</td><td>${s.servicio}</td></tr>`).join('');
  document.getElementById('corr').innerHTML=
   '<tr><th>frecuencia A</th><th>frecuencia B</th><th>fuerza</th><th>juntos</th></tr>'+
   (d.correlaciones||[]).slice(0,12).map(c=>`<tr><td class="id">${c.a.toFixed(2)}</td><td class="id">${c.b.toFixed(2)}</td><td>${c.fuerza.toFixed(2)}</td><td>${c.juntos}</td></tr>`).join('');
  document.getElementById('disp').innerHTML=
   d.dispositivos.map(x=>`<li>${x.modelo} <span class="id">#${x.id}</span> x${x.veces} · ${x.ultimo_dato||''}</li>`).join('')||'<li>sin dispositivos</li>';
}

// Cada modelo usable: clic selecciona y analiza
let analisisFijadoHasta=0;
function seleccionar(texto){analisisFijadoHasta=Date.now()+15000;
  document.getElementById('analisis').textContent=texto;}
document.getElementById('radar').addEventListener('click',e=>{
  const r=e.target.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width*420,y=(e.clientY-r.top)/r.height*300;
  let mejor=null,dist=1e9;
  ultimosDatos.frecuencias.forEach(f=>{
    const a=(Math.log10(Math.max(24,f.freq_mhz))-Math.log10(24))/
      (Math.log10(1766)-Math.log10(24))*Math.PI*2-Math.PI/2;
    const rad=30+Math.min(1,f.pico_db/70)*105;
    const dx=210+Math.cos(a)*rad-x,dy=150+Math.sin(a)*rad-y;
    const dd=dx*dx+dy*dy;if(dd<dist){dist=dd;mejor=f;}});
  if(mejor)seleccionar(`Radar → ${mejor.freq_mhz.toFixed(2)} MHz · ${mejor.pico_db.toFixed(1)} dB · ${mejor.servicio} · vista x${mejor.veces}`);});
document.getElementById('espectro').addEventListener('click',e=>{
  const r=e.target.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width*1100;
  const lo=Math.log10(24),hi=Math.log10(1766);
  const freq=10**(lo+(x-40)/1020*(hi-lo));
  let mejor=null,dist=1e9;
  ultimosDatos.frecuencias.forEach(f=>{
    const dd=Math.abs(Math.log10(f.freq_mhz)-Math.log10(freq));
    if(dd<dist){dist=dd;mejor=f;}});
  if(mejor)seleccionar(`Espectro → ${mejor.freq_mhz.toFixed(2)} MHz · ${mejor.pico_db.toFixed(1)} dB · ${mejor.servicio}`);});
document.getElementById('adsb').addEventListener('click',e=>{
  const conPos=(ultimosDatos.aviones||[]).filter(a=>a.lat&&a.lon);
  if(!conPos.length){seleccionar('ADS-B → sin aviones: arranca dump1090 (menú 19)');return;}
  const r=e.target.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width*640,y=(e.clientY-r.top)/r.height*300;
  const lat0=conPos.reduce((s,a)=>s+a.lat,0)/conPos.length;
  const lon0=conPos.reduce((s,a)=>s+a.lon,0)/conPos.length;
  let a=conPos[0],dist=1e9;
  conPos.forEach(av=>{const dx=320+(av.lon-lon0)*900-x,dy=150-(av.lat-lat0)*900-y;
    const dd=dx*dx+dy*dy;if(dd<dist){dist=dd;a=av;}});
  seleccionar(`ADS-B → ICAO ${a.hex||'?'} ${(a.flight||'').trim()} · ${a.alt_baro||'?'} ft · ${a.gs||'?'} kt`);});
lienzo.addEventListener('pointerup',e=>{
  if(Math.hypot(e.clientX-downX,e.clientY-downY)>6)return; // fue arrastre
  const r=lienzo.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width*1100,y=(e.clientY-r.top)/r.height*400;
  let mejor=null,dist=1e9;
  puntos3d.forEach((p,i)=>{const dx=proj3d[i][0]-x,dy=proj3d[i][1]-y;
    const dd=dx*dx+dy*dy;if(dd<dist){dist=dd;mejor=p;}});
  if(mejor&&dist<3600)seleccionar(`Constelación → ${mejor.freq.toFixed(2)} MHz · ${mejor.db.toFixed(1)} dB · ${mejor.servicio} · vista x${mejor.veces}`);});
lienzo.addEventListener('dblclick',()=>{rotX=-0.4;rotY=0.6;zoom=1;
  seleccionar('Constelación → vista reiniciada');});
const ACCIONES=['frecuencias','gemelo','mapa','dispositivos','nfc','ocupacion','radar','calor'];
document.getElementById('acciones').innerHTML=ACCIONES.map(a=>
 `<button onclick="accion('${a}')" style="background:#14202e;color:#ffb454;border:1px solid #334;padding:6px 12px;margin:3px;cursor:pointer;font-family:monospace">${a}</button>`).join('');
async function accion(nombre){
  const r=await(await fetch('/api/accion',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({accion:nombre})})).json();
  seleccionar(r.ok?`Acción ${nombre} enviada: ejecutando en terminal…`:`Error: ${r.error}`);
  setTimeout(refrescar,3000);}
refrescar();setInterval(refrescar,2000);
</script></body></html>"""

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/datos":
                cuerpo = _json.dumps(datos()).encode()
                tipo = "application/json"
            elif self.path in ("/", "/index.html"):
                cuerpo = pagina.encode()
                tipo = "text/html; charset=utf-8"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def do_POST(self):
            import threading as _th
            if self.path != "/api/accion":
                self.send_response(404); self.end_headers(); return
            try:
                largo = int(self.headers.get("Content-Length", 0))
                peticion = _json.loads(self.rfile.read(largo) or b"{}")
            except (ValueError, TypeError):
                peticion = {}
            accion = peticion.get("accion", "")
            permitidas = {
                "frecuencias": lambda: mostrar_frecuencias(cfg),
                "gemelo": lambda: gemelo_digital_entorno(cfg),
                "mapa": lambda: mapa_senales_entorno(cfg),
                "dispositivos": lambda: registrar_dispositivos_rtl(cfg, 30),
                "nfc": lambda: mostrar_registro_nfc(cfg),
                "ocupacion": lambda: ocupacion_servicios(cfg),
                "radar": lambda: radar_frecuencias(cfg),
                "calor": lambda: mapa_calor_banda_hora(cfg),
            }
            if accion not in permitidas:
                cuerpo = _json.dumps(
                    {"ok": False, "error": f"acción no permitida: {accion}"}
                ).encode()
                self.send_response(400)
            else:
                print(f"[127] acción recibida: {accion}", flush=True)
                def ejecutar():
                    try:
                        resultado = permitidas[accion]()
                        print(f"[127] {accion} terminado:\n{resultado}",
                              flush=True)
                    except Exception as e:
                        print(f"[127] {accion} falló: {e}", flush=True)
                _th.Thread(target=ejecutar, daemon=True).start()
                cuerpo = _json.dumps(
                    {"ok": True, "accion": accion,
                     "mensaje": "ejecutando; mira la terminal"}).encode()
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)


def servidor_web_3d(cfg, puerto=8770):
    """Sirve solo el localhost 3D (Ctrl+C para detener).

    Para medir y ver a la vez sin dos terminales usa todo_3d()
    (menú 46 / `python3 main.py todo3d`).
    """
    servidor = _crear_servidor_web_3d(cfg, puerto)
    print(f"Visual 3D en http://127.0.0.1:{puerto}/  (Ctrl+C para detener)")
    print("Deja el live 3D (menú 43) corriendo en otra terminal para "
          "alimentar el registro continuo, o usa el menú 46 (todo3d) "
          "para hacerlo todo en una sola terminal.")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()
    return 0


def todo_3d(cfg, puerto=8770, abrir_navegador=True):
    """Live 3D + localhost 3D en UNA sola terminal, en el orden correcto.

    1. Levanta el servidor web en un hilo (127.0.0.1:puerto).
    2. Abre esa dirección en el navegador (si se puede).
    3. Corre el live 3D en esta terminal, que alimenta el registro
       continuo que la página muestra.
    Al salir con q se apaga también el servidor. Si el puerto ya está
    ocupado (web3d ya corriendo en otra terminal), se reutiliza ese
    servidor y solo se corre el live 3D.
    """
    import threading
    import webbrowser
    servidor = None
    try:
        servidor = _crear_servidor_web_3d(cfg, puerto)
    except OSError:
        print(f"El puerto {puerto} ya está en uso: reutilizo el servidor "
              "web3d que ya corre y solo arranco el live 3D.")
    if servidor is not None:
        threading.Thread(target=servidor.serve_forever,
                         daemon=True).start()
    url = f"http://127.0.0.1:{puerto}/"
    print(f"1) Servidor 3D listo en {url}")
    if abrir_navegador:
        print("2) Abriendo el navegador… (si no abre, entra tú a esa "
              "dirección)")
        try:
            webbrowser.open(url)
        except Exception:
            pass
    print("3) Live 3D midiendo en esta terminal: b cambia banda, q sale "
          "y apaga todo.")
    time.sleep(1)
    try:
        return dashboard_live_3d(cfg)
    finally:
        if servidor is not None:
            servidor.shutdown()
            servidor.server_close()


def lanzar_gqrx(cfg, log=print):
    """Lanza GQRX gráfico con el dongle (rtl=0, 2.4 MSps)."""
    ejecutable = shutil.which("gqrx")
    if not ejecutable:
        return ("GQRX no está instalado. En Ubuntu: "
                "sudo apt install gqrx-sdr. Config: device rtl=0, "
                "sample rate 2400000, LNA 30-40 dB, AGC off para medir.")
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado + " Ciérralo y vuelve a lanzar GQRX."
    log(f"$ {ejecutable} &")
    try:
        subprocess.Popen([ejecutable], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        return f"no se pudo lanzar GQRX: {e}"
    return ("GQRX lanzado (rtl=0, 2.4 MSps). El dongle queda ocupado: "
            "ciérralo antes de medir con el panel.")


def lanzar_sdrangel(cfg, log=print):
    """Lanza SDRangel gráfico con el dongle RTL2832.

    Avisa si el dongle está ocupado (rtl_tcp propio/manual) porque
    SDRangel y el panel no pueden abrirlo a la vez.
    """
    ejecutable = shutil.which("sdrangel") or shutil.which("SDRangel")
    if not ejecutable:
        return ("SDRangel no está instalado. En Ubuntu: "
                "sudo apt install sdrangel  (o descarga el AppImage de "
                "github.com/f4exb/sdrangel/releases). Después vuelve a "
                "esta opción.")
    ocupado = liberar_dongle(cfg)
    if ocupado:
        return ocupado + " Ciérralo y vuelve a lanzar SDRangel."
    log(f"$ {ejecutable} &")
    try:
        subprocess.Popen([ejecutable],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError as e:
        return f"no se pudo lanzar SDRangel: {e}"
    return ("SDRangel lanzado. El dongle queda ocupado por SDRangel: "
            "ciérralo antes de medir con el panel (registro, live, 3D).")


def configurar_entorno(cfg, log=print):
    """Configura y verifica el entorno del panel en esta máquina.

    Crea carpetas, deja config con valores por defecto detectados
    (interfaz WiFi real), revisa herramientas y dongle, y devuelve
    checklist con lo que falta y el comando para resolverlo.
    """
    lineas = []
    os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
    lineas.append(f"[OK] capturas: {cfg['carpeta_capturas']}")
    detectar_interfaces_wifi(cfg)
    lineas.append(f"[OK] interfaz WiFi: {cfg.get('interfaz_wifi')} "
                  f"(monitor {cfg.get('interfaz_monitor')})")
    guardar_config(cfg)
    lineas.append(f"[OK] config guardada: {CONFIG_PATH}")
    dongle = detectar_sdr(cfg)
    lineas.append(("[OK] " if dongle.get("ok") else "[!] ")
                  + f"dongle RTL2832: {dongle.get('detalle', dongle)}")
    faltan = [h for h in HERRAMIENTAS if not shutil.which(h)]
    if faltan:
        lineas.append(f"[!] herramientas faltantes: {', '.join(faltan)}")
        lineas.append("    instala con menú 29 o: python3 main.py instalar")
    else:
        lineas.append("[OK] herramientas completas")
    for nombre, ejecutable, paquete in (
            ("GQRX", "gqrx", "gqrx-sdr"), ("SDRangel", "sdrangel", "sdrangel"),
            ("dump1090", "dump1090", "dump1090-mutability"),
            ("rtl_433", "rtl_433", "rtl-433")):
        if shutil.which(ejecutable):
            lineas.append(f"[OK] {nombre} instalado")
        else:
            lineas.append(f"[!] {nombre} no instalado: "
                          f"sudo apt install {paquete}")
    blacklist = "/etc/modprobe.d/blacklist-rtl2832.conf"
    lineas.append(("[OK] blacklist DVB presente" if os.path.exists(blacklist)
                   else "[!] sin blacklist DVB: el instalador (menú 29) "
                        "la escribe; sin ella el dongle puede fallar"))
    lineas.append(f"[OK] PPM: {cfg.get('ppm')} "
                  "(calibra con menú 35 si es None)")
    lineas.append("[OK] localhost 3D: python3 main.py todo3d "
                  "→ http://127.0.0.1:8770/")
    return caja("CONFIGURACIÓN DEL ENTORNO", lineas)


# ---------------------------------------------------------------- menú ASCII

def menu(cfg):
    while True:
        if cfg.get("limpiar_pantalla", True):
            limpiar_pantalla()
        estado(cfg)
        print(caja("PANEL MULTIMODAL — HP 205 + RTL2832", [
            "WIFI (RT3290)",
            "  1. Escáner en vivo        2. Modo monitor ON/OFF",
            "  3. Escáner WPS            4. Captura PMKID",
            "  5. Equipos en mi red      6. Detector de deauth",
            "  7. Handshake dirigido     8. Beacon spam (mdk4)",
            "  9. Probe flood (mdk4)    10. Evil Portal (bettercap)",
            " 11. Karma (bettercap)     12. Mapa de canales",
            " 13. Historial de redes",
            "",
            "SDR (RTL2832)",
            " 14. Espectro ASCII        15. Espectro en vivo (cascada)",
            " 16. Registro del entorno  17. Exposición RF",
            " 18. Vigilancia ELRS 915   19. ADS-B 1090 (aviones)",
            " 20. Escucha FM con audio  21. Decodificador 433",
            " 22. Calibrar PPM          23. Grabación IQ",
            " 34. Frecuencias del entorno (listado RF)",
            " 35. Modo calibración RTL (PPM multi-emisora)",
            " 36. Sintonizador por frecuencia recibida",
            " 37. Visuales RTL (cascada, calor, radar, IQ…)",
            " 38. Dashboard modo live (espectro + cascada en vivo)",
            " 39. Registrar dispositivos RTL (rtl_433)  40. Registro NFC",
            " 41. Mapa de señales del entorno",
            " 42. Gemelo digital RF (línea base + anomalías)",
            " 43. Live 3D continuo (terreno espectral)",
            " 44. Localhost visual 3D + listado live (127.0.0.1:8770)",
            " 45. Lanzar SDRangel (gráfico, usa el dongle)",
            " 46. TODO 3D en una terminal (mide + sirve + abre navegador)",
            " 47. Lanzar GQRX (gráfico, usa el dongle)",
            " 48. Configurar entorno (verificar e inicializar)",
            "",
            "PERFILES AUTOMÁTICOS (parámetros preestablecidos)",
            " 24. reconocimiento        25. auditoria_propia",
            " 26. entorno_rf            27. vigilancia",
            "",
            "SISTEMA",
            " 28. Comprobadores de driver   29. Instalar herramientas",
            " 30. Informe de sesión         31. Programador de perfiles",
            " 32. Sincronizar kit Termux    33. Editar configuración",
            "  0. Salir",
        ]))
        try:
            op = input("Opción: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
        log = lambda m: print("   " + m)  # noqa: E731
        try:
            if op == "0":
                return 0
            elif op == "1":
                print(escaner_vivo(cfg))
            elif op == "2":
                wifi = detectar_wifi(cfg)
                accion = "off" if wifi["monitor"] else "on"
                print(paso_wifi_monitor(cfg, {"accion": accion}, log))
            elif op == "3":
                print(paso_wifi_wps(cfg, {"segundos": 30}, log))
            elif op == "4":
                print(paso_wifi_pmkid(cfg, {"segundos": 60}, log))
            elif op == "5":
                print(paso_wifi_arp(cfg, {}, log))
            elif op == "6":
                print(paso_wifi_detector_deauth(cfg, {"segundos": 120}, log))
            elif op == "7":
                bssid = input("BSSID de tu red: ").strip()
                canal = input("Canal: ").strip()
                print(paso_wifi_handshake(
                    cfg, {"bssid": bssid, "canal": canal, "segundos": 180}, log))
            elif op == "8":
                print(paso_wifi_mdk4(cfg, {"segundos": 30}, log, "b", "beacon spam"))
            elif op == "9":
                print(paso_wifi_mdk4(cfg, {"segundos": 30}, log, "p", "probe flood"))
            elif op == "10":
                print(paso_wifi_bettercap(cfg, {"segundos": 120}, log, "portal"))
            elif op == "11":
                print(paso_wifi_bettercap(cfg, {"segundos": 120}, log, "karma"))
            elif op == "12":
                print("Escaneando 30 s para el mapa...")
                print(escaner_vivo(cfg, segundos=30))
                ruta = _ruta_historial(cfg)
                redes = []
                if os.path.exists(ruta):
                    with open(ruta, encoding="utf-8", errors="ignore") as f:
                        next(f, None)
                        for ln in f:
                            c = ln.strip().split(",")
                            if len(c) >= 6:
                                redes.append({"canal": int(c[3]),
                                              "senal": int(c[4])})
                print(caja("MAPA DE CANALES", mapa_canales(redes)))
            elif op == "13":
                print(caja("HISTORIAL DE REDES", resumen_historial(cfg)))
            elif op == "14":
                banda = input(f"Banda {list(BANDAS_SDR)}: ").strip().lower() or "fm"
                print(espectro_ascii(cfg, banda, log))
            elif op == "15":
                banda = input(f"Banda {list(BANDAS_SDR)}: ").strip().lower() or "fm"
                print(espectro_vivo(cfg, banda))
            elif op == "16":
                print(paso_sdr_registro(cfg, {"perfil": "rapido"}, log))
            elif op == "17":
                print(paso_sdr_exposicion(cfg, {}, log))
            elif op == "18":
                print(paso_sdr_elrs(cfg, {"segundos": 30}, log))
            elif op == "19":
                print(paso_sdr_adsb(cfg, {"segundos": 60}, log))
            elif op == "20":
                freq = input(f"Frecuencia FM MHz [{cfg.get('freq_fm_mhz', 98.5)}]: ").strip()
                print(paso_sdr_fm(cfg, {"freq_mhz": float(freq) if freq else cfg.get("freq_fm_mhz", 98.5),
                                        "segundos": 60}, log))
            elif op == "21":
                print(paso_sdr_433(cfg, {"segundos": 60}, log))
            elif op == "22":
                print(calibrar_ppm(cfg))
            elif op == "23":
                freq = input("Frecuencia MHz [915]: ").strip()
                print(paso_sdr_iq(cfg, {"freq_mhz": float(freq) if freq else 915,
                                        "segundos": 10}, log))
            elif op in ("24", "25", "26", "27"):
                nombre = ["reconocimiento", "auditoria_propia",
                          "entorno_rf", "vigilancia"][int(op) - 24]
                pasos = cfg["perfiles"][nombre].get("pasos", [])
                for i, p in enumerate(pasos, 1):
                    print(f"  {i}. {p.get('tipo')}")
                eleccion = input("¿Todas o solo una? [todas/número] ").strip().lower()
                solo = int(eleccion) if eleccion.isdigit() else None
                t = input(f"Timeout por paso en segundos "
                          f"[{cfg.get('timeout_paso', 300)}, 0=sin límite]: ").strip()
                ejecutar_perfil(cfg, nombre, solo=solo,
                                timeout=int(t) if t.isdigit() else None)
            elif op == "28":
                mostrar_drivers(cfg)
            elif op == "29":
                instalar(cfg)
            elif op == "30":
                print(generar_informe(cfg))
            elif op == "31":
                print(programador(cfg))
            elif op == "32":
                print(sincronizar_kit(cfg))
            elif op == "48":
                print(configurar_entorno(cfg, log))
            elif op == "47":
                print(lanzar_gqrx(cfg, log))
            elif op == "46":
                todo_3d(cfg)
            elif op == "45":
                print(lanzar_sdrangel(cfg, log))
            elif op == "44":
                servidor_web_3d(cfg)
            elif op == "43":
                dashboard_live_3d(cfg)
            elif op == "42":
                print(gemelo_digital_entorno(cfg))
            elif op == "41":
                print(mapa_senales_entorno(cfg))
            elif op == "40":
                print(mostrar_registro_nfc(cfg))
            elif op == "39":
                print(registrar_dispositivos_rtl(cfg, 60, log))
            elif op == "38":
                dashboard_live(cfg)
            elif op == "37":
                print(modo_visuales_rtl(cfg, log))
            elif op == "36":
                print(modo_sintonizador(cfg, log))
            elif op == "35":
                print(modo_calibracion_rtl(cfg, log))
            elif op == "34":
                print(mostrar_frecuencias(cfg, limite=40))
            elif op == "33":
                guardar_config(cfg)
                editor = os.environ.get("EDITOR", "nano")
                subprocess.run([editor, CONFIG_PATH])
                cfg = cargar_config()
            else:
                print("Opción no válida.")
            if op != "33":  # el editor ya ocupó la pantalla
                input("\nEnter para volver al menú...")
        except KeyboardInterrupt:
            print("\nInterrumpido; vuelvo al menú.")


# ---------------------------------------------------------------- autoprueba

def probar():
    fallos = []

    def check(nombre, cond):
        print(f"  {'[OK]' if cond else '[FALLO]'} {nombre}")
        if not cond:
            fallos.append(nombre)

    print("Autoprueba panel-pc v2 (sin hardware):")
    cfg = cargar_config()
    check("config carga con 4 perfiles", len(cfg["perfiles"]) == 4)
    cfg_vieja = dict(cfg, interfaz_wifi="wlan0", interfaz_monitor="wlan0mon")
    detectar_interfaces_wifi(cfg_vieja, texto=(
        "phy#0\n"
        "\tInterface wlp2s0f0mon\n"
        "\t\ttype monitor\n"
        "\tInterface wlp2s0f0\n"
        "\t\ttype managed\n"))
    check("autodetección corrige config vieja wlan0 -> wlp2s0f0",
          cfg_vieja["interfaz_wifi"] == "wlp2s0f0"
          and cfg_vieja["interfaz_monitor"] == "wlp2s0f0mon")
    cfg_sin_iw = dict(cfg, interfaz_wifi="wlp2s0f0")
    detectar_interfaces_wifi(cfg_sin_iw, texto="")
    check("autodetección sin iw deja la config intacta",
          cfg_sin_iw["interfaz_wifi"] == "wlp2s0f0")
    check("todos los pasos de perfiles existen",
          all(p["tipo"] in PASOS
              for perfil in cfg["perfiles"].values()
              for p in perfil["pasos"]))
    check("bandas SDR definidas", set(BANDAS_SDR) == {"fm", "433", "868", "915", "gsm"})
    check("caja ASCII", caja("X", ["hola"]).count("\n") == 4)
    check("barra ASCII", barra(5, 10) == "[###############...............]")
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
        valores = ["-60.0"] * 40
        valores[20] = "-20.0"
        f.write("2026-12-11, 15:00:00, 88000000, 108000000, 500000, 1, "
                + ", ".join(valores) + "\n")
        ruta = f.name
    puntos = leer_rtl_power(ruta)
    os.unlink(ruta)
    check("lectura rtl_power sintética", len(puntos) == 40)
    pico = max(puntos, key=lambda p: p[1])
    check("pico sintético en 98 MHz", abs(pico[0] / 1e6 - 98.0) < 0.1)
    # v2: distro, instalador, comprobadores, métricas, gráfica braille
    distro_id, _ = detectar_distro()
    check("distro detectada", isinstance(distro_id, str) and distro_id)
    _, paquetes = comando_instalacion()
    check("lista de paquetes apt", "rtl-sdr" in paquetes
          and "aircrack-ng" in paquetes)
    check("paquetes kali incluyen kismet", "kismet" in PAQUETES["kali"])
    check("paquetes ubuntu sin kismet", "kismet" not in PAQUETES["ubuntu"])
    for nombre, funcion in COMPROBADORES:
        res = funcion(cfg)
        check(f"comprobador {nombre} degrada sin hardware",
              isinstance(res, list) and len(res) > 0
              and all(est in MARCA for est, _ in res))
    cpu = leer_cpu()
    check("lectura /proc/stat", "cpu" in cpu)
    uso = uso_cpu(cpu, leer_cpu())
    check("cálculo uso CPU", all(0 <= v <= 100 for v in uso.values()))
    mem = leer_memoria()
    check("lectura memoria", mem["total"] > 0)
    check("lectura red", isinstance(leer_red(), dict))
    check("lectura procesos", len(leer_procesos(3)) > 0)
    graf = grafica_braille([0, 25, 50, 75, 100] * 4, ancho=10, alto=3,
                           maximo=100)
    check("gráfica braille dimensiones",
          len(graf) == 3 and all(len(f) == 10 for f in graf))
    check("gráfica braille pinta puntos",
          any(ch != "⠀" for fila in graf for ch in fila))
    check("limpiar_pantalla activo por defecto",
          cfg.get("limpiar_pantalla") is True)
    # propuestas complementarias 1-17
    csv_sintetico = (
        "BSSID, First time seen, Last time seen, channel, Speed, Privacy, "
        "Cipher, Authentication, Power, # beacons, # IV, LAN IP, ID-length, ESSID, Key\n"
        "AA:BB:CC:DD:EE:FF, 2026-12-11 15:00:00, 2026-12-11 15:01:00, 6, 130, "
        "WPA2, CCMP, PSK, -45, 100, 0, 0.0.0.0, 7, MiRed, \n"
        "11:22:33:44:55:66, 2026-12-11 15:00:00, 2026-12-11 15:01:00, 1, 54, "
        "OPN, , , -80, 50, 0, 0.0.0.0, 5, Libre, \n")
    redes = parsear_airodump_csv(csv_sintetico)
    check("1 escáner: parseo airodump", len(redes) == 2
          and redes[0]["ssid"] == "MiRed" and redes[0]["canal"] == 6)
    check("2 handshake: detección texto",
          detectar_handshake_texto("WPA (1 handshake, with PMKID)")
          and not detectar_handshake_texto("WPA (0 handshake)"))
    check("3-4 pasos mdk4/bettercap registrados",
          all(t in PASOS for t in ("wifi_beacon_spam", "wifi_probe_flood",
                                   "wifi_evil_portal", "wifi_karma")))
    mapa = mapa_canales(redes)
    check("5 mapa de canales", len(mapa) == 14 and "1 redes" in mapa[5])
    import tempfile as _tf
    with _tf.TemporaryDirectory() as tmp:
        cfg_tmp = dict(cfg, carpeta_capturas=tmp)
        check("6 historial: registrar", registrar_redes(cfg_tmp, redes) == 2)
        check("6 historial: resumen",
              "2 redes distintas" in resumen_historial(cfg_tmp)[0])
        check("14 informe: se genera",
              os.path.exists(generar_informe(cfg_tmp).split(": ")[-1]))
        # 17 sincronizar: kit con un registro extra
        kit = os.path.join(tmp, "kit")
        os.makedirs(kit)
        with open(os.path.join(kit, "historial-redes.csv"), "w") as f:
            f.write("fecha,bssid,ssid,canal,senal,cifrado\n"
                    "2026-12-10 10:00:00,99:88:77:66:55:44,Otra,11,-60,WPA2\n")
        cfg_sync = dict(cfg_tmp, carpeta_kit_termux=kit)
        res_sync = sincronizar_kit(cfg_sync)
        with open(os.path.join(tmp, "historial-redes.csv")) as f:
            fusionado = f.read()
        check("17 sincronizar kit fusiona sin duplicar",
              "Otra" in fusionado and "MiRed" in fusionado
              and fusionado.count("MiRed") == 1)
    fila = fila_cascada([(88e6 + i * 1e5, -60 + (30 if i == 32 else 0))
                         for i in range(64)])
    check("7 cascada: fila con pico", len(fila) == 64 and "@" in fila)
    avion = parsear_sbs("MSG,3,1,1,ABC123,1,2026/12/11,15:00:00.000,"
                        "2026/12/11,15:00:00.000,AMX123,35000,450,90,"
                        "19.43,-99.13,,,,,,0")
    check("8 ADS-B: parseo SBS", avion is not None
          and avion["icao"] == "ABC123" and avion["vuelo"] == "AMX123")
    check("9-10 pasos FM/433 registrados",
          "sdr_fm" in PASOS and "sdr_433" in PASOS)
    disp = parsear_rtl433('{"model": "Acurite-606TX", "id": 123, '
                          '"temperature_C": 21.5}')
    check("10 rtl_433: parseo JSON", disp is not None
          and disp["model"] == "Acurite-606TX")
    puntos_ppm = [(98.5e6 + d, -60 + max(0, 40 - abs(d) / 5000))
                  for d in range(-200000, 200001, 5000)]
    ppm = centroide_ppm(puntos_ppm, 98.5e6)
    check("11 PPM: centroide exacto en sintético",
          ppm is not None and abs(ppm) < 5)
    check("12 paso IQ registrado", "sdr_iq" in PASOS)
    check("13 temperaturas degrada", isinstance(leer_temperaturas(), dict))
    from datetime import datetime as _dt, timedelta as _td
    ahora = _dt(2026, 12, 11, 23, 5)
    check("15 programador: cada_minutos",
          toca_correr({"cada_minutos": 60}, ahora, None)
          and not toca_correr({"cada_minutos": 60}, ahora,
                              ahora - _td(minutes=30)))
    check("15 programador: hora",
          toca_correr({"hora": "23:00"}, ahora, None)
          and not toca_correr({"hora": "23:00"},
                              _dt(2026, 12, 11, 22, 0), None))
    check("16 notificaciones sin configurar degrada",
          "sin configurar" in notificar(cfg, "prueba"))
    wifi, sdr = estado(cfg)
    check("estado sin hardware degrada", isinstance(wifi, dict)
          and isinstance(sdr, dict))
    check("perfil desconocido devuelve 1",
          ejecutar_perfil(cfg, "no-existe", confirmar=False) == 1)
    pasos_prueba = [{"tipo": "a"}, {"tipo": "b", "timeout": 5},
                    {"tipo": "c"}]
    check("dashboard: todas o solo una",
          len(seleccionar_pasos(pasos_prueba, None)) == 3
          and seleccionar_pasos(pasos_prueba, 2) == [(2, pasos_prueba[1])]
          and seleccionar_pasos(pasos_prueba, "c") == [(3, pasos_prueba[2])]
          and seleccionar_pasos(pasos_prueba, 9) == [])
    check("dashboard: timeout argumento > paso > config",
          timeout_de_paso(cfg, pasos_prueba[1], 9) == 9
          and timeout_de_paso(cfg, pasos_prueba[1], None) == 5
          and timeout_de_paso(cfg, pasos_prueba[0], None)
          == cfg.get("timeout_paso", 300))
    _DEADLINE_PASO[0] = time.time() - 1
    codigo_to, _ = correr(["true"], timeout=5)
    _DEADLINE_PASO[0] = None
    check("dashboard: deadline corta el comando", codigo_to == -2)
    check("rf: servicio por frecuencia",
          servicio_rf(98.5) == "FM comercial"
          and servicio_rf(915) == "ISM 915 (ELRS/Crossfire MX)"
          and servicio_rf(1090) == "ADS-B 1090")
    check("rf: listado degrada sin registro",
          isinstance(frecuencias_entorno(cfg), list))
    puntos_fm = [(88e6 + i * 100e3, -30.0) for i in range(200)]
    puntos_fm[105] = (98.5e6, 20.0)
    puntos_fm[45] = (92.5e6, 15.0)
    emisoras = detectar_emisoras_fm(puntos_fm)
    check("calibración: detecta emisoras FM fuertes",
          emisoras and emisoras[0][0] == 98.5
          and any(f == 92.5 for f, _ in emisoras))
    check("sintonizador: acción por banda",
          accion_sugerida(98.5) == "fm"
          and accion_sugerida(433.92) == "433"
          and accion_sugerida(1090) == "adsb"
          and accion_sugerida(915.2) == "espectro")
    check("visuales: color y degradación sin registro",
          color_potencia(-20, -20, 60) < color_potencia(60, -20, 60)
          and isinstance(mapa_calor_banda_hora(cfg), str)
          and isinstance(radar_frecuencias(cfg), str)
          and isinstance(ocupacion_servicios(cfg), str)
          and isinstance(mapa_adsb(cfg), str)
          and len(VISUALES_RTL) == 7)
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _tmp:
        _cfg3d = dict(cfg, carpeta_capturas=_tmp)
        _pts = [(433e6, -20.0), (433.92e6, 35.0), (434e6, -10.0)]
        _ruta = registrar_capa_live3d(_cfg3d, "433", _pts)
        _res = resumen_capa_live3d("433", _pts)
        _geo = geometria_live3d(24, 100, 16)
        check("live3d: registra capa y geometría cabe en 24 filas",
              _ruta is not None and os.path.exists(_ruta)
              and _res["pico_freq_mhz"] == 433.92
              and _geo["capas"] <= 6
              and _geo["base_y"] - (_geo["capas"] - 1)
              - _geo["altura_max"] >= 2)
    # todo3d: el servidor web se crea y responde sin terminal extra
    _srv = _crear_servidor_web_3d(cfg, puerto=0)
    import threading as _th
    import urllib.request as _url
    _th.Thread(target=_srv.serve_forever, daemon=True).start()
    try:
        with _url.urlopen(
                f"http://127.0.0.1:{_srv.server_address[1]}/api/datos",
                timeout=5) as _r:
            _datos = json.loads(_r.read().decode())
        check("todo3d: servidor 3D en hilo responde /api/datos",
              isinstance(_datos.get("capas"), list)
              and callable(todo_3d))
    finally:
        _srv.shutdown()
        _srv.server_close()
    with _tf.TemporaryDirectory() as _tmp_adsb:
        _cfg_adsb = dict(cfg, carpeta_capturas=_tmp_adsb)
        os.makedirs(_dir_adsb(_cfg_adsb), exist_ok=True)
        with open(os.path.join(_dir_adsb(_cfg_adsb), "aircraft.json"),
                  "w", encoding="utf-8") as _f:
            json.dump({"aircraft": [{"hex": "abc123", "flight": "TEST1",
                                     "lat": 19.4, "lon": -99.1,
                                     "alt_baro": 10000, "gs": 250}]}, _f)
        check("adsb: aircraft.json propio alimenta el mapa",
              "TEST1" in mapa_adsb(_cfg_adsb)
              and _rutas_aircraft(_cfg_adsb)[0].endswith(
                  os.path.join("adsb", "aircraft.json")))
    check("registro: NFC y dispositivos degradan sin datos",
          isinstance(mostrar_registro_nfc(cfg), str)
          and isinstance(mostrar_dispositivos_rtl(cfg), str))
    # liberar_dongle: el rtl_tcp propio se detiene; el ajeno solo avisa
    cfg_libre = dict(cfg, rtl_tcp_puerto=0)
    _RTL_TCP_PROCESO[0] = subprocess.Popen(["sleep", "30"])
    check("dongle: rtl_tcp propio se detiene al liberar",
          liberar_dongle(cfg_libre) is None
          and _RTL_TCP_PROCESO[0] is None)
    import socket as _sock
    servidor = _sock.socket()
    servidor.bind(("127.0.0.1", 0))
    servidor.listen(1)
    cfg_ajeno = dict(cfg, rtl_tcp_puerto=servidor.getsockname()[1])
    aviso = liberar_dongle(cfg_ajeno)
    servidor.close()
    check("dongle: rtl_tcp manual avisa sin matarlo",
          aviso is not None and "manual" in aviso)
    print(f"\nResultado: {'TODO VERDE' if not fallos else 'FALLOS: ' + str(fallos)}")
    return 0 if not fallos else 1


def main(argv):
    cfg = cargar_config()
    if len(argv) > 1:
        cmd = argv[1].lower()
        if cmd == "estado":
            estado(cfg)
            return 0
        if cmd == "drivers":
            return mostrar_drivers(cfg)
        if cmd == "instalar":
            return instalar(cfg, confirmar="--si" not in argv)
        if cmd == "entorno":
            print(configurar_entorno(cfg))
            return 0
        if cmd == "gqrx":
            print(lanzar_gqrx(cfg))
            return 0
        if cmd == "sdrangel":
            print(lanzar_sdrangel(cfg))
            return 0
        if cmd == "todo3d":
            return todo_3d(cfg)
        if cmd == "web3d":
            return servidor_web_3d(cfg)
        if cmd == "live3d":
            return dashboard_live_3d(cfg)
        if cmd == "gemelo":
            print(gemelo_digital_entorno(cfg))
            return 0
        if cmd == "mapa":
            print(mapa_senales_entorno(cfg))
            return 0
        if cmd == "dispositivos":
            if len(argv) > 2 and argv[2] == "registrar":
                seg = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else 60
                print(registrar_dispositivos_rtl(cfg, seg))
            else:
                print(mostrar_dispositivos_rtl(cfg))
            return 0
        if cmd == "nfc":
            print(mostrar_registro_nfc(cfg))
            return 0
        if cmd == "live":
            return dashboard_live(cfg)
        if cmd == "visual":
            if len(argv) > 2:
                freq = None
                if len(argv) > 3:
                    try:
                        freq = float(argv[3].replace(",", "."))
                    except ValueError:
                        freq = None
                print(ejecutar_visual(cfg, argv[2].lower(), freq_mhz=freq))
            else:
                print(modo_visuales_rtl(cfg))
            return 0
        if cmd == "sintonizar":
            if len(argv) > 2:
                try:
                    freq = float(argv[2].replace(",", "."))
                except ValueError:
                    print(f"frecuencia no válida: {argv[2]!r}")
                    return 2
                print(espectro_zoom(cfg, freq))
                print(sintonizar(cfg, freq))
            else:
                print(modo_sintonizador(cfg))
            return 0
        if cmd == "calibracion":
            print(modo_calibracion_rtl(cfg))
            return 0
        if cmd == "frecuencias":
            print(mostrar_frecuencias(cfg, limite=40))
            return 0
        if cmd == "perfiles":
            for nombre, p in cfg["perfiles"].items():
                print(f"{nombre:18} {p.get('descripcion', '')} "
                      f"({len(p.get('pasos', []))} pasos)")
            return 0
        if cmd == "perfil" and len(argv) > 2:
            solo = timeout = None
            resto = argv[3:]
            for i, a in enumerate(resto):
                if a == "--solo" and i + 1 < len(resto):
                    v = resto[i + 1]
                    solo = int(v) if v.isdigit() else v
                elif a == "--timeout" and i + 1 < len(resto) \
                        and resto[i + 1].isdigit():
                    timeout = int(resto[i + 1])
            return ejecutar_perfil(cfg, argv[2],
                                   confirmar="--si" not in argv,
                                   solo=solo, timeout=timeout)
        if cmd == "menu":
            return menu(cfg)
        if cmd == "probar":
            return probar()
        print(__doc__)
        return 2
    if sys.stdout.isatty():
        return tui(cfg)
    return menu(cfg)


if __name__ == "__main__":
    sys.exit(main(sys.argv))

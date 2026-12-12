#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
remoto.py — Control remoto del Panel PC RF desde Android (red local).

Levanta un servidor HTTP en la HP 205 para ejecutar acciones del panel
desde el teléfono (navegador o cliente Termux) y sincronizar los CSV.

Seguridad:
  * Token obligatorio en cada petición (cabecera X-Token). Se genera solo
    la primera vez y queda en panel-pc-config.json (clave remoto_token).
  * Lista blanca de acciones: no hay shell libre ni comandos arbitrarios.
  * Pensado para red local; no lo expongas a internet.
  * Cada acción queda registrada en capturas/remoto.log.

Uso:
  python3 main.py servidor          (desde la raíz del repo)
  python3 panel/remoto.py           (directo)
  python3 panel/remoto.py probar    autoprueba sin hardware

Acciones permitidas: estado, drivers, perfiles, perfil, monitor_on,
monitor_off, escaner, espectro, historial, informe.
Sincronización: GET/POST /api/csv/<nombre>.csv dentro de capturas/.

Autodetección por red local:
  * Beacon UDP broadcast al puerto 8766 cada 3 s anunciando el panel,
    para que el cliente encuentre la IP sin teclearla.
  * Emparejamiento con código corto de 6 dígitos mostrado en consola
    (válido 10 minutos, máximo 5 intentos): POST /api/emparejar.
  * Sesiones: cada cliente se identifica (cabecera X-Cliente) y manda
    latido (POST /api/latido); GET /api/sesiones lista las vivas.
"""

import contextlib
import importlib.util
import io
import json
import os
import secrets
import socket
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))


def cargar_panel():
    ruta = os.path.join(BASE, "panel-pc.py")
    spec = importlib.util.spec_from_file_location("panel_pc", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


panel = cargar_panel()
cfg = panel.cargar_config()
BLOQUEO = threading.Lock()  # una acción a la vez
PUERTO_BEACON = 8766
SESIONES = {}  # nombre -> {"ip":..., "ultima_vez": epoch, "acciones": n}
EMPAREJAMIENTO = {"codigo": None, "caduca": 0, "intentos": 0}


def nuevo_codigo_emparejamiento():
    EMPAREJAMIENTO["codigo"] = f"{secrets.randbelow(1000000):06d}"
    EMPAREJAMIENTO["caduca"] = time.time() + 600  # 10 minutos
    EMPAREJAMIENTO["intentos"] = 0
    return EMPAREJAMIENTO["codigo"]


def registrar_sesion(nombre, ip):
    if not nombre:
        return
    sesion = SESIONES.setdefault(nombre, {"ip": ip, "ultima_vez": 0,
                                          "acciones": 0})
    sesion["ip"] = ip
    sesion["ultima_vez"] = time.time()
    sesion["acciones"] += 1


def sesiones_vivas():
    ahora = time.time()
    return [{"nombre": n, "ip": s["ip"],
             "hace_segundos": int(ahora - s["ultima_vez"]),
             "viva": ahora - s["ultima_vez"] < 90,
             "acciones": s["acciones"]}
            for n, s in sorted(SESIONES.items())]


def carga_beacon(puerto):
    return json.dumps({"servicio": "panel-pc-rf", "puerto": puerto,
                       "equipo": socket.gethostname(),
                       "version": 1}).encode("utf-8")


def hilo_beacon(puerto):
    """Anuncia el panel por UDP broadcast para la autodetección."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    while True:
        try:
            sock.sendto(carga_beacon(puerto),
                        ("255.255.255.255", PUERTO_BEACON))
        except OSError:
            pass
        time.sleep(3)


def hilo_descubrimiento(puerto):
    """Responde consultas de búsqueda del cliente (unicast de vuelta)."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", PUERTO_BEACON))
    except OSError:
        return
    while True:
        try:
            datos, direccion = sock.recvfrom(2048)
            if json.loads(datos).get("buscar") == "panel-pc-rf":
                sock.sendto(carga_beacon(puerto), direccion)
        except (OSError, ValueError, AttributeError):
            continue


def token_remoto():
    tok = cfg.get("remoto_token")
    if not tok:
        tok = secrets.token_hex(16)
        cfg["remoto_token"] = tok
        panel.guardar_config(cfg)
    return tok


def capturar(funcion, *args, **kwargs):
    """Ejecuta una función del panel y devuelve su salida como texto."""
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        resultado = funcion(*args, **kwargs)
    texto = salida.getvalue().strip()
    if isinstance(resultado, str) and resultado:
        texto = (texto + "\n" + resultado).strip()
    return texto or "(sin salida)"


def accion_estado():
    return capturar(panel.estado, cfg)


def accion_drivers():
    return capturar(panel.mostrar_drivers, cfg)


def accion_perfiles():
    lineas = [f"{n:18} {p.get('descripcion', '')} ({len(p.get('pasos', []))} pasos)"
              for n, p in cfg["perfiles"].items()]
    return "\n".join(lineas)


def accion_perfil(params):
    nombre = str(params.get("nombre", ""))
    if nombre not in cfg["perfiles"]:
        raise ValueError(f"perfil desconocido: {nombre!r}. "
                         f"Disponibles: {', '.join(cfg['perfiles'])}")
    solo = params.get("solo")
    if isinstance(solo, str) and solo.isdigit():
        solo = int(solo)
    timeout = params.get("timeout")
    timeout = int(timeout) if str(timeout).isdigit() else None
    return capturar(panel.ejecutar_perfil, cfg, nombre, confirmar=False,
                    solo=solo, timeout=timeout)


def accion_monitor(params):
    accion = "on" if params.get("accion") == "on" else "off"
    return capturar(panel.paso_wifi_monitor, cfg, {"accion": accion}, print)


def accion_escaner(params):
    segundos = max(4, min(60, int(params.get("segundos", 10))))
    return capturar(panel.escaner_vivo, cfg, segundos=segundos)


def accion_espectro(params):
    banda = str(params.get("banda", "fm")).lower()
    if banda not in ("fm", "433", "868", "915", "gsm"):
        raise ValueError(f"banda no permitida: {banda!r}")
    return capturar(panel.espectro_ascii, cfg, banda, print)


def accion_historial():
    return "\n".join(panel.resumen_historial(cfg))


def accion_informe():
    return capturar(panel.generar_informe, cfg)


ACCIONES = {
    "estado": lambda p: accion_estado(),
    "drivers": lambda p: accion_drivers(),
    "perfiles": lambda p: accion_perfiles(),
    "perfil": accion_perfil,
    "monitor_on": lambda p: accion_monitor({"accion": "on"}),
    "monitor_off": lambda p: accion_monitor({"accion": "off"}),
    "escaner": accion_escaner,
    "espectro": accion_espectro,
    "historial": lambda p: accion_historial(),
    "frecuencias": lambda p: panel.mostrar_frecuencias(cfg, limite=40),
    "calibracion": lambda p: capturar(panel.modo_calibracion_rtl, cfg),
    "sintonizar": lambda p: panel.espectro_zoom(
        cfg, float(p.get("freq_mhz", 98.5))),
    "dispositivos": lambda p: panel.mostrar_dispositivos_rtl(cfg),
    "nfc": lambda p: panel.mostrar_registro_nfc(cfg),
    "mapa": lambda p: panel.mapa_senales_entorno(cfg),
    "gemelo": lambda p: panel.gemelo_digital_entorno(cfg),
    "informe": lambda p: accion_informe(),
}

PAGINA = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Panel PC RF — remoto</title>
<style>
body{font-family:system-ui,sans-serif;background:#0b1020;color:#e8ecf8;margin:16px}
h1{font-size:20px} button{margin:4px;padding:12px 16px;border:0;border-radius:10px;
background:#1d2a4d;color:#fff;font-size:15px} button:active{background:#2c3f73}
pre{background:#05070f;padding:12px;border-radius:10px;overflow:auto;
white-space:pre-wrap;font-size:12px;min-height:120px}
input{padding:10px;border-radius:8px;border:1px solid #334;width:70%}
</style></head><body>
<h1>Panel PC RF — control remoto</h1>
<p><input id="tok" type="password" placeholder="Token del panel">
<button onclick="guardar()">Guardar token</button></p>
<div id="botones"></div>
<pre id="salida">Listo.</pre>
<script>
const ACCIONES=[["estado","Estado"],["drivers","Drivers"],["perfiles","Perfiles"],
["monitor_on","Monitor ON"],["monitor_off","Monitor OFF"],["escaner","Escáner WiFi 10s"],
["espectro","Espectro FM"],["historial","Historial"],["informe","Informe"]];
const tok=()=>localStorage.getItem("panel_token")||"";
document.getElementById("tok").value=tok();
function guardar(){localStorage.setItem("panel_token",
document.getElementById("tok").value.trim());sal("Token guardado.");}
function sal(t){document.getElementById("salida").textContent=t;}
async function correr(accion){
 sal("Ejecutando "+accion+"…");
 try{
  const r=await fetch("/api/accion",{method:"POST",
   headers:{"Content-Type":"application/json","X-Token":tok()},
   body:JSON.stringify({accion:accion,params:{}})});
  const d=await r.json();
  sal(d.salida||d.error||("HTTP "+r.status));
 }catch(e){sal("Error de red: "+e);}
}
for(const [a,n] of ACCIONES){
 const b=document.createElement("button");b.textContent=n;
 b.onclick=()=>correr(a);document.getElementById("botones").appendChild(b);}
</script></body></html>"""


def registrar(ip, detalle):
    try:
        os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
        with open(os.path.join(cfg["carpeta_capturas"], "remoto.log"),
                  "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {ip} {detalle}\n")
    except OSError:
        pass


def ruta_csv(nombre):
    """Solo nombres .csv simples dentro de capturas/ (sin rutas)."""
    if (not nombre.endswith(".csv") or "/" in nombre or "\\" in nombre
            or nombre.startswith(".")):
        return None
    return os.path.join(cfg["carpeta_capturas"], nombre)


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silencio; el registro va a remoto.log
        pass

    def _json(self, codigo, datos):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _autorizado(self):
        return secrets.compare_digest(
            self.headers.get("X-Token", ""), token_remoto())

    def _emparejar(self, cuerpo):
        """Código corto de consola -> token. Sin token previo, con límites."""
        try:
            datos = json.loads(cuerpo or b"{}")
            codigo = str(datos.get("codigo", ""))
            nombre = str(datos.get("nombre", "android"))[:40]
        except (ValueError, AttributeError):
            return self._json(400, {"error": "json no válido"})
        emp = EMPAREJAMIENTO
        if (not emp["codigo"] or time.time() > emp["caduca"]
                or emp["intentos"] >= 5):
            registrar(self.client_address[0], "emparejamiento no disponible")
            return self._json(403, {"error": "código caducado o agotado; "
                                            "reinicia el servidor para uno nuevo"})
        if not secrets.compare_digest(codigo, emp["codigo"]):
            emp["intentos"] += 1
            registrar(self.client_address[0],
                      f"emparejamiento fallido ({emp['intentos']}/5)")
            return self._json(401, {"error": "código incorrecto"})
        emp["codigo"] = None  # un solo uso
        registrar_sesion(nombre, self.client_address[0])
        registrar(self.client_address[0], f"emparejado: {nombre}")
        return self._json(200, {"token": token_remoto(),
                                "salida": f"emparejado como {nombre}"})

    def do_GET(self):
        if self.path == "/":
            cuerpo = PAGINA.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
            return
        if self.path == "/api/sesiones":
            if not self._autorizado():
                return self._json(401, {"error": "token inválido"})
            return self._json(200, {"sesiones": sesiones_vivas()})
        if self.path.startswith("/api/csv/"):
            if not self._autorizado():
                return self._json(401, {"error": "token inválido"})
            ruta = ruta_csv(self.path[len("/api/csv/"):])
            if not ruta or not os.path.exists(ruta):
                return self._json(404, {"error": "csv no encontrado"})
            with open(ruta, "rb") as f:
                cuerpo = f.read()
            registrar(self.client_address[0], f"GET csv {os.path.basename(ruta)}")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
            return
        self._json(404, {"error": "ruta no encontrada"})

    def do_POST(self):
        largo = int(self.headers.get("Content-Length", 0))
        cuerpo = self.rfile.read(largo) if largo else b""
        if self.path == "/api/emparejar":
            return self._emparejar(cuerpo)
        if not self._autorizado():
            registrar(self.client_address[0], "POST sin token válido")
            return self._json(401, {"error": "token inválido"})
        registrar_sesion(self.headers.get("X-Cliente", ""),
                         self.client_address[0])
        if self.path == "/api/latido":
            return self._json(200, {"salida": "latido registrado",
                                    "sesiones": sesiones_vivas()})
        if self.path.startswith("/api/csv/"):
            ruta = ruta_csv(self.path[len("/api/csv/"):])
            if not ruta:
                return self._json(400, {"error": "nombre de csv no válido"})
            os.makedirs(cfg["carpeta_capturas"], exist_ok=True)
            with open(ruta, "wb") as f:
                f.write(cuerpo)
            registrar(self.client_address[0],
                      f"POST csv {os.path.basename(ruta)} ({len(cuerpo)} bytes)")
            return self._json(200, {"salida": f"{os.path.basename(ruta)} "
                                              f"recibido ({len(cuerpo)} bytes)"})
        if self.path != "/api/accion":
            return self._json(404, {"error": "ruta no encontrada"})
        try:
            datos = json.loads(cuerpo or b"{}")
            accion = str(datos.get("accion", ""))
            params = datos.get("params") or {}
        except (ValueError, AttributeError):
            return self._json(400, {"error": "json no válido"})
        if accion not in ACCIONES:
            registrar(self.client_address[0], f"acción rechazada: {accion!r}")
            return self._json(400, {"error": f"acción no permitida: {accion!r}. "
                                            f"Permitidas: {', '.join(ACCIONES)}"})
        registrar(self.client_address[0], f"acción {accion} {params}")
        with BLOQUEO:
            try:
                salida = ACCIONES[accion](params)
            except Exception as e:  # la acción falló; el servidor sigue vivo
                return self._json(500, {"error": f"{accion}: {e}"})
        self._json(200, {"salida": salida})


def ip_local():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def servir():
    puerto = int(cfg.get("remoto_puerto", 8765))
    servidor = ThreadingHTTPServer(("0.0.0.0", puerto), Manejador)
    threading.Thread(target=hilo_beacon, args=(puerto,), daemon=True).start()
    threading.Thread(target=hilo_descubrimiento, args=(puerto,),
                     daemon=True).start()
    codigo = nuevo_codigo_emparejamiento()
    print(panel.caja("CONTROL REMOTO — ANDROID → UBUNTU", [
        f"En el teléfono abre:  http://{ip_local()}:{puerto}/",
        f"Código de emparejamiento (10 min): {codigo}",
        "  En Termux: cliente-remoto.py emparejar " + codigo,
        f"Token (alternativa manual): {token_remoto()}",
        "",
        "Autodetección activa: beacon UDP en el puerto 8766.",
        "Acciones: " + ", ".join(ACCIONES),
        "Sincronización CSV: /api/csv/<nombre>.csv",
        "Solo red local. Ctrl+C para detener.",
    ]), flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    return 0


def probar():
    """Autoprueba: levanta el servidor en un puerto libre y lo ejercita."""
    import tempfile
    import urllib.error
    import urllib.request

    cfg["carpeta_capturas"] = tempfile.mkdtemp(prefix="remoto-prueba-")
    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    puerto = servidor.server_address[1]
    hilo = threading.Thread(target=servidor.serve_forever, daemon=True)
    hilo.start()
    base = f"http://127.0.0.1:{puerto}"
    tok = token_remoto()
    fallos = []

    def pedir(ruta, datos=None, token=None, crudo=None):
        req = urllib.request.Request(base + ruta, method="POST" if datos is not None or crudo is not None else "GET")
        if token:
            req.add_header("X-Token", token)
        cuerpo = crudo if crudo is not None else (
            json.dumps(datos).encode() if datos is not None else None)
        try:
            with urllib.request.urlopen(req, data=cuerpo, timeout=30) as r:
                return r.status, r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "ignore")

    def comprobar(nombre, condicion):
        print(f"  [{'OK' if condicion else 'FALLO'}] {nombre}")
        if not condicion:
            fallos.append(nombre)

    codigo, _ = pedir("/api/accion", {"accion": "estado"})
    comprobar("sin token -> 401", codigo == 401)
    codigo, cuerpo = pedir("/api/accion", {"accion": "estado"}, token=tok)
    comprobar("estado con token -> 200 y salida", codigo == 200 and "Sistema" in cuerpo)
    codigo, _ = pedir("/api/accion", {"accion": "rm -rf /"}, token=tok)
    comprobar("acción fuera de la lista -> 400", codigo == 400)
    codigo, _ = pedir("/api/csv/prueba.csv", token=tok, crudo=b"a,b\n1,2\n")
    comprobar("subir csv -> 200", codigo == 200)
    codigo, cuerpo = pedir("/api/csv/prueba.csv", token=tok)
    comprobar("bajar csv -> contenido íntegro", codigo == 200 and cuerpo == "a,b\n1,2\n")
    codigo, _ = pedir("/api/csv/../panel-pc-config.json", token=tok)
    comprobar("ruta con ../ rechazada", codigo in (400, 404))
    codigo_emp = nuevo_codigo_emparejamiento()
    codigo, _ = pedir("/api/emparejar", {"codigo": "000000", "nombre": "prueba"})
    comprobar("emparejar con código malo -> 401", codigo == 401)
    codigo, cuerpo = pedir("/api/emparejar",
                           {"codigo": codigo_emp, "nombre": "prueba"})
    comprobar("emparejar con código bueno -> token",
              codigo == 200 and tok in cuerpo)
    codigo, _ = pedir("/api/emparejar",
                      {"codigo": codigo_emp, "nombre": "prueba"})
    comprobar("código de un solo uso -> 403", codigo == 403)
    codigo, cuerpo = pedir("/api/sesiones", token=tok)
    comprobar("sesiones lista la emparejada",
              codigo == 200 and "prueba" in cuerpo)
    carga = json.loads(carga_beacon(puerto))
    comprobar("beacon anuncia servicio y puerto",
              carga["servicio"] == "panel-pc-rf" and carga["puerto"] == puerto)
    servidor.shutdown()
    print("\nResultado:", "TODO VERDE" if not fallos else f"FALLOS: {fallos}")
    return 1 if fallos else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "probar":
        sys.exit(probar())
    sys.exit(servir())

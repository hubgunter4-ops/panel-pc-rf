#!/usr/bin/env python3
"""
registro-entorno-rf.py — Analizar las frecuencias del entorno y capturarlas
en un registro (log) con RTL-SDR RTL2832U (R828D) en Termux. Solo recepción.
Sin root: dongle -> app driver RTL-SDR -> rtl_tcp 127.0.0.1:1234
(igual que espectro-rtl.py).

Qué hace: barre las bandas del entorno por pasos, y por cada paso guarda
una fila en registro-entorno-rf.csv con fecha/hora, frecuencia, potencia
media, pico máximo y frecuencia del pico. Con varias capturas, `resumen`
dice qué frecuencias están siempre, cuáles aparecieron nuevas y cuáles
son las más fuertes.

Perfiles de barrido:
  rapido    FM 88-108, 2m 144-148, 70cm 430-440, 868, 915, GSM850/900
            (~244 pasos, ~1 min por barrido)
  completo  24-1766 MHz en pasos de 2 MHz (~871 pasos, ~3 min por barrido)

Modos:
  python3 registro-entorno-rf.py capturar [--perfil rapido|completo]
          [--start 88 --stop 108 --step 0.5] [--simular]
  python3 registro-entorno-rf.py vigilar [--perfil rapido] [--cada 5] [--durante 60]
  python3 registro-entorno-rf.py resumen [--out resumen.txt]
  python3 registro-entorno-rf.py listar
  python3 registro-entorno-rf.py probar    # autoprueba sin dongle

Potencia en dB RELATIVA (sin calibrar, como espectro-rtl.py): sirve para
comparar frecuencias entre sí y ver qué aparece/desaparece, no para dBm
absolutos. Para potencia absoluta estimada ver exposicion-rf.py.

Requisitos: python3 + numpy, driver RTL-SDR en 127.0.0.1:1234
(ver sdr-termux.sh / instalar-driver-rtl.sh).
"""
import argparse
import csv
import json
import math
import shutil
import socket
import struct
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

try:
    import numpy as np
except ImportError:
    print("Falta numpy: pkg install python numpy  (Termux)  o  pip install numpy")
    sys.exit(1)

BASE = Path(__file__).resolve().parent
CSV_PATH = BASE / "registro-entorno-rf.csv"
CAMPOS = ["fecha_hora", "sweep_id", "freq_mhz", "potencia_db_media",
          "pico_db", "pico_freq_mhz", "lat", "lon", "precision_m"]

HOST_DEF = "127.0.0.1"
PORT_DEF = 1234
SRATE = 2_400_000
NFFT = 4096

# (nombre, fmin, fmax, paso MHz) del perfil rápido
PERFIL_RAPIDO = [
    ("FM", 88.0, 108.0, 0.5),
    ("2m", 144.0, 148.0, 0.5),
    ("70cm/433", 430.0, 440.0, 0.5),
    ("868", 868.0, 870.0, 0.5),
    ("915", 902.0, 928.0, 0.5),
    ("GSM850", 869.0, 894.0, 0.5),
    ("GSM900", 925.0, 960.0, 0.5),
]


# ---------- rtl_tcp (mismo protocolo que espectro-rtl.py) ----------

class RtlTcp:
    def __init__(self, host, port, timeout=5):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        # Limitar el buffer de recepción: si el cliente no lee
        # durante un rato (pausa entre revisiones), rtl_tcp puede
        # encolar MB de muestras viejas; con 256 KB el descarte
        # de tune() siempre alcanza datos frescos.
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
        except OSError:
            pass
        hdr = b""
        while len(hdr) < 12:
            d = self.sock.recv(12 - len(hdr))
            if not d:
                raise ConnectionError("rtl_tcp cerró la conexión al leer la cabecera")
            hdr += d
        tuner = struct.unpack(">I", hdr[0:4])[0]
        print(f"rtl_tcp {host}:{port} — sintonizador tipo {tuner}")

    def cmd(self, code, value):
        self.sock.sendall(struct.pack(">BI", code, value))

    def set_ppm(self, ppm):
        self.sock.sendall(struct.pack(">Bi", 0x05, int(ppm)))

    def tune(self, freq_mhz, srate=SRATE, gain_db=40.0, ppm=0):
        if ppm:
            self.set_ppm(ppm)
        self.cmd(0x01, int(freq_mhz * 1_000_000))
        self.cmd(0x02, int(srate))
        self.cmd(0x03, 1)
        self.cmd(0x04, int(gain_db * 10))
        time.sleep(0.12)
        # Descartar ~0.1 s de muestras de asentamiento del sintonizador.
        # Cantidad fija: vaciar "hasta que no llegue nada" se cuelga
        # porque rtl_tcp transmite de forma continua y nunca hay pausa.
        need = int(srate * 0.1) * 2
        got = 0
        self.sock.settimeout(5)
        while got < need:
            d = self.sock.recv(min(65536, need - got))
            if not d:
                break
            got += len(d)

    def read_samples(self, n_samples):
        need = n_samples * 2
        buf = bytearray()
        while len(buf) < need:
            d = self.sock.recv(min(65536, need - len(buf)))
            if not d:
                break
            buf.extend(d)
        return bytes(buf)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class SimuladorRTL:
    """Genera espectro sintético (ruido + tonos fijos) para probar el
    registro sin dongle. Misma interfaz mínima que RtlTcp."""

    TONOS_MHZ = [98.5, 433.92, 915.0, 949.0]  # FM, ISM433, ISM915, GSM900

    def __init__(self):
        self.centro = 98.5
        self.rng = np.random.default_rng(7)
        print("MODO SIMULADO: sin dongle, tonos en 98.5 / 433.92 / 915 / 949 MHz")

    def tune(self, freq_mhz, srate=SRATE, gain_db=40.0, ppm=0):
        self.centro = freq_mhz

    def read_samples(self, n_samples):
        t = np.arange(n_samples)
        iq = (self.rng.standard_normal(n_samples)
              + 1j * self.rng.standard_normal(n_samples)) * 0.02
        for f in self.TONOS_MHZ:
            df = (f - self.centro) * 1e6 / SRATE  # ciclos por muestra
            if abs(df) < 0.5:
                iq = iq + 0.4 * np.exp(2j * np.pi * df * t)
        u8 = np.empty(n_samples * 2, dtype=np.uint8)
        u8[0::2] = np.clip((iq.real * 127.5 + 127.5), 0, 255).astype(np.uint8)
        u8[1::2] = np.clip((iq.imag * 127.5 + 127.5), 0, 255).astype(np.uint8)
        return u8.tobytes()

    def close(self):
        pass


def iq_to_complex(raw):
    u8 = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
    if len(u8) % 2:
        u8 = u8[:-1]
    iq = u8.reshape(-1, 2)
    return (iq[:, 0] - 127.5) / 127.5 + 1j * (iq[:, 1] - 127.5) / 127.5


def fft_power_db(samples, srate, center_mhz):
    """FFT promediada en trozos de 4096 -> (freqs MHz, potencia dB relativa)."""
    nfft = NFFT
    n = len(samples)
    if n < nfft:
        nfft = 1 << int(math.log2(n)) if n >= 256 else n
    nchunks = max(1, n // nfft)
    acc = np.zeros(nfft, dtype=np.float64)
    win = np.hanning(nfft)
    for c in range(nchunks):
        chunk = samples[c * nfft:(c + 1) * nfft] * win
        spec = np.fft.fftshift(np.fft.fft(chunk))
        acc += 20 * np.log10(np.abs(spec) + 1e-9)
    acc /= nchunks
    freqs = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / srate)) / 1e6 + center_mhz
    return freqs, acc


def pasos_de_barrido(perfil, start, stop, step):
    """Devuelve la lista de (frecuencia central, paso) a medir."""
    if start is not None and stop is not None:
        pasos = []
        f = start
        while f <= stop + 1e-9:
            pasos.append((round(f, 4), step))
            f += step
        return pasos
    if perfil == "completo":
        pasos = []
        f = 24.0 + 1.0
        while f <= 1766.0:
            pasos.append((round(f, 4), 2.0))
            f += 2.0
        return pasos
    pasos = []
    for _nombre, fmin, fmax, st in PERFIL_RAPIDO:
        f = fmin + st / 2.0
        while f <= fmax + 1e-9:
            pasos.append((round(f, 4), st))
            f += st
    return pasos


def parsear_ubicacion(texto):
    """Parsea el JSON de `termux-location`. Devuelve dict con lat/lon/
    precisión o None si no trae posición."""
    try:
        d = json.loads(texto)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(d, dict) or "latitude" not in d or "longitude" not in d:
        return None
    return {"lat": float(d["latitude"]), "lon": float(d["longitude"]),
            "precision_m": float(d.get("accuracy") or 0)}


def obtener_ubicacion():
    """Una lectura de GPS con Termux:API. None si no hay Termux:API,
    si el GPS está apagado o si no hay fix. No rompe la captura."""
    if not shutil.which("termux-location"):
        return None
    try:
        p = subprocess.run(["termux-location", "-p", "gps", "-r", "once"],
                           capture_output=True, text=True, timeout=20)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if p.returncode != 0:
        return None
    return parsear_ubicacion(p.stdout or "")


def capturar_barrido(rtl, pasos, gain, ppm, sweep_id, ubicacion=None):
    """Un barrido completo. Devuelve la lista de filas para el CSV.
    `ubicacion` es un dict lat/lon/precision_m o None; es la misma
    para todo el barrido (se toma una vez al empezar)."""
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    filas = []
    n = len(pasos)
    for i, (fc, _st) in enumerate(pasos, 1):
        rtl.tune(fc, SRATE, gain, ppm)
        raw = rtl.read_samples(NFFT * 4)
        samples = iq_to_complex(raw)
        if len(samples) < 256:
            continue
        freqs, power = fft_power_db(samples, SRATE, fc)
        filas.append({
            "fecha_hora": fecha, "sweep_id": sweep_id,
            "freq_mhz": f"{fc:.4f}",
            "potencia_db_media": f"{float(np.mean(power)):.1f}",
            "pico_db": f"{float(np.max(power)):.1f}",
            "pico_freq_mhz": f"{float(freqs[int(np.argmax(power))]):.4f}",
            "lat": f"{ubicacion['lat']:.6f}" if ubicacion else "",
            "lon": f"{ubicacion['lon']:.6f}" if ubicacion else "",
            "precision_m": f"{ubicacion['precision_m']:.1f}" if ubicacion else "",
        })
        if i % 50 == 0 or i == n:
            print(f"  {i}/{n}  {fc:.2f} MHz", flush=True)
    return filas


def guardar_filas(filas):
    if not CSV_PATH.exists():
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAMPOS)
            w.writeheader()
            w.writerows(filas)
        return
    # Si el CSV es de una versión anterior (sin lat/lon), migra la
    # cabecera: reescribe el archivo con las columnas nuevas vacías.
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        lector = csv.DictReader(f)
        viejas = list(lector)
        cabecera_vieja = lector.fieldnames or []
    if cabecera_vieja == CAMPOS:
        with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=CAMPOS).writerows(filas)
        return
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS)
        w.writeheader()
        for r in viejas:
            w.writerow({c: r.get(c, "") for c in CAMPOS})
        w.writerows(filas)


def cargar():
    if not CSV_PATH.exists():
        return []
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def nuevo_sweep_id(filas):
    ids = {r["sweep_id"] for r in filas}
    n = 1
    while f"sweep-{n:03d}" in ids:
        n += 1
    return f"sweep-{n:03d}"


def cmd_capturar(args):
    pasos = pasos_de_barrido(args.perfil, args.start, args.stop, args.step)
    if not pasos:
        print("Barrido vacío: revisa --start/--stop/--step o el perfil.")
        return 2
    print(f"Barrido: {len(pasos)} pasos "
          f"({pasos[0][0]:.1f}-{pasos[-1][0]:.1f} MHz, ~{len(pasos) * 0.25:.0f} s)...")
    rtl = SimuladorRTL() if args.simular else RtlTcp(args.host, args.port)
    ubicacion = None
    if args.gps:
        print("Tomando ubicación GPS (Termux:API)...", flush=True)
        ubicacion = obtener_ubicacion()
        if ubicacion:
            print(f"Ubicación: {ubicacion['lat']:.6f}, {ubicacion['lon']:.6f} "
                  f"(±{ubicacion['precision_m']:.0f} m)")
        else:
            print("Sin ubicación GPS (¿Termux:API o GPS apagado?). "
                  "La captura sigue sin coordenadas.")
    try:
        sid = nuevo_sweep_id(cargar())
        filas = capturar_barrido(rtl, pasos, args.gain, args.ppm, sid, ubicacion)
    except KeyboardInterrupt:
        print("\nBarrido interrumpido.")
        return 1
    finally:
        rtl.close()
    if not filas:
        print("Sin datos.")
        return 1
    guardar_filas(filas)
    print(f"\n{sid}: {len(filas)} filas guardadas en {CSV_PATH}")
    return 0


def cmd_vigilar(args):
    fin = time.time() + args.durante * 60
    n = 0
    while time.time() < fin:
        n += 1
        print(f"\n--- Captura {n} — {datetime.now().strftime('%H:%M:%S')} ---")
        rc = cmd_capturar(args)
        if rc != 0:
            return rc
        restante = fin - time.time()
        if restante > 0:
            time.sleep(min(args.cada * 60, restante))
    print(f"\nVigilancia terminada ({n} capturas en {CSV_PATH}). "
          "Corre: python3 registro-entorno-rf.py resumen")
    return 0


def cmd_listar(args):
    filas = cargar()
    if not filas:
        print("Sin capturas todavía. Corre: python3 registro-entorno-rf.py capturar")
        return 0
    print(f"{len(filas)} filas en {CSV_PATH}\n")
    for r in filas[-25:]:
        print(f"{r['fecha_hora']} {r['sweep_id']} {float(r['freq_mhz']):9.3f} MHz "
              f"media {float(r['potencia_db_media']):6.1f} dB  "
              f"pico {float(r['pico_db']):6.1f} dB @ {float(r['pico_freq_mhz']):.3f} MHz")
    return 0


def cmd_resumen(args):
    filas = cargar()
    if not filas:
        print("Sin capturas todavía.")
        return 0
    sweeps = sorted({r["sweep_id"] for r in filas})
    n_sw = len(sweeps)
    ultimo = sweeps[-1]
    # Umbral sobre los PICOS, no sobre la potencia media: la media del
    # ruido ronda -1.5 dB y su pico ~21 dB, así que un umbral sacado de
    # la media (8.5 dB) marcaría el ruido como señal. Con los picos, la
    # mediana ronda 21 dB y el umbral ~31 dB separa tonos de ruido.
    pot = [float(r["pico_db"]) for r in filas]
    umbral = float(np.median(pot)) + 10.0

    por_freq = defaultdict(list)
    for r in filas:
        por_freq[r["freq_mhz"]].append(r)
    lineas = []
    lineas.append(f"Registro del entorno — {len(filas)} filas, {n_sw} barridos")
    lineas.append(f"Umbral de señal: mediana de picos + 10 dB = {umbral:.1f} dB (relativa)")
    lineas.append("")
    lineas.append("Top 15 frecuencias por pico máximo:")
    top = sorted(por_freq.items(),
                 key=lambda kv: max(float(x["pico_db"]) for x in kv[1]),
                 reverse=True)[:15]
    for fmhz, rs in top:
        mx = max(float(x["pico_db"]) for x in rs)
        med = float(np.median([float(x["potencia_db_media"]) for x in rs]))
        n_act = sum(1 for x in rs if float(x["pico_db"]) > umbral)
        lineas.append(f"  {float(fmhz):9.3f} MHz  pico {mx:6.1f} dB  "
                      f"media {med:6.1f} dB  activo {n_act}/{n_sw} barridos")
    lineas.append("")
    lineas.append("Siempre presentes (medidas en todos los barridos y activas en todos):")
    siempre = [f for f, rs in por_freq.items()
               if len({x["sweep_id"] for x in rs}) == n_sw
               and all(float(x["pico_db"]) > umbral for x in rs)]
    lineas.append("  " + (", ".join(f"{float(f):.2f} MHz" for f in sorted(siempre, key=float))
                          if siempre else "ninguna"))
    lineas.append("")
    lineas.append(f"Nuevas en el último barrido ({ultimo}):")
    lineas.append("  (activas ahora, medidas antes y nunca activas hasta ahora)")
    nuevas = []
    primeras = []
    for fmhz, rs in por_freq.items():
        en_ultimo = [x for x in rs if x["sweep_id"] == ultimo]
        antes = [x for x in rs if x["sweep_id"] != ultimo]
        if not en_ultimo or float(en_ultimo[0]["pico_db"]) <= umbral:
            continue
        if not antes:
            primeras.append((fmhz, float(en_ultimo[0]["pico_db"])))
        elif max(float(x["pico_db"]) for x in antes) <= umbral:
            nuevas.append((fmhz, float(en_ultimo[0]["pico_db"])))
    if nuevas:
        for fmhz, p in sorted(nuevas, key=lambda x: -x[1]):
            lineas.append(f"  {float(fmhz):9.3f} MHz  pico {p:6.1f} dB")
    else:
        lineas.append("  ninguna")
    if primeras:
        lineas.append("")
        lineas.append("  Vistas por primera vez (no se habían medido antes):")
        for fmhz, p in sorted(primeras, key=lambda x: -x[1]):
            lineas.append(f"  {float(fmhz):9.3f} MHz  pico {p:6.1f} dB")
    # Ubicaciones por barrido (si las capturas se hicieron con --gps)
    con_gps = [r for r in filas if r.get("lat")]
    if con_gps:
        lineas.append("")
        lineas.append("Ubicaciones por barrido:")
        vistos = {}
        for r in filas:
            if r.get("lat"):
                vistos[r["sweep_id"]] = (r["lat"], r["lon"], r.get("precision_m", ""))
        for sid in sweeps:
            if sid in vistos:
                lat, lon, prec = vistos[sid]
                lineas.append(f"  {sid}  {lat}, {lon}"
                              + (f"  (±{float(prec):.0f} m)" if prec else ""))
    texto = "\n".join(lineas)
    print(texto)
    if args.out:
        Path(args.out).write_text(texto + "\n", encoding="utf-8")
        print(f"\nResumen guardado en {args.out}")
    return 0


def cmd_probar(args):
    global CSV_PATH
    print("Autoprueba (sin dongle, espectro simulado):\n")
    ok = True
    # La prueba escribe en un CSV temporal, no en el registro real.
    csv_real = CSV_PATH
    CSV_PATH = BASE / "registro-entorno-rf-PRUEBA.csv"

    def check(nombre, cond, detalle=""):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FALLO'}  {nombre} {detalle}")
        ok = ok and cond

    # Pasos del perfil rápido y del completo
    pr = pasos_de_barrido("rapido", None, None, 0.5)
    check("Perfil rápido cubre FM..GSM900", len(pr) > 200 and pr[0][0] == 88.25,
          f"= {len(pr)} pasos")
    pc = pasos_de_barrido("completo", None, None, 2.0)
    check("Perfil completo 24-1766 MHz", len(pc) > 800, f"= {len(pc)} pasos")
    # Barrido simulado: los 4 tonos deben aparecer como picos
    sim = SimuladorRTL()
    filas = capturar_barrido(sim, [(98.5, 0.5), (433.92, 0.5), (915.0, 0.5),
                                   (949.0, 0.5), (200.0, 0.5)], 40.0, 0, "sweep-test")
    sim.close()
    picos = {float(r["pico_freq_mhz"]) for r in filas}
    for tono in (98.5, 433.92, 915.0, 949.0):
        check(f"Tono {tono} MHz detectado",
              any(abs(p - tono) < 0.3 for p in picos))
    check("200 MHz sin tono (pico bajo)",
          float(filas[-1]["pico_db"]) < float(filas[0]["pico_db"]) - 10,
          f"pico 200 MHz = {filas[-1]['pico_db']} dB vs 98.5 = {filas[0]['pico_db']} dB")
    # CSV: guardar y releer
    guardar_filas(filas)
    leidas = [r for r in cargar() if r["sweep_id"] == "sweep-test"]
    check("CSV guarda y relee las filas", len(leidas) == len(filas),
          f"= {len(leidas)} filas")
    # GPS: parseo del JSON real de termux-location
    ub = parsear_ubicacion('{"latitude": 17.0732, "longitude": -96.7213, '
                           '"altitude": 1550.0, "accuracy": 12.0, '
                           '"provider": "gps", "bearing": 0.0, "speed": 0.0}')
    check("GPS: parsea JSON de termux-location",
          ub is not None and abs(ub["lat"] - 17.0732) < 1e-6
          and abs(ub["lon"] + 96.7213) < 1e-6
          and abs(ub["precision_m"] - 12.0) < 0.01,
          f"= {ub}")
    check("GPS: JSON sin posición devuelve None",
          parsear_ubicacion('{"provider": "gps"}') is None)
    check("GPS: texto roto devuelve None",
          parsear_ubicacion('no-json') is None)
    # GPS sin Termux:API (esta VM no lo tiene): debe avisar y seguir
    check("GPS: sin termux-location devuelve None sin romperse",
          obtener_ubicacion() is None)
    # Captura con GPS y sin Termux:API: filas con coordenadas vacías
    sim2 = SimuladorRTL()
    filas_gps = capturar_barrido(sim2, [(98.5, 0.5)], 40.0, 0, "sweep-gps",
                                 obtener_ubicacion())
    sim2.close()
    check("Captura --gps sin GPS: guarda la fila sin coordenadas",
          len(filas_gps) == 1 and filas_gps[0]["lat"] == ""
          and filas_gps[0]["lon"] == "")
    print("\n" + ("Autoprueba OK." if ok else "HAY FALLOS."))
    try:
        CSV_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    CSV_PATH = csv_real
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser(description="Registro de frecuencias del entorno con RTL-SDR.")
    p.add_argument("--host", default=HOST_DEF)
    p.add_argument("--port", type=int, default=PORT_DEF)
    p.add_argument("--gain", type=float, default=40.0)
    p.add_argument("--ppm", type=int, default=0, help="Corrección PPM (ver calibrar-ppm-rtl.py)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("capturar", help="un barrido y lo guarda en el registro")
    pc.add_argument("--perfil", default="rapido", choices=["rapido", "completo"])
    pc.add_argument("--start", type=float, default=None, help="Inicio MHz (anula perfil)")
    pc.add_argument("--stop", type=float, default=None, help="Fin MHz (anula perfil)")
    pc.add_argument("--step", type=float, default=0.5, help="Paso MHz (def. 0.5)")
    pc.add_argument("--simular", action="store_true", help="Espectro sintético, sin dongle")
    pc.add_argument("--gps", action="store_true",
                    help="Guarda la ubicación GPS del barrido (termux-location)")
    pc.set_defaults(func=cmd_capturar)

    pv = sub.add_parser("vigilar", help="repite capturas cada N minutos")
    pv.add_argument("--perfil", default="rapido", choices=["rapido", "completo"])
    pv.add_argument("--cada", type=float, default=5, help="Minutos entre capturas (def. 5)")
    pv.add_argument("--durante", type=float, default=60, help="Minutos totales (def. 60)")
    pv.add_argument("--start", type=float, default=None)
    pv.add_argument("--stop", type=float, default=None)
    pv.add_argument("--step", type=float, default=0.5)
    pv.add_argument("--simular", action="store_true")
    pv.add_argument("--gps", action="store_true",
                    help="Guarda la ubicación GPS de cada barrido")
    pv.set_defaults(func=cmd_vigilar)

    sub.add_parser("listar", help="muestra el registro").set_defaults(func=cmd_listar)
    pr = sub.add_parser("resumen", help="qué frecuencias hay, cuáles son nuevas")
    pr.add_argument("--out", default="", help="Guardar resumen en archivo")
    pr.set_defaults(func=cmd_resumen)
    sub.add_parser("probar", help="autoprueba sin dongle").set_defaults(func=cmd_probar)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

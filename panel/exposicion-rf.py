#!/usr/bin/env python3
"""
exposicion-rf.py — Medir exposición a RF ambiental con RTL-SDR RTL2832U (R828D)
en Termux. Solo recepción. Sin root: dongle -> app driver RTL-SDR -> rtl_tcp
127.0.0.1:1234 (igual que espectro-rtl.py).

Qué hace: barre las bandas que el R828D sí cubre (24-1766 MHz), integra la
potencia de cada banda y estima la densidad de potencia S (W/m2 y uW/m2)
con una antena supuesta, comparándola con el nivel de referencia ICNIRP 2020
para público en general. Guarda cada medición en exposicion-rf.csv.

LÍMITE HONESTO — léelo antes de citar un número:
  * El RTL-SDR NO está calibrado. La conversión a dBm se hace por
    calibración contra el piso de ruido térmico (kTB + figura de ruido
    supuesta de 3.5 dB del R828D). Eso da una ESTIMACIÓN de orden de
    magnitud (±3-5 dB típico), no una medición certificada.
  * La antena NO está calibrada: se supone un dipolo de media onda
    (2.15 dBi). La antenita telescópica del kit tiene ganancia y
    diagrama distintos y varía con la frecuencia.
  * Esto es un sondeo/exposición ambiental, NO una medición de
    conformidad. Para un dictamen hacen falta un exposímetro calibrado
    (p. ej. Wavecontrol SMP2/RFSelectiQ, Narda) con su certificado.
  * Bandas fuera del R828D (Wi-Fi 2.4/5 GHz, 1800/1900/2100/2600 MHz,
    5G 3.5 GHz) NO se miden: no aparecen en el resultado, no es que
    no haya señal ahí.

Modos:
  python3 exposicion-rf.py medir [--bandas FM,915,850] [--cal-db X] [--nf 3.5]
  python3 exposicion-rf.py vigilar [--cada 60] [--durante 10]
  python3 exposicion-rf.py listar
  python3 exposicion-rf.py bandas
  python3 exposicion-rf.py probar     # autoprueba de las cuentas, sin dongle

Requisitos: python3 + numpy (los instala instalador-rtl-sdr-termux.sh),
driver RTL-SDR corriendo en 127.0.0.1:1234 (ver sdr-termux.sh).
"""
import argparse
import csv
import math
import socket
import struct
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import numpy as np
except ImportError:
    print("Falta numpy: pkg install python numpy  (Termux)  o  pip install numpy")
    sys.exit(1)

BASE = Path(__file__).resolve().parent
CSV_PATH = BASE / "exposicion-rf.csv"
CAMPOS = ["fecha_hora", "banda", "fmin_mhz", "fmax_mhz", "potencia_dbm_est",
          "densidad_uw_m2_est", "limite_w_m2", "porc_limite",
          "sobre_ruido_db", "cal_offset_db", "nf_db", "ganancia_antena_dbi"]

HOST_DEF = "127.0.0.1"
PORT_DEF = 1234
SRATE = 2_400_000          # 2.4 MS/s
NFFT = 4096
RBW_HZ = SRATE / NFFT      # ~586 Hz por bin
PASO_MHZ = 2.0             # paso del barrido (span 2.4 MHz, sin solape)
C = 299_792_458.0
KTB_DBM_HZ = -174.0        # piso térmico a 290 K, dBm/Hz
NF_DEF_DB = 3.5            # figura de ruido supuesta del R828D
GANANCIA_DEF_DBI = 2.15    # dipolo de media onda

# (nombre, fmin MHz, fmax MHz). Solo bandas dentro de 24-1766 MHz.
BANDAS = [
    ("FM 88-108", 88.0, 108.0),
    ("TV VHF 174-216", 174.0, 216.0),
    ("TV UHF 470-698", 470.0, 698.0),
    ("ISM 433", 433.05, 434.79),
    ("ISM 868", 868.0, 868.6),
    ("ISM 915", 902.0, 928.0),
    ("LTE700 DL", 758.0, 803.0),
    ("GSM850 DL", 869.0, 894.0),
    ("GSM900 DL", 925.0, 960.0),
    ("DCS1800 UL*", 1710.0, 1766.0),
]
# * DCS1800: el enlace descendente (1805-1880) queda fuera del R828D;
#   solo se mide la parte baja del ascendente. Wi-Fi 2.4/5 GHz, 1900,
#   2100, 2600 MHz y 5G 3.5 GHz quedan fuera del dongle: no se miden.


def icnirp_limite_w_m2(f_mhz):
    """Nivel de referencia ICNIRP 2020, público en general, densidad de
    potencia incidente S: 10-400 MHz -> 2 W/m2; 400-2000 MHz -> f/200."""
    if f_mhz < 400.0:
        return 2.0
    return f_mhz / 200.0


def dbm_a_densidad_w_m2(dbm, f_mhz, ganancia_dbi=GANANCIA_DEF_DBI):
    """Densidad de potencia S a partir de la potencia recibida, suponiendo
    onda plana en campo lejano y antena de ganancia dada:
    S = P / Ae,  Ae = G * lambda^2 / (4*pi)."""
    p_w = 10 ** ((dbm - 30.0) / 10.0)
    lam = C / (f_mhz * 1e6)
    g_lin = 10 ** (ganancia_dbi / 10.0)
    ae = g_lin * lam * lam / (4.0 * math.pi)
    return p_w / ae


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


def iq_to_complex(raw):
    u8 = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
    if len(u8) % 2:
        u8 = u8[:-1]
    iq = u8.reshape(-1, 2)
    return (iq[:, 0] - 127.5) / 127.5 + 1j * (iq[:, 1] - 127.5) / 127.5


def fft_potencia_lineal(samples, srate=SRATE, nfft=NFFT):
    """FFT promediada en potencia LINEAL (no en dB) con ventana Hanning.
    Devuelve (freqs_mhz_relativas, potencia_lineal_por_bin) en unidades
    arbitrarias pero consistentes: la calibración por piso de ruido usa
    el mismo pipeline, así que el escalado se cancela en el offset."""
    n = len(samples)
    nchunks = max(1, n // nfft)
    win = np.hanning(nfft)
    norm = float(np.sum(win) ** 2)
    acc = np.zeros(nfft, dtype=np.float64)
    for c in range(nchunks):
        chunk = samples[c * nfft:(c + 1) * nfft] * win
        spec = np.fft.fftshift(np.fft.fft(chunk))
        acc += (np.abs(spec) ** 2) / norm
    acc /= nchunks
    freqs = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / srate)) / 1e6
    return freqs, acc


def medir_banda(rtl, nombre, fmin, fmax, gain, ppm, nf_db, cal_db_manual=None):
    """Barre una banda por pasos de 2 MHz, integra la potencia y estima
    dBm y densidad de potencia. Devuelve un dict con el resultado."""
    fcentro = (fmin + fmax) / 2.0
    total_lin = 0.0
    ruido_lin_por_bin = []
    n_bins = 0
    f = fmin + PASO_MHZ / 2.0
    pasos = 0
    while f <= fmax + 1e-9:
        rtl.tune(f, SRATE, gain, ppm)
        raw = rtl.read_samples(NFFT * 8)
        samples = iq_to_complex(raw)
        if len(samples) < NFFT:
            f += PASO_MHZ
            continue
        frel, plin = fft_potencia_lineal(samples)
        fabs = frel + f
        # Solo los bins dentro de +-1 MHz del centro del paso (sin solape)
        m_banda = (fabs >= fmin) & (fabs <= fmax) & (np.abs(frel) <= PASO_MHZ / 2.0)
        total_lin += float(np.sum(plin[m_banda]))
        n_bins += int(np.sum(m_banda))
        # Piso de ruido del paso: mediana de todos los bins del span
        ruido_lin_por_bin.append(float(np.median(plin)))
        pasos += 1
        f += PASO_MHZ

    if n_bins == 0 or not ruido_lin_por_bin:
        return None
    ruido_med = float(np.median(ruido_lin_por_bin))
    ruido_total = ruido_med * n_bins
    senal_lin = max(0.0, total_lin - ruido_total)

    # Calibración por piso de ruido: el ruido medido por bin debe valer
    # kTB + NF en dBm. El offset absorbe ganancia, escalado FFT y NF.
    ruido_db = 10 * math.log10(ruido_med) if ruido_med > 0 else -120.0
    ruido_teorico_dbm = KTB_DBM_HZ + 10 * math.log10(RBW_HZ) + nf_db
    offset = ruido_teorico_dbm - ruido_db
    if cal_db_manual is not None:
        offset = cal_db_manual

    if senal_lin <= 0:
        p_dbm = None
        sobre_ruido = 0.0
    else:
        p_dbm = 10 * math.log10(senal_lin) + offset
        sobre_ruido = 10 * math.log10(total_lin / ruido_total) if ruido_total > 0 else 0.0

    if p_dbm is None:
        s_w_m2 = 0.0
    else:
        s_w_m2 = dbm_a_densidad_w_m2(p_dbm, fcentro)
    limite = icnirp_limite_w_m2(fcentro)
    return {
        "banda": nombre, "fmin": fmin, "fmax": fmax, "fcentro": fcentro,
        "potencia_dbm": p_dbm, "densidad_w_m2": s_w_m2, "limite": limite,
        "porc": (s_w_m2 / limite * 100.0) if limite else 0.0,
        "sobre_ruido_db": sobre_ruido, "offset_db": offset,
        "pasos": pasos,
    }


def fila_csv(res, nf_db):
    return {
        "fecha_hora": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "banda": res["banda"], "fmin_mhz": res["fmin"], "fmax_mhz": res["fmax"],
        "potencia_dbm_est": "" if res["potencia_dbm"] is None else f"{res['potencia_dbm']:.1f}",
        "densidad_uw_m2_est": f"{res['densidad_w_m2'] * 1e6:.1f}",
        "limite_w_m2": f"{res['limite']:.2f}",
        "porc_limite": f"{res['porc']:.2f}",
        "sobre_ruido_db": f"{res['sobre_ruido_db']:.1f}",
        "cal_offset_db": f"{res['offset_db']:.1f}",
        "nf_db": nf_db, "ganancia_antena_dbi": GANANCIA_DEF_DBI,
    }


def guardar_filas(filas):
    nuevo = not CSV_PATH.exists()
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS)
        if nuevo:
            w.writeheader()
        w.writerows(filas)


def imprimir_tabla(resultados):
    print(f"\n{'Banda':<16} {'dBm est':>8} {'S uW/m2 est':>12} {'Límite':>8} {'% límite':>9}")
    print("-" * 60)
    total_s = 0.0
    for r in resultados:
        dbm = f"{r['potencia_dbm']:.1f}" if r["potencia_dbm"] is not None else "< ruido"
        s_uw = r["densidad_w_m2"] * 1e6
        total_s += r["densidad_w_m2"]
        print(f"{r['banda']:<16} {dbm:>8} {s_uw:>12.1f} "
              f"{r['limite']:>7.2f}W {r['porc']:>8.2f}%")
    print("-" * 60)
    print(f"TOTAL estimado (suma de bandas medidas): {total_s * 1e6:.1f} uW/m2 "
          f"= {total_s:.4f} W/m2")
    print("Estimación sin calibrar contra patrón: orden de magnitud (±3-5 dB).")
    print("Wi-Fi 2.4/5 GHz y 5G 3.5 GHz NO medidos: fuera del rango del R828D.")


def elegir_bandas(sel):
    if not sel:
        return BANDAS
    nombres = [s.strip().lower() for s in sel.split(",")]
    out = [b for b in BANDAS if any(n in b[0].lower() for n in nombres)]
    if not out:
        print(f"Ninguna banda coincide con: {sel}")
        print("Bandas: " + ", ".join(b[0] for b in BANDAS))
    return out


def cmd_medir(args):
    bandas = elegir_bandas(args.bandas)
    if not bandas:
        return 2
    rtl = RtlTcp(args.host, args.port)
    resultados, filas = [], []
    try:
        for nombre, fmin, fmax in bandas:
            print(f"  {nombre} {fmin}-{fmax} MHz...", flush=True)
            r = medir_banda(rtl, nombre, fmin, fmax, args.gain, args.ppm,
                            args.nf, args.cal_db)
            if r is None:
                print("    sin datos")
                continue
            resultados.append(r)
            filas.append(fila_csv(r, args.nf))
    except KeyboardInterrupt:
        print("\nMedición interrumpida, guardo lo que hay.")
    finally:
        rtl.close()
    if not resultados:
        print("Sin resultados.")
        return 1
    imprimir_tabla(resultados)
    guardar_filas(filas)
    print(f"\nGuardado en {CSV_PATH}")
    return 0


def cmd_vigilar(args):
    fin = time.time() + args.durante * 60
    n = 0
    while time.time() < fin:
        n += 1
        print(f"\n--- Medición {n} — {datetime.now().strftime('%H:%M:%S')} ---")
        args.bandas = args.bandas  # mismo subconjunto en cada vuelta
        rc = cmd_medir(args)
        if rc != 0:
            return rc
        restante = fin - time.time()
        if restante > 0:
            time.sleep(min(args.cada, restante))
    print(f"\nVigilancia terminada ({n} mediciones en {CSV_PATH}).")
    return 0


def cmd_listar(args):
    if not CSV_PATH.exists():
        print("Sin mediciones todavía. Corre: python3 exposicion-rf.py medir")
        return 0
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        filas = list(csv.DictReader(f))
    print(f"{len(filas)} filas en {CSV_PATH}\n")
    for r in filas[-30:]:
        print(f"{r['fecha_hora']} {r['banda']:<16} "
              f"{r['potencia_dbm_est'] or '<ruido':>7} dBm  "
              f"{r['densidad_uw_m2_est']:>9} uW/m2  {r['porc_limite']}% límite")
    return 0


def cmd_bandas(args):
    print("Bandas que mide el script (todas dentro de 24-1766 MHz del R828D):\n")
    for nombre, fmin, fmax in BANDAS:
        fc = (fmin + fmax) / 2
        print(f"  {nombre:<16} {fmin:7.1f}-{fmax:7.1f} MHz   "
              f"límite ICNIRP 2020: {icnirp_limite_w_m2(fc):.2f} W/m2")
    print("\nFuera de rango (NO se miden): Wi-Fi 2.4 y 5 GHz, DCS1800 DL, "
          "PCS1900, UMTS2100, LTE2600, 5G 3.5 GHz, NFC 13.56 MHz.")
    return 0


def cmd_probar(args):
    print("Autoprueba de las cuentas (sin dongle):\n")
    ok = True

    def check(nombre, cond, detalle=""):
        nonlocal ok
        print(f"  {'OK ' if cond else 'FALLO'}  {nombre} {detalle}")
        ok = ok and cond

    # ICNIRP 2020 público: <400 MHz -> 2 W/m2; 400-2000 -> f/200
    check("ICNIRP 100 MHz = 2 W/m2", icnirp_limite_w_m2(100) == 2.0)
    check("ICNIRP 900 MHz = 4.5 W/m2", abs(icnirp_limite_w_m2(900) - 4.5) < 1e-9)
    check("ICNIRP 1800 MHz = 9 W/m2", abs(icnirp_limite_w_m2(1800) - 9.0) < 1e-9)
    # -30 dBm a 900 MHz con dipolo 2.15 dBi: Ae ~ 0.0145 m2 -> S ~ 69 uW/m2
    s = dbm_a_densidad_w_m2(-30.0, 900.0)
    check("S(-30 dBm, 900 MHz) ~ 69 uW/m2", 50e-6 < s < 90e-6, f"= {s*1e6:.2f} uW/m2")
    # +10 dB de potencia -> 10x densidad
    s2 = dbm_a_densidad_w_m2(-20.0, 900.0)
    check("S escala 10x por cada 10 dB", abs(s2 / s - 10.0) < 0.01)
    # FFT lineal: un tono a media escala da pico claro sobre ruido
    rng = np.random.default_rng(0)
    t = np.arange(4096 * 8)
    ruido = (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t))) * 0.02
    tono = 0.5 * np.exp(2j * np.pi * 0.1 * t)
    frel, plin = fft_potencia_lineal((ruido + tono).astype(np.complex64))
    pico = float(np.max(plin))
    med = float(np.median(plin))
    check("FFT lineal: tono 20+ dB sobre mediana de ruido",
          10 * math.log10(pico / med) > 20,
          f"= {10 * math.log10(pico / med):.1f} dB")
    # Calibración por ruido: offset con piso medido
    ruido_db = 10 * math.log10(med)
    offset = (KTB_DBM_HZ + 10 * math.log10(RBW_HZ) + NF_DEF_DB) - ruido_db
    check("Offset de calibración en rango razonable (-80..+40 dB)",
          -80 < offset < 40, f"= {offset:.1f} dB")
    print("\n" + ("Cuentas OK." if ok else "HAY FALLOS en las cuentas."))
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser(description="Medir exposición a RF con RTL-SDR en Termux.")
    p.add_argument("--host", default=HOST_DEF)
    p.add_argument("--port", type=int, default=PORT_DEF)
    p.add_argument("--gain", type=float, default=40.0, help="Ganancia dB (def. 40)")
    p.add_argument("--ppm", type=int, default=0, help="Corrección PPM (ver calibrar-ppm-rtl.py)")
    p.add_argument("--nf", type=float, default=NF_DEF_DB, help="Figura de ruido supuesta dB (def. 3.5)")
    p.add_argument("--cal-db", type=float, default=None,
                   help="Offset manual de calibración dB (si lo tienes medido; si no, se usa el piso de ruido)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("medir", help="una medición de todas las bandas (o --bandas)")
    pm.add_argument("--bandas", default="", help="Subconjunto, ej. FM,915,850")
    pm.set_defaults(func=cmd_medir)

    pv = sub.add_parser("vigilar", help="repite la medición cada N segundos")
    pv.add_argument("--cada", type=float, default=60, help="Segundos entre mediciones (def. 60)")
    pv.add_argument("--durante", type=float, default=10, help="Minutos totales (def. 10)")
    pv.add_argument("--bandas", default="", help="Subconjunto, ej. FM,915,850")
    pv.set_defaults(func=cmd_vigilar)

    sub.add_parser("listar", help="muestra el registro").set_defaults(func=cmd_listar)
    sub.add_parser("bandas", help="lista bandas medidas y las que quedan fuera").set_defaults(func=cmd_bandas)
    sub.add_parser("probar", help="autoprueba de las cuentas, sin dongle").set_defaults(func=cmd_probar)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

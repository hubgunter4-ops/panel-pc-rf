#!/usr/bin/env python3
"""
elrs-crossfire-rtl.py — Analizar FPV ELRS / TBS Crossfire con RTL-SDR
Solo recepción pasiva. No decodifica el control, no transmite, no interfiere.

Qué son y qué se puede ver con el R828D (24-1766 MHz):
  ExpressLRS (ELRS) y TBS Crossfire usan LoRa en sub-GHz, con salto
  de frecuencia (FHSS). El salto cambia en cada paquete, con una
  secuencia pseudoaleatoria derivada del UID / binding phrase.
  Sin ese UID no se puede predecir el siguiente salto ni decodificar
  el paquete con el RTL-SDR solo; para decodificar haría falta un
  receptor LoRa (SX1276) o GNU Radio + gr-lora en PC, y el binding.

  Bandas (MX sigue el plan US en 915 MHz):
    433 MHz: 433.05-434.79 MHz — ELRS 433, Crossfire 433 (poco común)
    868 MHz: 863-870 MHz      — ELRS 868 / Crossfire 868 (plan EU)
    915 MHz: 902-928 MHz      — ELRS 915 / Crossfire 915 (plan US/MX, el más probable aquí)

  Packet rates y su intervalo entre paquetes (eso es lo que este script mide):
    25 Hz  -> 40.0 ms    50 Hz  -> 20.0 ms
    100 Hz -> 10.0 ms    150 Hz ->  6.7 ms
    250 Hz ->  4.0 ms    500 Hz ->  2.0 ms (FLRC, no LoRa puro)
  Duración típica de una ráfaga LoRa: ~1-4 ms según rate y SF.
  Ancho LoRa ELRS/Crossfire: ~125-500 kHz, se ve como un rectángulo
  estrecho en el espectro, no como un tono fino.

  Qué detecta este script:
    - Ráfagas por envolvente de potencia (tiempo), no solo por FFT.
    - Intervalo entre ráfagas -> estima el packet rate.
    - Frecuencia pico de cada ráfaga -> muestra si salta (FHSS) o es fijo.
    - Telemetría de vuelta: ráfagas más débiles / menos frecuentes en
      la misma banda, del receptor al TX.

Uso (Termux, driver rtl_tcp en 127.0.0.1:1234):
  python3 elrs-crossfire-rtl.py sweep --band 915
      Barrido fino 902-928 MHz, paso 0.2 MHz.
  python3 elrs-crossfire-rtl.py watch --freq 915 --seconds 30
      Vigila 915 MHz 30 s, lista cada ráfaga con su intervalo y salto.
  python3 elrs-crossfire-rtl.py watch --freq 868 --seconds 30
  python3 elrs-crossfire-rtl.py file captura.cu8 --freq 915
      Analiza ráfagas en una captura .cu8 ya guardada.

Requisitos: python3 + numpy.
"""
import argparse
import csv
import datetime
import os
import socket
import struct
import sys
import time

try:
    import numpy as np
except ImportError:
    print("Falta numpy: pkg install python numpy")
    sys.exit(1)

SRATE = 2400000
HOST_DEF = "127.0.0.1"
PORT_DEF = 1234
# 1 ms por trozo a 2.4 MS/s
CHUNK = 2400

BANDS = {
    "433": (433.05, 434.79, "ELRS 433 / Crossfire 433"),
    "868": (863.0, 870.0, "ELRS 868 / Crossfire 868 (EU)"),
    "915": (902.0, 928.0, "ELRS 915 / Crossfire 915 (US/MX)"),
}

RATES = [
    (40.0, "25 Hz"), (20.0, "50 Hz"), (10.0, "100 Hz"),
    (6.7, "150 Hz"), (4.0, "250 Hz"), (2.0, "500 Hz"),
]


def guess_rate(interval_ms):
    """Intervalo medido -> packet rate más cercano."""
    if interval_ms is None:
        return "-"
    best = min(RATES, key=lambda r: abs(r[0] - interval_ms))
    if abs(best[0] - interval_ms) <= max(1.0, best[0] * 0.25):
        return best[1]
    return f"~{1000.0/interval_ms:.0f} Hz (no estándar)"


def iq_to_complex(raw):
    u8 = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
    if len(u8) % 2:
        u8 = u8[:-1]
    iq = u8.reshape(-1, 2)
    return (iq[:, 0] - 127.5) / 127.5 + 1j * (iq[:, 1] - 127.5) / 127.5


def analyse_bursts(samples, center_mhz, thresh_db=10.0):
    """
    Detecta ráfagas por envolvente: potencia media por trozo de 1 ms.
    Devuelve lista de dicts: start_ms, dur_ms, peak_freq_mhz, peak_db, interval_ms.
    """
    n_chunks = len(samples) // CHUNK
    if n_chunks < 3:
        return [], 0.0
    # Potencia por trozo (dB relativa)
    powers = np.empty(n_chunks)
    for i in range(n_chunks):
        c = samples[i * CHUNK:(i + 1) * CHUNK]
        powers[i] = 20 * np.log10(float(np.mean(np.abs(c))) + 1e-9)
    med = float(np.median(powers))
    thr = med + thresh_db
    above = powers > thr

    bursts = []
    i = 0
    while i < n_chunks:
        if not above[i]:
            i += 1
            continue
        j = i
        while j < n_chunks and above[j]:
            j += 1
        # Ráfaga de i..j-1 (en ms, porque cada trozo es 1 ms)
        start = i
        dur = j - i
        # Frecuencia pico con FFT del trozo central de la ráfaga
        mid = (i + j // 2) if False else i + dur // 2
        seg = samples[mid * CHUNK:(mid + 1) * CHUNK]
        peak_f = center_mhz
        peak_db = float(powers[mid])
        if len(seg) >= 1024:
            win = np.hanning(len(seg))
            spec = np.fft.fftshift(np.fft.fft(seg * win))
            mag = 20 * np.log10(np.abs(spec) + 1e-9)
            freqs = np.fft.fftshift(np.fft.fftfreq(len(seg), d=1.0 / SRATE)) / 1e6 + center_mhz
            k = int(np.argmax(mag))
            peak_f = float(freqs[k])
            peak_db = float(mag[k])
        bursts.append({
            "start_ms": float(start),
            "dur_ms": float(dur),
            "peak_freq": peak_f,
            "peak_db": peak_db,
        })
        i = j
    # Intervalos entre inicios de ráfaga
    for k in range(1, len(bursts)):
        bursts[k]["interval_ms"] = bursts[k]["start_ms"] - bursts[k - 1]["start_ms"]
    if bursts:
        bursts[0]["interval_ms"] = None
    return bursts, med


def print_bursts(bursts, med_db):
    if not bursts:
        print("Sin ráfagas por encima del umbral (mediana + 10 dB).")
        print("Eso es normal si el TX no está transmitiendo, está en 2.4 GHz,")
        print("o está fuera de alcance / con poca potencia.")
        return
    print(f"Ráfagas detectadas: {len(bursts)}  (mediana de envolvente {med_db:.1f} dB)")
    print("  #   inicio  dur   intervalo  rate est.   pico freq    pico")
    for idx, b in enumerate(bursts, 1):
        iv = b.get("interval_ms")
        iv_s = f"{iv:6.1f} ms" if iv is not None else "     -"
        rate = guess_rate(iv) if iv is not None else "-"
        print(f"  {idx:3d}  {b['start_ms']:6.0f} ms  {b['dur_ms']:4.0f} ms  {iv_s}  "
              f"{rate:>12s}  {b['peak_freq']:9.3f} MHz  {b['peak_db']:6.1f} dB")
    # Resumen FHSS
    freqs = [b["peak_freq"] for b in bursts]
    if len(set(round(f, 2) for f in freqs)) > 1:
        print(f"\nFHSS: SÍ, salta de frecuencia ({min(freqs):.2f} - {max(freqs):.2f} MHz "
              f"en {len(bursts)} ráfagas). Típico ELRS/Crossfire.")
    else:
        print("\nFHSS: no se ve salto, frecuencia fija. Puede ser telemetría fija,")
        print("un solo canal, o que la captura es demasiado corta para ver el salto.")
    ivs = [b["interval_ms"] for b in bursts[1:] if b.get("interval_ms")]
    if ivs:
        print(f"Intervalo medio entre ráfagas: {float(np.mean(ivs)):.1f} ms "
              f"-> rate estimado {guess_rate(float(np.mean(ivs)))}")
        print("Si el intervalo es estable (±25%), es el packet rate del enlace.")
        print("Si varía mucho, puede haber telemetría intercalada o paquetes perdidos.")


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
                raise ConnectionError("rtl_tcp cerró la conexión")
            hdr += d

    def cmd(self, code, value):
        self.sock.sendall(struct.pack(">BI", code, value))

    def set_ppm(self, ppm):
        # 0x05 = corrección de frecuencia (rtlsdr_set_freq_correction).
        # El ppm puede ser negativo: empaquetado con signo (">Bi").
        # Ver calibrar-ppm-rtl.py para medir el valor de tu dongle.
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


def cmd_sweep(args):
    if args.band not in BANDS:
        print(f"Banda: {', '.join(BANDS)}")
        return 2
    lo, hi, desc = BANDS[args.band]
    print(f"Barrido {args.band}: {lo}-{hi} MHz — {desc}")
    print("Paso 0.2 MHz (el span de 2.4 MS/s cubre ±1.2 MHz, se solapa).")
    rtl = RtlTcp(args.host, args.port)
    rows = []
    try:
        freq = lo
        while freq <= hi + 1e-9:
            rtl.tune(freq, SRATE, args.gain, args.ppm)
            raw = rtl.read_samples(4096 * 4)
            samples = iq_to_complex(raw)
            p = float(np.mean(20 * np.log10(np.abs(samples) + 1e-9)))
            rows.append((freq, p))
            freq += args.step
    except KeyboardInterrupt:
        print("\nInterrumpido, guardo lo que hay.")
    finally:
        rtl.close()
    if not rows:
        return 1
    powers = np.array([r[1] for r in rows])
    med = float(np.median(powers))
    print(f"Mediana: {med:.1f} dB")
    for freq, p in rows:
        if p > med + 12:
            print(f"  {freq:8.2f} MHz  {p:6.1f} dB  (+{p-med:.1f})  <-- candidato")
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["freq_mhz", "power_db"])
            for freq, p in rows:
                w.writerow([f"{freq:.4f}", f"{p:.2f}"])
        print(f"CSV: {args.out}")
    print("\nSi ves varios picos repartidos por toda la banda, es FHSS saltando.")
    print("El siguiente paso es watch en el centro de la banda para medir el rate.")
    return 0


def cmd_watch(args):
    if not (24.0 <= args.freq <= 1766.0):
        print("Fuera de rango del R828D (24-1766 MHz).")
        return 2
    rtl = RtlTcp(args.host, args.port)
    print(f"Vigilando {args.freq} MHz durante {args.seconds} s — ELRS/Crossfire.")
    print("Cada ráfaga es un paquete. El intervalo entre ráfagas es el packet rate.")
    print("Ctrl+C para salir.\n")
    t_end = time.time() + args.seconds
    total_bursts = 0
    all_intervals = []
    try:
        rtl.tune(args.freq, SRATE, args.gain, args.ppm)
        while time.time() < t_end:
            # Ventana de 1 segundo para analizar ráfagas
            raw = rtl.read_samples(SRATE)  # 2.4M muestras = 1 s
            if len(raw) < 4800:
                print("Sin datos de rtl_tcp.")
                break
            samples = iq_to_complex(raw)
            bursts, med = analyse_bursts(samples, args.freq)
            if bursts:
                total_bursts += len(bursts)
                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] "
                      f"{len(bursts)} ráfagas en 1 s, mediana {med:.1f} dB")
                print_bursts(bursts, med)
                ivs = [b["interval_ms"] for b in bursts[1:] if b.get("interval_ms")]
                all_intervals.extend(ivs)
                # Guardar la ventana con ráfagas
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                fname = f"elrs-{args.freq:.0f}MHz-{stamp}.cu8"
                with open(fname, "wb") as f:
                    f.write(raw)
                print(f"  Guardado: {fname}\n")
            else:
                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] silencio "
                      f"(mediana {med:.1f} dB)", flush=True)
    except KeyboardInterrupt:
        print("\nParado por el usuario.")
    finally:
        rtl.close()
    print(f"\nTotal ráfagas: {total_bursts}")
    if all_intervals:
        print(f"Intervalo medio: {float(np.mean(all_intervals)):.1f} ms "
              f"-> {guess_rate(float(np.mean(all_intervals)))}")
    return 0


def cmd_file(args):
    if not os.path.isfile(args.path):
        print(f"No existe: {args.path}")
        return 2
    raw = open(args.path, "rb").read()
    samples = iq_to_complex(raw)
    dur_s = len(samples) / SRATE
    print(f"Archivo: {args.path} — {len(samples)} muestras, {dur_s:.2f} s, centro {args.freq} MHz")
    bursts, med = analyse_bursts(samples, args.freq)
    print_bursts(bursts, med)
    return 0


def main():
    p = argparse.ArgumentParser(description="ELRS / Crossfire con RTL-SDR (solo recepción)")
    p.add_argument("--host", default=HOST_DEF)
    p.add_argument("--port", type=int, default=PORT_DEF)
    sub = p.add_subparsers(dest="mode", required=True)

    ps = sub.add_parser("sweep", help="Barrido fino de una banda ELRS/Crossfire")
    ps.add_argument("--band", default="915", help="433, 868 o 915 (def. 915)")
    ps.add_argument("--step", type=float, default=0.2)
    ps.add_argument("--gain", type=float, default=40.0)
    ps.add_argument("--ppm", type=int, default=0,
                       help="Corrección PPM del dongle, ej. --ppm $(cat ppm.txt) (def. 0; ver calibrar-ppm-rtl.py)")
    ps.add_argument("--out", default="elrs-barrido.csv")
    ps.set_defaults(func=cmd_sweep)

    pw = sub.add_parser("watch", help="Vigilar una frecuencia y medir ráfagas/rate")
    pw.add_argument("--freq", type=float, required=True)
    pw.add_argument("--seconds", type=int, default=30)
    pw.add_argument("--gain", type=float, default=40.0)
    pw.add_argument("--ppm", type=int, default=0,
                       help="Corrección PPM del dongle, ej. --ppm $(cat ppm.txt) (def. 0; ver calibrar-ppm-rtl.py)")
    pw.set_defaults(func=cmd_watch)

    pf = sub.add_parser("file", help="Analizar ráfagas en una captura .cu8")
    pf.add_argument("path")
    pf.add_argument("--freq", type=float, required=True)
    pf.set_defaults(func=cmd_file)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

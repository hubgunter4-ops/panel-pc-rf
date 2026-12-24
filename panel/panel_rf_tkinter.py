#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Panel RF Tkinter — 433 / 868 / 915 MHz y HF 3-30 MHz (SSB / CW / FT8)
Para el dongle RTL2832/R828D de Manuel (HP 205, Ubuntu). Solo recepción.

Uso:
    python3 panel_rf.py              abre el panel
    python3 panel_rf.py --media      abre directo en la pestaña NiceMCU Media OS
    python3 panel_rf.py --self-test  prueba la lógica sin abrir ventana

Si falta Tkinter en Ubuntu:  sudo apt install python3-tk
Sin dependencias externas: solo biblioteca estándar.
"""

import csv
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # permite --self-test aunque falte python3-tk
    tk = None
    ttk = None
    filedialog = None
    messagebox = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import nicemcu_media
except ImportError:
    nicemcu_media = None

# ----------------------------------------------------------------------------
# Datos y lógica (probable sin GUI)
# ----------------------------------------------------------------------------

C = 299_792_458.0  # velocidad de la luz, m/s

# Ganancias discretas reales del sintonizador R828D/R820T (dB)
VALID_GAINS = [0.0, 0.9, 1.4, 2.7, 3.7, 7.7, 8.7, 12.5, 14.4, 15.7, 16.6,
               19.7, 20.7, 22.9, 25.4, 28.0, 29.7, 32.8, 33.8, 36.4, 37.2,
               38.6, 40.2, 42.1, 43.4, 43.9, 44.5, 48.0, 49.6]

MODES = {
    # modo: (filtro Hz, modo rtl_fm, sample rtl_fm, nota corta)
    "AM":        (10_000, "am",   24_000, "Banda aérea y onda corta tradicional"),
    "NFM":       (12_500, "fm",   24_000, "Canales estrechos de voz/datos VHF/UHF"),
    "WFM":       (180_000, "wbfm", 200_000, "FM comercial (88-108 MHz)"),
    "USB":       (2_700,  "usb",  48_000, "SSB banda lateral superior (≥10 MHz)"),
    "LSB":       (2_700,  "lsb",  48_000, "SSB banda lateral inferior (<10 MHz)"),
    "CW":        (500,    "usb",  48_000, "Telegrafía: filtro estrecho, tono ~700 Hz"),
    "FT8 (USB)": (3_000,  "usb",  48_000, "FT8 siempre en USB, audio a WSJT-X"),
}

# (etiqueta, MHz, modo, grupo, nota)
PRESETS = [
    ("433.920  Sensores ISM",      433.920, "AM",        "ISM",  "ASK/OOK: mandos, sensores, TPMS. rtl_433 decodifica muchos."),
    ("434.000  ISM / LoRa 433",    434.000, "NFM",       "ISM",  "Ráfagas FSK/LoRa; NFM solo las detecta, no decodifica LoRa."),
    ("868.100  LoRa EU868",        868.100, "NFM",       "ISM",  "Canal LoRaWAN EU868. En México la región habitual es 915."),
    ("868.300  LoRa EU868",        868.300, "NFM",       "ISM",  "Canal LoRaWAN EU868 (868.1 / 868.3 / 868.5)."),
    ("915.000  LoRa MX/US",        915.000, "NFM",       "ISM",  "902-928 MHz: LoRa/Meshtastic/ELRS en México. Chirp CSS."),
    ("121.500  Banda aérea",       121.500, "AM",        "AM",   "Frecuencia de guardia aérea. Solo escucha."),
    ("98.500   FM comercial",      98.500,  "WFM",       "AM",   "Ejemplo WFM: baja la ganancia, satura fácil."),
    ("3.573    FT8 80 m",          3.573,   "FT8 (USB)", "FT8",  "FT8 80 m, USB."),
    ("7.074    FT8 40 m",          7.074,   "FT8 (USB)", "FT8",  "FT8 40 m, USB. La más activa de noche."),
    ("10.136   FT8 30 m",          10.136,  "FT8 (USB)", "FT8",  "FT8 30 m, USB."),
    ("14.074   FT8 20 m",          14.074,  "FT8 (USB)", "FT8",  "FT8 20 m, USB. La más activa de día."),
    ("18.100   FT8 17 m",          18.100,  "FT8 (USB)", "FT8",  "FT8 17 m, USB."),
    ("21.074   FT8 15 m",          21.074,  "FT8 (USB)", "FT8",  "FT8 15 m, USB."),
    ("24.915   FT8 12 m",          24.915,  "FT8 (USB)", "FT8",  "FT8 12 m, USB."),
    ("28.074   FT8 10 m",          28.074,  "FT8 (USB)", "FT8",  "FT8 10 m, USB. Cerca del límite del R828D."),
    ("3.850    SSB 80 m",          3.850,   "LSB",       "HF",   "Voz 80 m en LSB."),
    ("7.185    SSB 40 m",          7.185,   "LSB",       "HF",   "Voz 40 m en LSB."),
    ("14.225   SSB 20 m",          14.225,  "USB",       "HF",   "Voz 20 m en USB."),
    ("21.285   SSB 15 m",          21.285,  "USB",       "HF",   "Voz 15 m en USB."),
    ("28.400   SSB 10 m",          28.400,  "USB",       "HF",   "Voz 10 m en USB."),
    ("7.030    CW 40 m",           7.030,   "CW",        "HF",   "CW 40 m, filtro 500 Hz."),
    ("14.030   CW 20 m",           14.030,  "CW",        "HF",   "CW 20 m, filtro 500 Hz."),
    ("9.500    Onda corta AM",     9.500,   "AM",        "HF",   "Radiodifusión onda corta en AM."),
]

GROUP_COLORS = {"ISM": "#19e3c2", "FT8": "#b78cff", "HF": "#ffb347", "AM": "#4db8ff"}
ENVIRONMENTS = ["Fuerte (FM/celular cerca)", "Urbano normal", "Rural / señal débil"]


def nearest_gain(gain):
    """Ajusta a la ganancia discreta real más cercana del R828D."""
    return min(VALID_GAINS, key=lambda g: abs(g - float(gain)))


def antenna(freq_mhz):
    """Longitud de onda y medidas de antena en metros."""
    lam = C / (freq_mhz * 1e6)
    return lam, lam / 4.0, lam / 2.0  # λ, λ/4, dipolo λ/2 total


def fmt_len(meters):
    if meters >= 1.0:
        return f"{meters:.2f} m"
    return f"{meters * 100:.1f} cm"


def fmt_mhz(freq_mhz):
    return f"{freq_mhz:.6f}".rstrip("0").rstrip(".") + " MHz"


def suggested_gain(freq_mhz, mode, env):
    """(inicio, mínimo, máximo) en dB según entorno y banda."""
    if env.startswith("Fuerte"):
        lo, hi, start = 7.7, 25.4, 20.7
    elif env.startswith("Rural"):
        lo, hi, start = 36.4, 49.6, 43.9
    else:
        lo, hi, start = 22.9, 38.6, 32.8
    if mode == "WFM":  # la FM comercial entra fortísima
        lo, hi, start = 0.0, 22.9, min(start, 14.4)
    if freq_mhz < 30:  # HF: el ruido manda, menos ganancia de la que crees
        hi = min(hi, 40.2)
        start = min(start, 33.8)
    return nearest_gain(start), nearest_gain(lo), nearest_gain(hi)


def warnings(freq_mhz, mode, gain, env, offset_mhz):
    out = []
    if freq_mhz < 24 and offset_mhz == 0:
        out.append("⚠ HF FUERA DE RANGO: tu R828D sintoniza ~24-1766 MHz. "
                   "Para 3-24 MHz necesitas upconverter (elige offset 100/125) "
                   "o muestreo directo con el dongle modificado (rama Q).")
    if freq_mhz < 30 and offset_mhz > 0:
        out.append(f"Upconverter +{offset_mhz:.0f} MHz: el dongle sintoniza "
                   f"{fmt_mhz(freq_mhz + offset_mhz)}; en GQRX pon LNB LO = "
                   f"-{offset_mhz * 1e6:.0f} para ver la frecuencia real.")
    if 863 <= freq_mhz <= 870:
        out.append("868 MHz es la banda ISM europea (EU868). En México la "
                   "región ISM/LoRa habitual es 902-928 MHz (915). "
                   "Aquí sirve para recibir/analizar, no asumas canales locales.")
    if 902 <= freq_mhz <= 928 or 863 <= freq_mhz <= 870:
        out.append("LoRa es chirp CSS: en NFM solo ves/oyes las ráfagas. "
                   "Para decodificar: SDRangel o gr-lora, no rtl_fm.")
    if 433.05 <= freq_mhz <= 434.79:
        out.append("433 MHz: la mayoría es ASK/OOK (sensores, mandos). "
                   "AM muestra la envolvente; rtl_433 decodifica muchos protocolos.")
    if mode == "FT8 (USB)":
        out.append("FT8: USB, filtro 3 kHz, ganancia fija (AGC apagado) y "
                   "reloj de la PC sincronizado (NTP); el audio va a WSJT-X.")
    if mode == "CW":
        out.append("CW: filtro 300-500 Hz y sintoniza 700 Hz por debajo de la "
                   "portadora para oír el tono a ~700 Hz.")
    if freq_mhz < 30 and mode in ("USB", "LSB"):
        rule = "LSB" if freq_mhz < 10 else "USB"
        if mode != rule:
            out.append(f"Convención radioaficionada: {'<10 MHz LSB' if freq_mhz < 10 else '≥10 MHz USB'}; "
                       f"estás en {mode}, la voz sonará invertida.")
    if gain > 42 and env.startswith("Fuerte"):
        out.append("⚠ Ganancia muy alta con señales fuertes cerca: saturación "
                   "y señales fantasma. Baja hasta que el piso de ruido deje de subir.")
    if gain < 15 and env.startswith("Rural"):
        out.append("Ganancia baja para señal débil: sube por pasos mirando el piso de ruido.")
    return out


def build_commands(freq_mhz, mode, gain, ppm, offset_mhz):
    """Comandos listos para pegar en la terminal de la HP 205."""
    gain = nearest_gain(gain)
    _, rtl_mode, sample, _ = MODES[mode]
    tuned = freq_mhz + (offset_mhz if freq_mhz < 30 else 0)
    if mode == "CW":
        tuned -= 0.0007  # tono de 700 Hz en USB
    cmds = {}
    prefix = ""
    if freq_mhz < 24 and offset_mhz == 0:
        prefix = "# ⚠ Sin upconverter/direct sampling esto NO sintoniza en tu R828D\n"
    cmds["rtl_fm"] = (
        f"{prefix}rtl_fm -f {tuned:.6f}M -M {rtl_mode} -s {sample} "
        f"-g {gain:.1f} -p {ppm:.0f} | play -r 48000 -t raw -e s -b 16 -c 1 -V1 -"
    )
    if 300 <= freq_mhz <= 1000:
        cmds["rtl_433"] = f"rtl_433 -f {freq_mhz:.3f}M -g {gain:.1f} -p {ppm:.0f} -s 250k"
    half = 1.0 if freq_mhz >= 100 else 0.05
    bin_khz = 10 if freq_mhz >= 100 else 1
    cmds["rtl_power"] = (
        f"rtl_power -f {freq_mhz - half:.3f}M:{freq_mhz + half:.3f}M:{bin_khz}k "
        f"-g {gain:.1f} -p {ppm:.0f} -i 1 -e 60 barrido.csv"
    )
    filt = MODES[mode][0]
    lnb = f"-{offset_mhz * 1e6:.0f}" if (freq_mhz < 30 and offset_mhz) else "0"
    cmds["GQRX"] = (
        f"GQRX → Device rtl=0 · Input rate 2400000 · LNB LO {lnb} · "
        f"Freq. correction {ppm:.0f} ppm · AGC apagado · Ganancia {gain:.1f} dB · "
        f"Modo {mode} · Filtro {filt / 1000:g} kHz · Frecuencia {fmt_mhz(freq_mhz)}"
    )
    return cmds


def parse_protocols(text):
    """'19, 44' -> [19, 44] (solo esos); '-8, -19' -> deshabilita esos.
    El primer -R manda: positivo = solo los listados, negativo = todos menos esos."""
    out = []
    for part in str(text or "").replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            raise ValueError(f"Protocolo no válido: {part!r} (usa números, ej. 19 o -8)")
    return out


def parse_value_list(text):
    """'123, 999' -> ['123', '999']; acepta coma, punto y coma o espacios."""
    if isinstance(text, (list, tuple)):
        return [str(v).strip() for v in text if str(v).strip()]
    return [p for p in str(text or "").replace(";", ",").replace(" ", ",").split(",") if p]


def _jq_list_condition(field, values, var):
    """Lista robusta: da igual si el JSON trae 1 o "1", y si el campo falta
    (.field // "") no hay coincidencia falsa. Equivale a IN(.field; ...)
    cuando todos los valores son números."""
    quoted = ", ".join('"' + v.replace('"', '\\"') + '"' for v in values)
    return f'((.{field} // "") | tostring as ${var} | [{quoted}] | index(${var}) != null)'


def filter_match(event, model="", sensor_id="", channel=""):
    """¿El evento JSON es de alguna de las unidades buscadas?
    sensor_id/channel aceptan listas: '123,999' / '1,2'."""
    if model and str(model).lower() not in str(event.get("model", "")).lower():
        return False
    ids = parse_value_list(sensor_id)
    if ids and str(event.get("id", "")) not in ids:
        return False
    channels = parse_value_list(channel)
    if channels and str(event.get("channel", "")) not in channels:
        return False
    return True


def build_rtl433_filter(freq_mhz, gain, ppm, protocols_text="", model="",
                        sensor_id="", channel="", broker="localhost:1883", seconds=60):
    """Automatiza el aislamiento de un sensor: descubrimiento + filtro por
    protocolo (-R), modelo, id y channel, para jq / Python / MQTT / HA."""
    gain = nearest_gain(gain)
    protocols = parse_protocols(protocols_text)
    r_flags = "".join(f" -R {p}" for p in protocols)
    base = f"rtl_433 -f {freq_mhz:.3f}M -g {gain:.1f} -p {ppm:.0f} -s 250k{r_flags}"

    ids = parse_value_list(sensor_id)        # varios IDs: "12345,67890"
    channels = parse_value_list(channel)     # varios canales: "1,2"
    conditions = []
    if str(model).strip():
        safe = str(model).strip().replace('"', '\\"')
        conditions.append(f'(.model // "" | test("{safe}"; "i"))')
    if channels:
        conditions.append(_jq_list_condition("channel", channels, "ch"))
    if ids:
        conditions.append(_jq_list_condition("id", ids, "id"))
    jq_expr = "select(" + " and ".join(conditions) + ")" if conditions else "."

    py_cond = (f"filter_match(d, model={str(model).strip()!r}, "
               f"sensor_id={ids!r}, channel={channels!r})")
    ha_conditions = []
    if str(model).strip():
        ha_conditions.append(f"'{str(model).strip().lower()}' in "
                             "(trigger.payload_json.model | default('') | lower)")
    if ids:
        ha_conditions.append(f"trigger.payload_json.id | string in {ids!r}")
    if channels:
        ha_conditions.append(f"trigger.payload_json.channel | string in {channels!r}")
    ha_expr = " and ".join(ha_conditions) or "true"

    return {
        "protocolos": "rtl_433 -R help | grep -i <nombre>   # busca el número de tu modelo",
        "descubrimiento": (f"timeout {seconds} {base} -F json -M time:iso "
                           f"| tee captura_rtl433.jsonl"),
        "resumen": ("jq -r '[.model, .id, .channel] | @tsv' captura_rtl433.jsonl "
                    "| sort | uniq -c | sort -nr   # quién transmite y cuánto"),
        "jq": f"{base} -F json -M time:iso | jq -c '{jq_expr}'",
        "python": (f"{base} -F json -M time:iso | python3 -c \""
                   "import sys, json; "
                   f"model={str(model).strip()!r}; ids={ids!r}; chs={channels!r}; "
                   "[print(l, end='') for l in sys.stdin if "
                   "(lambda d: (not model or model.lower() in str(d.get('model','')).lower()) "
                   "and (not ids or str(d.get('id','')) in ids) "
                   "and (not chs or str(d.get('channel','')) in chs))(json.loads(l))]\""),
        "mqtt": (f"{base} -M protocol -F \"mqtt://{broker},retain=0,"
                 "base=rtl_433,events=rtl_433/events,"
                 "devices=rtl_433/devices[/model][/channel][/id]\""),
        "home_assistant": (
            "# Automatización HA: escucha rtl_433/events y actúa solo con tu unidad\n"
            "trigger:\n"
            "  - platform: mqtt\n"
            "    topic: rtl_433/events\n"
            "condition:\n"
            "  - condition: template\n"
            f"    value_template: \"{{{{ {ha_expr} }}}}\"\n"
            "action:\n"
            "  - service: persistent_notification.create\n"
            "    data:\n"
            "      title: Sensor RF\n"
            "      message: \"{{ trigger.payload }}\""),
        "_py_cond": py_cond,
    }


def noise_floor_stats(values):
    """Piso de ruido de una lista de bins dB: mediana (robusta), media y pico."""
    vals = sorted(float(v) for v in values)
    if not vals:
        raise ValueError("sin valores")
    mid = len(vals) // 2
    median = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
    return {"mediana": median, "media": sum(vals) / len(vals),
            "pico": vals[-1], "snr_pico": vals[-1] - median, "bins": len(vals)}


def build_calibration(freq_mhz, gain, ppm, env):
    """Calibración de ganancia y piso de ruido para rtl_power / rtl_433.
    AGC fuera: ganancia manual moderada, sin saturar con FM/celular cerca."""
    gain = nearest_gain(gain)
    start, _lo, _hi = suggested_gain(freq_mhz, "NFM", env)
    g_low = nearest_gain(max(0.0, start - 7))
    g_high = nearest_gain(min(49.6, start + 7))
    half = 0.15 if freq_mhz >= 100 else 0.05
    bin_khz = 10 if freq_mhz >= 100 else 1
    sweep = f"{freq_mhz - half:.3f}M:{freq_mhz + half:.3f}M:{bin_khz}k"
    analyzer = (
        "python3 -c \"import csv,sys,statistics; "
        "v=[float(x) for r in csv.reader(open(sys.argv[1])) for x in r[6:] if x.strip()]; "
        "m=statistics.median(v); "
        "print(f'bins={len(v)} piso(mediana)={m:.1f} dB media={sum(v)/len(v):.1f} dB "
        "pico={max(v):.1f} dB SNR_pico={max(v)-m:.1f} dB')\"")
    return {
        "ganancias": "rtl_433 -g 999 -T 1   # librtlsdr lista los pasos reales de tu sintonizador",
        "prueba_baja": f"rtl_power -f {sweep} -g {g_low:.1f} -p {ppm:.0f} -1 prueba_g{g_low:.0f}.csv",
        "prueba_alta": f"rtl_power -f {sweep} -g {g_high:.1f} -p {ppm:.0f} -1 prueba_g{g_high:.0f}.csv",
        "analizar_baja": f"{analyzer} prueba_g{g_low:.0f}.csv",
        "analizar_alta": f"{analyzer} prueba_g{g_high:.0f}.csv",
        "fina": (f"rtl_power -f {sweep} -g {gain:.1f} -p {ppm:.0f} "
                 f"-i 10 -c 20% -e 60 piso_ruido.csv   # integración + recorte de bordes"),
        "nivel_433": (f"rtl_433 -f {freq_mhz:.3f}M -g {gain:.1f} -p {ppm:.0f} -s 250k "
                      "-M level -F json | jq -c '{model,id,channel,rssi,snr,noise}'"),
        "_g_low": g_low, "_g_high": g_high,
    }


def calibration_advice(gain, env, noise=None, peak=None, ghosts=False, lost=False):
    """Siguiente ganancia según síntomas y SNR medido."""
    gain = nearest_gain(gain)
    if ghosts:
        nxt = nearest_gain(max(0.0, gain - 10))
        return (f"SATURACIÓN: baja de {gain:.1f} a ~{nxt:.1f} dB y repite la prueba. "
                "Si las fantasmas desaparecen y la señal real se queda, ese es tu punto.")
    if lost:
        idx = VALID_GAINS.index(gain)
        nxt = VALID_GAINS[min(idx + 2, len(VALID_GAINS) - 1)]
        return (f"Pierdes paquetes de un sensor cercano: sube de {gain:.1f} a {nxt:.1f} dB "
                "(dos pasos) y vigila que no aparezcan decodificaciones erróneas.")
    if noise is not None and peak is not None:
        snr = peak - noise
        if snr < 6:
            return (f"SNR {snr:.1f} dB, justo: antes de subir ganancia mejora antena/ubicación "
                    "y estrecha el filtro; si subes, un solo paso y vuelve a medir el piso.")
        if snr < 15:
            return f"SNR {snr:.1f} dB usable: deja la ganancia en {gain:.1f} dB y anota el piso {noise:.0f} dB como referencia."
        return (f"SNR {snr:.1f} dB con margen: incluso podrías bajar un paso desde {gain:.1f} dB "
                "para ganar limpieza sin perder la señal.")
    start, lo, hi = suggested_gain(433.92, "NFM", env)
    return (f"Empieza en {start:.1f} dB (rango {lo:.1f}-{hi:.1f} para tu entorno), mide el piso "
            "con la prueba baja/alta y mete ruido/pico en la pestaña Panel RF.")


# banda: (inicio MHz, fin MHz, modo de escucha, bin kHz)
SCAN_BANDS = {
    "433 ISM (433.05-434.79)": (433.05, 434.79, "AM", 10),
    "868 EU868 (863-870)": (863.0, 870.0, "NFM", 25),
    "915 MX/US (902-928)": (902.0, 928.0, "NFM", 50),
    "FM comercial (88-108)": (88.0, 108.0, "WFM", 50),
    "Banda aérea (118-137)": (118.0, 137.0, "AM", 25),
    "HF 40 m (7.0-7.3)": (7.0, 7.3, "LSB", 1),
    "HF 20 m (14.0-14.35)": (14.0, 14.35, "USB", 1),
    "HF 10 m (28.0-29.7)": (28.0, 29.7, "USB", 5),
}


def build_scan(band_label, gain, ppm, offset_mhz=0):
    """Comando rtl_power de un barrido + modo de escucha de la banda."""
    lo, hi, mode, bin_khz = SCAN_BANDS[band_label]
    shift = offset_mhz if hi < 30 else 0
    warn = ""
    if hi < 24 and not offset_mhz:
        warn = ("# ⚠ HF <24 MHz: sin upconverter/muestreo directo tu R828D no llega; "
                "elige offset 100/125 en el Panel RF\n")
    cmd = (f"{warn}rtl_power -f {lo + shift:.3f}M:{hi + shift:.3f}M:{bin_khz}k "
           f"-g {nearest_gain(gain):.1f} -p {ppm:.0f} -c 20% -1 escaneo.csv")
    return {"comando": cmd, "modo": mode, "lo": lo, "hi": hi, "bin_khz": bin_khz}


def parse_rtl_power_csv(text):
    """CSV de rtl_power -> [(MHz, dB), ...] con el máximo por bin si se repite."""
    best = {}
    for row in csv.reader(text.splitlines()):
        if len(row) < 7:
            continue
        try:
            low, step = float(row[2]), float(row[4])
            values = [float(v) for v in row[6:] if v.strip()]
        except ValueError:
            continue
        for i, value in enumerate(values):
            freq = (low + step * (i + 0.5)) / 1e6
            if freq not in best or value > best[freq]:
                best[freq] = value
    return sorted(best.items())


def spectrum_geometry(points, width, height, floor=None):
    """Coordenadas (x, y) del espectro para dibujarlo: devuelve
    (coords, lo_freq, hi_freq, lo_db, hi_db). Márgenes: 56 izq, 16 der,
    18 arriba, 34 abajo (ejes)."""
    if not points:
        return [], 0.0, 1.0, -100.0, 0.0
    lo_f, hi_f = points[0][0], points[-1][0]
    if hi_f == lo_f:
        hi_f = lo_f + 0.001
    levels = [v for _f, v in points]
    lo_db = min(min(levels), floor if floor is not None else min(levels)) - 5
    hi_db = max(levels) + 5
    if hi_db == lo_db:
        hi_db = lo_db + 10
    x0, x1, y0, y1 = 56, max(57, width - 16), 18, max(19, height - 34)
    coords = [(x0 + (f - lo_f) / (hi_f - lo_f) * (x1 - x0),
               y1 - (v - lo_db) / (hi_db - lo_db) * (y1 - y0))
              for f, v in points]
    return coords, lo_f, hi_f, lo_db, hi_db


def freq_at_x(x, width, lo_f, hi_f):
    """Frecuencia bajo un clic en el espectro (inversa de spectrum_geometry)."""
    x0, x1 = 56, max(57, width - 16)
    frac = min(1.0, max(0.0, (x - x0) / (x1 - x0)))
    return lo_f + frac * (hi_f - lo_f)


def build_listen_argv(freq, mode, gain, ppm, offset):
    """Comando de escucha en vivo para una frecuencia del escaneo.
    ISM AM (300-1000 MHz) va por rtl_433 (decodifica sensores); el resto,
    rtl_fm con la demodulación de la banda."""
    if 300 <= freq <= 1000 and mode == "AM":
        return ["rtl_433", "-f", f"{freq:.3f}M", "-g", f"{nearest_gain(gain):.1f}",
                "-p", f"{ppm:.0f}", "-s", "250k", "-M", "level"]
    _m, rtl_mode, sample, _n = MODES[mode]
    tuned = freq + (offset if freq < 30 else 0)
    return ["rtl_fm", "-f", f"{tuned:.6f}M", "-M", rtl_mode, "-s", str(sample),
            "-g", f"{nearest_gain(gain):.1f}", "-p", f"{ppm:.0f}"]


SPEAKER_INSTALL = ("sudo apt update && sudo apt install -y sox alsa-utils "
                   "pulseaudio-utils rtl-sdr rtl-433")


def speaker_dependencies(which=None):
    """Dependencias de bocinas/escucha: (herramienta, paquete, para qué, ok)."""
    which = which or shutil.which
    deps = [
        ("play", "sox", "audio rtl_fm -> bocinas (salida principal)"),
        ("paplay", "pulseaudio-utils", "audio crudo -> PulseAudio/PipeWire (respaldo)"),
        ("aplay", "alsa-utils", "audio crudo -> ALSA directo (respaldo)"),
        ("pactl", "pulseaudio-utils", "ver salidas de audio (sinks)"),
        ("speaker-test", "alsa-utils", "tono de prueba de bocinas"),
        ("rtl_fm", "rtl-sdr", "demodulación AM/NFM/WFM/SSB/CW"),
        ("rtl_433", "rtl-433", "sensores 433/868/915"),
        ("rtl_power", "rtl-sdr", "escaneo y espectro en tiempo real"),
    ]
    return [(tool, pkg, use, bool(which(tool))) for tool, pkg, use in deps]


def build_speaker_sink(which=None):
    """Primera salida de bocinas disponible para audio crudo 48 kHz s16 mono:
    play (sox) -> paplay (Pulse/PipeWire) -> aplay (ALSA). None si no hay."""
    which = which or shutil.which
    if which("play"):
        return ["play", "-r", "48000", "-t", "raw", "-e", "s", "-b", "16",
                "-c", "1", "-q", "-"]
    if which("paplay"):
        return ["paplay", "--raw", "--rate=48000", "--format=s16le",
                "--channels=1"]
    if which("aplay"):
        return ["aplay", "-q", "-r", "48000", "-f", "S16_LE", "-c", "1",
                "-t", "raw", "-"]
    return None


def waterfall_color(level, floor):
    """Color de cascada según SNR sobre el piso: negro -> teal -> ámbar -> magenta."""
    snr = max(0.0, min(35.0, level - floor)) / 35.0
    stops = [(0.0, (5, 12, 15)), (0.35, (0, 120, 110)),
             (0.65, (245, 176, 65)), (1.0, (255, 45, 150))]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if snr <= b:
            t = 0 if b == a else (snr - a) / (b - a)
            rgb = tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))
            return "#%02x%02x%02x" % rgb
    return "#ff2d96"


def find_peaks(points, threshold_db=10.0, min_separation_mhz=0.05, top=20):
    """Picos sobre el piso de ruido (mediana + umbral), rankeados por nivel.
    Devuelve (piso, [picos], canal_más_tranquilo)."""
    if not points:
        return None, [], None
    stats = noise_floor_stats([v for _f, v in points])
    floor = stats["mediana"]
    candidates = []
    for i, (freq, level) in enumerate(points):
        left = points[i - 1][1] if i > 0 else -999
        right = points[i + 1][1] if i < len(points) - 1 else -999
        if level >= left and level >= right and level - floor >= threshold_db:
            candidates.append({"freq": freq, "level": level, "snr": level - floor})
    candidates.sort(key=lambda p: p["level"], reverse=True)
    peaks = []
    for cand in candidates:
        if all(abs(cand["freq"] - p["freq"]) >= min_separation_mhz for p in peaks):
            peaks.append(cand)
        if len(peaks) >= top:
            break
    quiet = min(points[2:-2] or points, key=lambda p: p[1])
    return floor, peaks, {"freq": quiet[0], "level": quiet[1]}


def recommendation(freq_mhz, mode, gain, env, ppm, offset_mhz, noise=None, peak=None):
    gain = nearest_gain(gain)
    filt, _, _, mode_note = MODES[mode]
    lam, quarter, dipole = antenna(freq_mhz)
    start, lo, hi = suggested_gain(freq_mhz, mode, env)
    lines = [
        f"FRECUENCIA   {fmt_mhz(freq_mhz)}   (λ = {fmt_len(lam)})",
        f"MODO         {mode} — {mode_note}",
        f"FILTRO       {filt / 1000:g} kHz",
        f"GANANCIA     {gain:.1f} dB  (sugerida {start:.1f}, rango {lo:.1f}-{hi:.1f} dB, AGC apagado)",
        f"PPM          {ppm:.0f}  (error a esta f: {freq_mhz * ppm:+.0f} Hz)",
        f"ANTENA       λ/4 = {fmt_len(quarter)} · dipolo λ/2 = {fmt_len(dipole)} "
        f"(cada brazo {fmt_len(quarter)})",
    ]
    if noise is not None and peak is not None:
        snr = peak - noise
        verdict = ("débil: estrecha el filtro, mejora antena/ubicación" if snr < 6 else
                   "usable" if snr < 15 else "buena señal")
        lines.append(f"SNR          {snr:.1f} dB (pico {peak:.0f} − ruido {noise:.0f}) → {verdict}")
    lines += ["", "AJUSTE DE GANANCIA, PASO A PASO",
              "1. AGC apagado y ganancia baja (ej. 12.5 dB).",
              "2. Sube por pasos: el piso de ruido debe subir suave.",
              "3. Cuando el ruido ya no mejora la señal (o aparecen copias/",
              "   fantasmas de FM/celular), baja un paso: ese es tu punto.",
              "4. Si ves señales donde no debería haber, es saturación:",
              "   baja 10 dB y repite. Cerca de FM/celular manda la antena,",
              "   no la ganancia."]
    warns = warnings(freq_mhz, mode, gain, env, offset_mhz)
    if warns:
        lines += ["", "AVISOS"] + [f"• {w}" for w in warns]
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# Historial y anomalías vs línea base (SQLite en capturas/)
# ----------------------------------------------------------------------------

MONITOR_COLORS = {
    "comando": "#35d0ff",   # comando ejecutado / por ejecutar
    "paso": "#19e3c2",      # paso de receta / acción en curso
    "ok": "#3dff8f",        # realizado con éxito
    "alerta": "#f5b041",    # aviso / batería / saturación
    "anomalia": "#ff7ac3",  # anomalía vs línea base
    "error": "#ff2d6b",     # falló / falta herramienta
    "titulo": "#ff2d96",    # encabezado de sección
    "info": "#9fe8d8",      # dato normal
}


def classify_line(line):
    """Color de una línea de monitor según su realización/comando."""
    text = line.strip()
    body = text.split("] ", 1)[-1] if text.startswith("[") and "] " in text else text
    low = body.lower()
    if "anomal" in low or body.startswith("⚠ anomal"):
        return "anomalia"
    if body.startswith(("✗", "■")) or "falló" in low or "no está" in low \
            or low.startswith("falta") or "error" in low:
        return "error"
    if body.startswith("⚠") or "batería baja" in low or "satur" in low \
            or "ocupado" in low:
        return "alerta"
    if body.startswith("$") or body.startswith(("[rtl_", "[gqrx", "rtl_", "timeout ",
                                               "sudo ", "python3 ", "jq ", "mosquitto")):
        return "comando"
    if body.startswith("✓") or "terminada" in low or "óptima" in low \
            or "guardado" in low or "publicado" in low:
        return "ok"
    if body.startswith(("paso ", "▶", "🔴")) or "ejecutando" in low \
            or "escuchando" in low or "escaneando" in low:
        return "paso"
    if body and (body == body.upper() and any(c.isalpha() for c in body)
                 or body.endswith(":")):
        return "titulo"
    return "info"


DONGLE_HOLDERS = ("rtl_tcp", "gqrx", "sdrangel", "dump1090", "rtl_power",
                  "rtl_fm", "rtl_433", "rtl_sdr")


def parse_pgrep(text):
    """Salida de `pgrep -a` -> [{pid, nombre, comando}]."""
    holders = []
    for line in text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        comando = parts[1]
        nombre = os.path.basename(comando.split()[0])
        if nombre in DONGLE_HOLDERS and int(parts[0]) != os.getpid():
            holders.append({"pid": int(parts[0]), "nombre": nombre,
                            "comando": comando})
    return holders


def dongle_holders():
    """Procesos ajenos que tienen abierto el dongle RTL."""
    try:
        out = subprocess.run(["pgrep", "-a", "-x", "|".join(DONGLE_HOLDERS)],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_pgrep(out.stdout)


def liberar_dongle(holders=None):
    """SIGTERM a los procesos que ocupan el dongle. Devuelve los cerrados."""
    cerrados = []
    for holder in holders if holders is not None else dongle_holders():
        try:
            os.kill(holder["pid"], 15)
            cerrados.append(holder)
        except (ProcessLookupError, PermissionError):
            pass
    return cerrados


class HistorialRF:
    """Guarda barridos y picos, aprende la línea base por banda/bin y marca
    anomalías: salto de nivel vs base, emisor nuevo fuerte y emisor que
    desaparece. La base es una media móvil por bin (muestras >= 3 para juzgar)."""

    def __init__(self, db_path):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS barridos(
                id INTEGER PRIMARY KEY, fecha TEXT, banda TEXT, piso REAL,
                bins INTEGER, origen TEXT);
            CREATE TABLE IF NOT EXISTS picos(
                id INTEGER PRIMARY KEY, barrido_id INTEGER, fecha TEXT,
                banda TEXT, freq REAL, nivel REAL, snr REAL);
            CREATE TABLE IF NOT EXISTS linea_base(
                banda TEXT, bin_freq REAL, nivel_base REAL, nivel_max REAL,
                muestras INTEGER, actualizado TEXT,
                PRIMARY KEY(banda, bin_freq));
            CREATE TABLE IF NOT EXISTS anomalias(
                id INTEGER PRIMARY KEY, fecha TEXT, banda TEXT, freq REAL,
                nivel REAL, snr REAL, base_nivel REAL, delta REAL, tipo TEXT);
        """)
        self.conn.commit()

    @staticmethod
    def bin_freq(freq, bin_khz):
        step = bin_khz / 1000.0
        return round(round(freq / step) * step, 6)

    def linea_base(self, banda):
        rows = self.conn.execute(
            "SELECT bin_freq, nivel_base, nivel_max, muestras FROM linea_base "
            "WHERE banda=?", (banda,)).fetchall()
        return {r[0]: {"nivel_base": r[1], "nivel_max": r[2], "muestras": r[3]}
                for r in rows}

    def registrar_barrido(self, banda, points, floor, peaks, origen="escaneo",
                          umbral_db=12.0, aprender=True):
        """Registra un barrido, detecta anomalías contra la base ANTES de
        aprender de él, y luego actualiza la base. Devuelve anomalías."""
        fecha = time.strftime("%Y-%m-%d %H:%M:%S")
        _lo, _hi, _mode, bin_khz = SCAN_BANDS[banda]
        base = self.linea_base(banda)
        anomalias = []
        peak_bins = set()
        for peak in peaks:
            key = self.bin_freq(peak["freq"], bin_khz)
            peak_bins.add(key)
            known = base.get(key)
            if known and known["muestras"] >= 3:
                delta = peak["level"] - known["nivel_base"]
                if delta >= umbral_db:
                    anomalias.append({"freq": peak["freq"], "nivel": peak["level"],
                                      "snr": peak["snr"], "base_nivel": known["nivel_base"],
                                      "delta": delta, "tipo": "salto"})
            elif peak["snr"] >= 20 and base and \
                    max(v["muestras"] for v in base.values()) >= 3:
                anomalias.append({"freq": peak["freq"], "nivel": peak["level"],
                                  "snr": peak["snr"],
                                  "base_nivel": known["nivel_base"] if known else floor,
                                  "delta": peak["level"] - floor, "tipo": "nuevo"})
        # emisores fuertes de la base que ya no están
        current = {self.bin_freq(f, bin_khz): v for f, v in points}
        for key, known in base.items():
            if known["muestras"] >= 3 and known["nivel_base"] >= floor + 15 \
                    and key not in peak_bins \
                    and current.get(key, floor) <= floor + 3:
                anomalias.append({"freq": key, "nivel": current.get(key, floor),
                                  "snr": current.get(key, floor) - floor,
                                  "base_nivel": known["nivel_base"],
                                  "delta": current.get(key, floor) - known["nivel_base"],
                                  "tipo": "desaparecio"})
        cur = self.conn.execute(
            "INSERT INTO barridos(fecha,banda,piso,bins,origen) VALUES(?,?,?,?,?)",
            (fecha, banda, floor, len(points), origen))
        barrido_id = cur.lastrowid
        self.conn.executemany(
            "INSERT INTO picos(barrido_id,fecha,banda,freq,nivel,snr) "
            "VALUES(?,?,?,?,?,?)",
            [(barrido_id, fecha, banda, p["freq"], p["level"], p["snr"])
             for p in peaks])
        self.conn.executemany(
            "INSERT INTO anomalias(fecha,banda,freq,nivel,snr,base_nivel,delta,tipo) "
            "VALUES(?,?,?,?,?,?,?,?)",
            [(fecha, banda, a["freq"], a["nivel"], a["snr"], a["base_nivel"],
              a["delta"], a["tipo"]) for a in anomalias])
        if aprender:
            for freq, level in points:
                key = self.bin_freq(freq, bin_khz)
                known = base.get(key)
                if known:
                    muestras = known["muestras"] + 1
                    alpha = 1.0 / min(muestras, 20)
                    nivel_base = known["nivel_base"] + alpha * (level - known["nivel_base"])
                    nivel_max = max(known["nivel_max"], level)
                else:
                    muestras, nivel_base, nivel_max = 1, level, level
                self.conn.execute(
                    "INSERT INTO linea_base VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(banda,bin_freq) DO UPDATE SET "
                    "nivel_base=excluded.nivel_base, nivel_max=excluded.nivel_max, "
                    "muestras=excluded.muestras, actualizado=excluded.actualizado",
                    (banda, key, nivel_base, nivel_max, muestras, fecha))
        self.conn.commit()
        return anomalias

    def resumen(self, banda=None):
        where = "WHERE banda=?" if banda else ""
        args = (banda,) if banda else ()
        barridos = self.conn.execute(
            f"SELECT COUNT(*), MIN(fecha), MAX(fecha) FROM barridos {where}",
            args).fetchone()
        anomalias = self.conn.execute(
            f"SELECT COUNT(*) FROM anomalias {where}", args).fetchone()[0]
        base = self.conn.execute(
            f"SELECT COUNT(*), COALESCE(MAX(muestras),0) FROM linea_base {where}",
            args).fetchone()
        top = self.conn.execute(
            f"SELECT freq, COUNT(*) veces, MAX(nivel) FROM picos {where} "
            "GROUP BY ROUND(freq,3) ORDER BY veces DESC, MAX(nivel) DESC LIMIT 8",
            args).fetchall()
        return {"barridos": barridos[0], "desde": barridos[1], "hasta": barridos[2],
                "anomalias": anomalias, "bins_base": base[0],
                "muestras_max": base[1],
                "top": [{"freq": r[0], "veces": r[1], "nivel_max": r[2]} for r in top]}

    def anomalias_recientes(self, banda=None, limite=50):
        where = "WHERE banda=?" if banda else ""
        args = ((banda,) if banda else ()) + (limite,)
        rows = self.conn.execute(
            f"SELECT fecha,banda,freq,nivel,snr,base_nivel,delta,tipo "
            f"FROM anomalias {where} ORDER BY id DESC LIMIT ?", args).fetchall()
        return [{"fecha": r[0], "banda": r[1], "freq": r[2], "nivel": r[3],
                 "snr": r[4], "base_nivel": r[5], "delta": r[6], "tipo": r[7]}
                for r in rows]

    def ocupacion_por_hora(self, banda):
        """Mapa de calor: {(hora, bin_freq): veces} desde los picos guardados."""
        _lo, _hi, _mode, bin_khz = SCAN_BANDS[banda]
        rows = self.conn.execute(
            "SELECT CAST(strftime('%H', fecha) AS INTEGER), freq FROM picos "
            "WHERE banda=?", (banda,)).fetchall()
        heat = {}
        for hora, freq in rows:
            key = (hora, self.bin_freq(freq, bin_khz))
            heat[key] = heat.get(key, 0) + 1
        return heat

    def borrar_banda(self, banda):
        for table in ("barridos", "picos", "linea_base", "anomalias"):
            self.conn.execute(f"DELETE FROM {table} WHERE banda=?", (banda,))
        self.conn.commit()


def historial_path(salida="capturas"):
    return os.path.join(salida, "historial_rf.sqlite")


# ----------------------------------------------------------------------------
# Motor de automatización (Fases 0-2): recetas, CLI headless y systemd
# ----------------------------------------------------------------------------

RECIPES = {
    "calibracion-automatica": {
        "descripcion": "Barre ganancias con rtl_power, mide piso/SNR, detecta "
                       "saturación y guarda la ganancia óptima de la banda.",
        "pasos": [
            {"accion": "calibrar_ganancia"},
            {"accion": "registrar"},
        ],
    },
    "escaneo-escucha": {
        "descripcion": "Escanea la banda, rankea picos sobre el piso de ruido, "
                       "sintoniza el mejor y lo escucha unos segundos.",
        "pasos": [
            {"accion": "escanear"},
            {"accion": "seleccionar_escucha", "snr_min_db": 10},
            {"accion": "escuchar", "segundos": 20},
            {"accion": "registrar"},
        ],
    },
    "descubrimiento-filtro": {
        "descripcion": "Descubre sensores rtl_433 (modelo/id/channel), resume "
                       "quién transmite y deja el filtro -R/ids/canales armado.",
        "pasos": [
            {"accion": "descubrir_sensores", "segundos": 60},
            {"accion": "filtrar"},
            {"accion": "registrar"},
        ],
    },
    "vigilancia-433": {
        "descripcion": "Vigila tus sensores filtrados, alerta si entra un id "
                       "nuevo o cae la batería y publica el resumen por MQTT.",
        "pasos": [
            {"accion": "vigilar", "segundos": 120},
            {"accion": "publicar_mqtt"},
            {"accion": "registrar"},
        ],
    },
}

RECIPE_ACTIONS = {"calibrar_ganancia", "escanear", "seleccionar_escucha",
                  "escuchar", "descubrir_sensores", "filtrar", "vigilar",
                  "publicar_mqtt", "registrar"}
HARDWARE_ACTIONS = {"calibrar_ganancia", "escanear", "escuchar",
                    "descubrir_sensores", "vigilar"}


def validate_recipe(recipe):
    if not isinstance(recipe, dict) or not isinstance(recipe.get("pasos"), list) \
            or not recipe["pasos"]:
        raise ValueError("receta sin pasos")
    for step in recipe["pasos"]:
        if not isinstance(step, dict) or step.get("accion") not in RECIPE_ACTIONS:
            raise ValueError(f"acción no permitida: {step!r}")
    return recipe


def load_recipe_file(path):
    with open(path, encoding="utf-8") as fh:
        recipe = json.load(fh)
    validate_recipe(recipe)
    recipe.setdefault("nombre", os.path.splitext(os.path.basename(path))[0])
    return recipe


def systemd_units(recipe_name, calendar="*-*-* 07:00:00", workdir="~/panel-pc-rf"):
    """Unidades systemd de usuario para correr una receta con horario."""
    workdir = os.path.expanduser(workdir)
    service = f"""[Unit]
Description=Panel RF receta {recipe_name}
After=network.target

[Service]
Type=oneshot
WorkingDirectory={workdir}
ExecStart=/usr/bin/python3 {workdir}/panel/panel_rf_tkinter.py --auto {recipe_name} --salida {workdir}/panel/capturas
"""
    timer = f"""[Unit]
Description=Horario Panel RF {recipe_name}

[Timer]
OnCalendar={calendar}
Persistent=true
Unit=panel-rf-{recipe_name}.service

[Install]
WantedBy=timers.target
"""
    return service, timer


class RecipeRunner:
    """Ejecuta una receta paso a paso: log, paro, timeout y candado de dongle.
    Solo recepción. Con dry_run=True usa datos sintéticos y no toca hardware."""

    def __init__(self, context=None, dry_run=False, log=None, salida="capturas"):
        self.ctx = {
            "freq": 433.92, "mode": "AM", "gain": 32.8, "env": ENVIRONMENTS[1],
            "ppm": -9, "offset": 0, "banda": list(SCAN_BANDS)[0],
            "protocolos": "", "model": "", "ids": "", "canales": "",
            "broker": "localhost:1883", "alertas": [],
        }
        if context:
            self.ctx.update(context)
        self.dry_run = dry_run
        self.salida = salida
        self._log_cb = log or (lambda line: print(line, flush=True))
        self.log_lines = []
        self.stop_event = threading.Event()
        self._lock_fh = None

    def log(self, line):
        stamp = time.strftime("%H:%M:%S")
        text = f"[{stamp}] {line}"
        self.log_lines.append(text)
        self._log_cb(text)

    def stop(self):
        self.stop_event.set()

    # -- infraestructura ------------------------------------------------------
    def _acquire_lock(self):
        try:
            import fcntl
        except ImportError:
            return True
        path = os.path.join(tempfile.gettempdir(), "panel_rf_dongle.lock")
        self._lock_fh = open(path, "w")
        try:
            fcntl.flock(self._lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self._lock_fh.close()
            self._lock_fh = None
            return False

    def _release_lock(self):
        if self._lock_fh:
            self._lock_fh.close()
            self._lock_fh = None

    def _run(self, argv, timeout=120, timeout_ok=False):
        """Corre un comando con paro y timeout; mata solo su grupo de procesos."""
        self.log("$ " + " ".join(str(a) for a in argv))
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
        deadline = time.time() + timeout
        while proc.poll() is None:
            if self.stop_event.is_set() or time.time() > deadline:
                try:
                    os.killpg(proc.pid, 15)
                except (ProcessLookupError, PermissionError):
                    proc.terminate()
                try:
                    out, err = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, 9)
                    except (ProcessLookupError, PermissionError):
                        proc.kill()
                    out, err = proc.communicate()
                if self.stop_event.is_set():
                    raise InterruptedError("paro pedido por el usuario")
                if timeout_ok:
                    return 0, out, err
                raise TimeoutError(f"timeout {timeout}s: {argv[0]}")
            time.sleep(0.1)
        out, err = proc.communicate()
        return proc.returncode, out, err

    def _require(self, tool):
        if not self.dry_run and not shutil.which(tool):
            raise RuntimeError(f"falta {tool} en esta máquina "
                               f"(en la HP 205: sudo apt install rtl-sdr rtl-433)")

    def _sweep_points(self, lo, hi, bin_khz, gain):
        """Un barrido rtl_power -> [(MHz, dB)] (o sintético en dry-run)."""
        if self.dry_run:
            center = (lo + hi) / 2
            points = []
            freq = lo
            while freq <= hi:
                level = -70.0
                if abs(freq - center) < bin_khz / 1000:
                    level = -42.0
                elif abs(freq - (lo + (hi - lo) * 0.25)) < bin_khz / 1000:
                    level = -58.0
                points.append((round(freq, 4), level))
                freq += bin_khz / 1000.0
            return points
        self._require("rtl_power")
        out = os.path.join(tempfile.gettempdir(), "panel_rf_auto_escaneo.csv")
        rc, _o, err = self._run(
            ["rtl_power", "-f", f"{lo:.3f}M:{hi:.3f}M:{bin_khz}k",
             "-g", f"{gain:.1f}", "-p", f"{self.ctx['ppm']:.0f}",
             "-c", "20%", "-1", out], timeout=300)
        if rc != 0:
            raise RuntimeError("rtl_power falló: " +
                               ((err or "").strip().splitlines() or ["sin detalle"])[-1])
        with open(out, encoding="utf-8", errors="replace") as fh:
            return parse_rtl_power_csv(fh.read())

    def _rtl433_events(self, seconds, filtered=False):
        if self.dry_run:
            return [
                {"model": "Nexus-TH", "id": 12345, "channel": 1,
                 "temperature_C": 21.5, "battery_ok": 1, "snr": 18.0, "noise": -70},
                {"model": "Nexus-TH", "id": 67890, "channel": 2,
                 "temperature_C": 22.0, "battery_ok": 1, "snr": 15.0, "noise": -70},
                {"model": "Acurite-606", "id": 999, "channel": 1,
                 "temperature_C": 30.0, "battery_ok": 0, "snr": 9.0, "noise": -70},
            ]
        self._require("rtl_433")
        argv = ["rtl_433", "-f", f"{self.ctx['freq']:.3f}M",
                "-g", f"{nearest_gain(self.ctx['gain']):.1f}",
                "-p", f"{self.ctx['ppm']:.0f}", "-s", "250k",
                "-M", "level", "-M", "time:iso", "-F", "json"]
        if filtered:
            argv += [f"-R{p}" if False else x
                     for p in parse_protocols(self.ctx["protocolos"])
                     for x in ("-R", str(p))]
        _rc, out, _err = self._run(argv, timeout=seconds, timeout_ok=True)
        events = []
        for line in out.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events

    # -- pasos ------------------------------------------------------------------
    def _step_calibrar_ganancia(self, step):
        lo, hi, _mode, bin_khz = SCAN_BANDS[self.ctx["banda"]]
        shift = self.ctx["offset"] if hi < 30 else 0
        start, _l, _h = suggested_gain(self.ctx["freq"], "NFM", self.ctx["env"])
        gains = sorted({nearest_gain(start - 7), start, nearest_gain(start + 7)})
        results, prev = [], None
        for gain in gains:
            if self.dry_run:
                floor = {gains[0]: -72.0, gains[1]: -70.0, gains[-1]: -61.0}[gain]
                peak = {gains[0]: -50.0, gains[1]: -42.0, gains[-1]: -40.0}[gain]
                stats = {"mediana": floor, "pico": peak, "snr_pico": peak - floor}
            else:
                center = (lo + hi) / 2 + shift
                points = self._sweep_points(center - 0.15, center + 0.15, 10, gain)
                stats = noise_floor_stats([v for _f, v in points])
            penalty = 0.0
            if prev is not None:
                floor_rise = stats["mediana"] - prev[1]["mediana"]
                gain_rise = gain - prev[0]
                if floor_rise > gain_rise + 5:  # el piso salta: saturación
                    penalty = (floor_rise - gain_rise) * 1.5
            score = stats["snr_pico"] - penalty
            results.append((gain, stats, score))
            prev = (gain, stats)
            self.log(f"ganancia {gain:.1f} dB · piso {stats['mediana']:.1f} dB · "
                     f"pico {stats['pico']:.1f} dB · SNR {stats['snr_pico']:.1f} dB"
                     + (f" · penalización saturación {penalty:.1f}" if penalty else ""))
        best_gain, best_stats, _score = max(results, key=lambda r: r[2])
        self.ctx["gain"] = best_gain
        self.ctx["piso_ruido"] = best_stats["mediana"]
        self.log(f"✓ ganancia óptima {best_gain:.1f} dB para {self.ctx['banda']}")
        if not self.dry_run:
            os.makedirs(self.salida, exist_ok=True)
            path = os.path.join(self.salida, "perfiles_ganancia.json")
            profiles = {}
            if os.path.exists(path):
                try:
                    profiles = json.load(open(path, encoding="utf-8"))
                except (OSError, ValueError):
                    profiles = {}
            profiles[self.ctx["banda"]] = {"gain": best_gain,
                                           "piso": best_stats["mediana"],
                                           "fecha": time.strftime("%Y-%m-%d %H:%M:%S")}
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(profiles, fh, indent=1, ensure_ascii=False)
            self.log(f"perfil guardado en {path}")

    def _step_escanear(self, step):
        lo, hi, mode, bin_khz = SCAN_BANDS[self.ctx["banda"]]
        shift = self.ctx["offset"] if hi < 30 else 0
        points = self._sweep_points(lo + shift, hi + shift, bin_khz, self.ctx["gain"])
        if shift:
            points = [(f - shift, v) for f, v in points]
        floor, peaks, quiet = find_peaks(
            points, threshold_db=float(step.get("umbral_db", 10)),
            min_separation_mhz=max(bin_khz * 3, 25) / 1000.0)
        self.ctx.update({"piso_ruido": floor, "picos": peaks, "puntos": points,
                         "canal_tranquilo": quiet, "mode": mode})
        self.log(f"escaneo {self.ctx['banda']}: {len(points)} bins · piso {floor:.1f} dB · "
                 f"{len(peaks)} pico(s) · tranquilo {quiet['freq']:.4f} MHz")
        for peak in peaks[:5]:
            self.log(f"  {peak['freq']:.4f} MHz · {peak['level']:.1f} dB · SNR {peak['snr']:.1f} dB")
        if self.dry_run:
            self.ctx["anomalias"] = []
            self.log("[dry-run] historial no se guarda con datos sintéticos")
        else:
            anomalias = HistorialRF(historial_path(self.salida)).registrar_barrido(
                self.ctx["banda"], points, floor, peaks, origen="receta")
            self.ctx["anomalias"] = anomalias
            for a in anomalias:
                self.log(f"⚠ anomalía {a['tipo']}: {a['freq']:.4f} MHz "
                         f"{a['nivel']:.1f} dB vs base {a['base_nivel']:.1f} dB "
                         f"(Δ {a['delta']:+.1f} dB)")
            if not anomalias:
                self.log("historial guardado · sin anomalías vs línea base")

    def _step_seleccionar_escucha(self, step):
        peaks = self.ctx.get("picos") or []
        snr_min = float(step.get("snr_min_db", 10))
        chosen = next((p for p in peaks if p["snr"] >= snr_min), None)
        if not chosen:
            quiet = self.ctx.get("canal_tranquilo") or {"freq": self.ctx["freq"]}
            self.ctx["freq"] = round(quiet["freq"], 4)
            self.ctx["sin_picos"] = True
            self.ctx["alertas"].append(
                f"sin picos sobre SNR {snr_min:g} dB en {self.ctx['banda']}")
            self.log(f"⚠ ningún pico supera SNR {snr_min:g} dB en "
                     f"{self.ctx['banda']} (piso {self.ctx.get('piso_ruido', 0):.1f} dB); "
                     "se selecciona el canal tranquilo y la escucha se omite. "
                     "Revisa antena/ganancia o baja el umbral; en HF sin "
                     "upconverter no habrá picos.")
            return
        self.ctx["freq"] = round(chosen["freq"], 4)
        self.log(f"✓ escucha seleccionada: {chosen['freq']:.4f} MHz en "
                 f"{self.ctx['mode']} (SNR {chosen['snr']:.1f} dB)")

    def _step_escuchar(self, step):
        if self.ctx.get("sin_picos"):
            self.log("⚠ escucha omitida: no hubo pico que escuchar")
            return
        seconds = int(step.get("segundos", 20))
        cmds = build_commands(self.ctx["freq"], self.ctx["mode"], self.ctx["gain"],
                              self.ctx["ppm"], self.ctx["offset"])
        cmd = cmds.get("rtl_433") if 300 <= self.ctx["freq"] <= 1000 \
            and self.ctx["mode"] == "AM" else cmds["rtl_fm"]
        self.ctx["comando_escucha"] = cmd
        if self.dry_run:
            self.log(f"[dry-run] escucharía {seconds}s: {cmd}")
            return
        argv = build_listen_argv(self.ctx["freq"], self.ctx["mode"],
                                 self.ctx["gain"], self.ctx["ppm"],
                                 self.ctx["offset"])
        self._require(argv[0])
        self.log(f"escuchando {seconds}s: {' '.join(argv)}")
        if argv[0] == "rtl_433":
            # ISM AM: decodificar sensores, no audio AM por bocinas.
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, text=True,
                                    start_new_session=True)
            out = ""
            deadline = time.time() + seconds
            try:
                while True:
                    if self.stop_event.is_set():
                        raise InterruptedError("paro pedido por el usuario")
                    try:
                        out, _ = proc.communicate(
                            timeout=max(0.1, min(0.5, deadline - time.time())))
                        break
                    except subprocess.TimeoutExpired:
                        if time.time() >= deadline:
                            os.killpg(proc.pid, 15)
                            out, _ = proc.communicate(timeout=5)
                            break
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, 15)
            mensajes = [ln.strip() for ln in (out or "").splitlines()
                        if ln.strip()]
            self.ctx["mensajes_escucha"] = mensajes
            for ln in mensajes[:20]:
                self.log(f"  rtl_433: {ln[:200]}")
            if mensajes:
                self.log(f"✓ escucha terminada: {len(mensajes)} mensaje(s) "
                         "decodificado(s)")
            else:
                self.log("⚠ escucha terminada sin mensajes decodificados: "
                         "el pico puede ser intermitente o no ser un sensor "
                         "rtl_433; prueba descubrimiento-filtro 60 s")
            return
        source = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, start_new_session=True)
        sink = None
        try:
            if build_speaker_sink():
                sink = subprocess.Popen(
                    build_speaker_sink(), stdin=source.stdout,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                os.makedirs(self.salida, exist_ok=True)
                path = os.path.join(self.salida,
                                    time.strftime("escucha_%Y%m%d_%H%M%S.raw"))
                sink = open(path, "wb")
                self.log(f"sin salida de bocinas: grabando audio crudo en {path}")
            deadline = time.time() + seconds
            while time.time() < deadline and not self.stop_event.is_set():
                if sink is not None and not hasattr(sink, "write"):
                    pass
                elif hasattr(sink, "write"):
                    chunk = source.stdout.read(8192)
                    if not chunk:
                        break
                    sink.write(chunk)
                    continue
                time.sleep(0.1)
        finally:
            try:
                os.killpg(source.pid, 15)
            except (ProcessLookupError, PermissionError):
                source.terminate()
            if sink is not None and hasattr(sink, "terminate"):
                sink.terminate()
            elif sink is not None:
                sink.close()
        if self.stop_event.is_set():
            raise InterruptedError("paro pedido por el usuario")
        self.log("✓ escucha terminada")

    def _step_descubrir_sensores(self, step):
        events = self._rtl433_events(int(step.get("segundos", 60)))
        summary = {}
        for event in events:
            key = (str(event.get("model", "?")), str(event.get("id", "")),
                   str(event.get("channel", "")))
            summary[key] = summary.get(key, 0) + 1
        self.ctx["sensores"] = [{"model": k[0], "id": k[1], "channel": k[2],
                                 "veces": v} for k, v in
                                sorted(summary.items(), key=lambda kv: -kv[1])]
        self.log(f"descubrimiento: {len(events)} mensaje(s), "
                 f"{len(summary)} sensor(es) distinto(s)")
        for sensor in self.ctx["sensores"][:10]:
            self.log(f"  {sensor['model']} · id {sensor['id']} · canal "
                     f"{sensor['channel']} · x{sensor['veces']}")

    def _step_filtrar(self, step):
        cmds = build_rtl433_filter(self.ctx["freq"], self.ctx["gain"], self.ctx["ppm"],
                                   self.ctx["protocolos"], self.ctx["model"],
                                   self.ctx["ids"], self.ctx["canales"],
                                   self.ctx["broker"])
        self.ctx["comando_filtro"] = cmds["jq"]
        self.log("filtro armado: " + cmds["jq"])

    def _step_vigilar(self, step):
        events = self._rtl433_events(int(step.get("segundos", 120)), filtered=True)
        known = set(parse_value_list(self.ctx["ids"]))
        kept = [e for e in events if filter_match(e, self.ctx["model"],
                                                  self.ctx["ids"], self.ctx["canales"])]
        for event in events:
            if known and str(event.get("id", "")) not in known:
                alert = f"id nuevo {event.get('id')} ({event.get('model')})"
                if alert not in self.ctx["alertas"]:
                    self.ctx["alertas"].append(alert)
                    self.log("⚠ " + alert)
            if event.get("battery_ok") == 0:
                alert = f"batería baja id {event.get('id')} ({event.get('model')})"
                if alert not in self.ctx["alertas"]:
                    self.ctx["alertas"].append(alert)
                    self.log("⚠ " + alert)
        self.ctx["eventos"] = kept
        self.log(f"vigilancia: {len(events)} mensaje(s), {len(kept)} de tus "
                 f"sensores, {len(self.ctx['alertas'])} alerta(s)")

    def _step_publicar_mqtt(self, step):
        payload = json.dumps({"receta": self.ctx.get("receta"),
                              "freq": self.ctx["freq"], "gain": self.ctx["gain"],
                              "piso_ruido": self.ctx.get("piso_ruido"),
                              "alertas": self.ctx["alertas"],
                              "sensores": self.ctx.get("sensores", [])},
                             ensure_ascii=False)
        host, _, port = str(self.ctx["broker"]).partition(":")
        if self.dry_run or not shutil.which("mosquitto_pub"):
            self.log(f"[{'dry-run' if self.dry_run else 'sin mosquitto_pub'}] "
                     f"MQTT {self.ctx['broker']} rtl_433/resumen: {payload}")
            return
        argv = ["mosquitto_pub", "-h", host, "-p", port or "1883",
                "-t", "rtl_433/resumen", "-m", payload]
        user, password = os.environ.get("MQTT_USERNAME"), os.environ.get("MQTT_PASSWORD")
        if user:
            argv += ["-u", user]
        if password:
            argv += ["-P", password]
        rc, _o, err = self._run(argv, timeout=30)
        if rc != 0:
            raise RuntimeError("mosquitto_pub falló: " + (err or "").strip())
        self.log("✓ resumen publicado en MQTT rtl_433/resumen")

    def _step_registrar(self, step):
        os.makedirs(self.salida, exist_ok=True)
        path = os.path.join(self.salida, "automatizacion.jsonl")
        record = {"fecha": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "receta": self.ctx.get("receta"), "dry_run": self.dry_run,
                  "freq": self.ctx["freq"], "mode": self.ctx["mode"],
                  "gain": self.ctx["gain"], "piso_ruido": self.ctx.get("piso_ruido"),
                  "picos": self.ctx.get("picos", []),
                  "sensores": self.ctx.get("sensores", []),
                  "anomalias": self.ctx.get("anomalias", []),
                  "alertas": self.ctx["alertas"]}
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.log(f"registro en {path}")

    # -- ejecución ---------------------------------------------------------------
    def run(self, recipe):
        validate_recipe(recipe)
        self.ctx["receta"] = recipe.get("nombre", "receta")
        needs_hw = any(s["accion"] in HARDWARE_ACTIONS for s in recipe["pasos"])
        self.log(f"▶ receta {self.ctx['receta']}"
                 + (" [dry-run, datos sintéticos]" if self.dry_run else ""))
        if needs_hw and not self.dry_run:
            holders = dongle_holders()
            if holders:
                detalle = ", ".join(f"{h['nombre']} (PID {h['pid']})"
                                     for h in holders)
                self.log(f"✗ dongle ocupado por {detalle}; ciérralos o usa "
                         "«🔓 Liberar dongle» y reintenta")
                return {"ok": False, "error": "dongle ocupado",
                        "contexto": self.ctx}
        if needs_hw and not self.dry_run and not self._acquire_lock():
            self.log("✗ dongle ocupado por otra tarea del panel; receta abortada")
            return {"ok": False, "error": "dongle ocupado", "contexto": self.ctx}
        try:
            for i, step in enumerate(recipe["pasos"], 1):
                if self.stop_event.is_set():
                    raise InterruptedError("paro pedido por el usuario")
                self.log(f"paso {i}/{len(recipe['pasos'])}: {step['accion']}")
                getattr(self, "_step_" + step["accion"])(step)
            self.log(f"✓ receta {self.ctx['receta']} terminada")
            return {"ok": True, "contexto": self.ctx}
        except InterruptedError as exc:
            self.log(f"■ receta detenida: {exc}")
            return {"ok": False, "error": str(exc), "contexto": self.ctx}
        except Exception as exc:  # el log es el reporte; no tumbar el panel
            self.log(f"✗ receta falló: {exc}")
            return {"ok": False, "error": str(exc), "contexto": self.ctx}
        finally:
            self._release_lock()



def self_test():
    # La pestaña NiceMCU Media OS debe caber visible junto a las demás.
    assert "NiceMCU Media OS" in TAB_LABELS, TAB_LABELS
    assert sum(len(t) for t in TAB_LABELS) <= 90, TAB_LABELS
    assert nearest_gain(33) == 32.8
    assert nearest_gain(50) == 49.6
    lam, quarter, _ = antenna(433.92)
    assert abs(quarter * 100 - 17.3) < 0.2, quarter
    cmds = build_commands(14.074, "FT8 (USB)", 32.8, -9, 125)
    assert "139.074000M" in cmds["rtl_fm"] and "-p -9" in cmds["rtl_fm"], cmds
    assert any("FUERA DE RANGO" in w for w in warnings(7.074, "FT8 (USB)", 30, ENVIRONMENTS[1], 0))
    assert any("EU868" in w for w in warnings(868.1, "NFM", 30, ENVIRONMENTS[1], 0))
    rec = recommendation(915.0, "NFM", 32.8, ENVIRONMENTS[1], -9, 0, noise=-70, peak=-45)
    assert "SNR" in rec and "25.0 dB" in rec
    assert parse_protocols("19, 44") == [19, 44]
    assert parse_protocols("-8 -19") == [-8, -19]
    f = build_rtl433_filter(433.92, 32.8, -9, protocols_text="19",
                            model="Nexus", sensor_id="12345,67890", channel="1,2")
    assert "-R 19" in f["jq"] and '["12345", "67890"]' in f["jq"], f["jq"]
    assert '["1", "2"]' in f["jq"] and "index($id) != null" in f["jq"], f["jq"]
    assert "mqtt://" in f["mqtt"] and "rtl_433/events" in f["home_assistant"]
    assert "in ['12345', '67890']" in f["home_assistant"]
    assert filter_match({"model": "Nexus-TH", "id": 67890, "channel": "2"},
                        model="nexus", sensor_id="12345,67890", channel="1,2")
    assert not filter_match({"model": "Nexus-TH", "id": 999, "channel": 1},
                            model="nexus", sensor_id="12345,67890", channel="1,2")
    assert not filter_match({"model": "Nexus-TH", "id": 12345},
                            model="nexus", sensor_id="12345,67890", channel="1,2")
    cal = build_calibration(433.92, 32.8, -9, ENVIRONMENTS[1])
    assert "-g 999" in cal["ganancias"] and "-M level" in cal["nivel_433"]
    assert "-i 10" in cal["fina"] and "-c 20%" in cal["fina"]
    stats = noise_floor_stats([-70, -69, -71, -70, -45])
    assert stats["mediana"] == -70 and stats["snr_pico"] == 25
    assert "SATURACIÓN" in calibration_advice(43.9, ENVIRONMENTS[0], ghosts=True)
    scan = build_scan("433 ISM (433.05-434.79)", 32.8, -9)
    assert "433.050M:434.790M:10k" in scan["comando"]
    pts = parse_rtl_power_csv(
        "2026-12-16,10:00:00,433000000,434000000,100000,10,"
        "-70,-69,-45,-70,-71,-70,-60,-70,-69,-72\n")
    floor, peaks, quiet = find_peaks(pts, threshold_db=10, min_separation_mhz=0.05)
    assert floor == -70 and len(peaks) == 2 and abs(peaks[0]["freq"] - 433.25) < 0.01
    assert quiet["level"] == -71  # bordes recortados
    with tempfile.TemporaryDirectory() as tmp:
        for name, recipe in RECIPES.items():
            runner = RecipeRunner({"ids": "12345,67890", "canales": "1,2",
                                   "model": "Nexus", "protocolos": "40"},
                                  dry_run=True, log=lambda _l: None, salida=tmp)
            result = runner.run({"nombre": name, **recipe})
            assert result["ok"], (name, result, runner.log_lines)
        assert os.path.exists(os.path.join(tmp, "automatizacion.jsonl"))
    coords, lo_f, hi_f, lo_db, hi_db = spectrum_geometry(
        [(433.05, -70.0), (433.92, -42.0), (434.79, -70.0)], 1200, 230, -70.0)
    assert len(coords) == 3 and coords[1][1] < coords[0][1]  # pico más arriba
    assert abs(freq_at_x(coords[1][0], 1200, lo_f, hi_f) - 433.92) < 0.01
    assert build_listen_argv(433.92, "AM", 32.8, -9, 0)[0] == "rtl_433"
    assert build_listen_argv(98.5, "WFM", 25.4, -9, 0)[:4] == \
        ["rtl_fm", "-f", "98.500000M", "-M"]
    assert build_speaker_sink(lambda t: t == "paplay")[0] == "paplay"
    assert build_speaker_sink(lambda t: t == "aplay")[0] == "aplay"
    assert build_speaker_sink(lambda t: False) is None
    assert waterfall_color(-70, -70) != waterfall_color(-35, -70)
    assert all(len(d) == 4 for d in speaker_dependencies(lambda t: True))
    with tempfile.TemporaryDirectory() as tmp:
        hist = HistorialRF(os.path.join(tmp, "h.sqlite"))
        banda = list(SCAN_BANDS)[0]
        normal = [(433.05 + i * 0.01, -42.0 if i == 87 else -70.0)
                  for i in range(175)]
        floor, peaks, _q = find_peaks(normal)
        for _ in range(3):
            assert hist.registrar_barrido(banda, normal, floor, peaks) == []
        raro = [(f, -40.0 if abs(f - 434.50) < 0.005 else v) for f, v in normal]
        floor2, peaks2, _q = find_peaks(raro)
        anomalias = hist.registrar_barrido(banda, raro, floor2, peaks2)
        assert anomalias and anomalias[0]["tipo"] in ("salto", "nuevo"), anomalias
        resumen = hist.resumen(banda)
        assert resumen["barridos"] == 4 and resumen["anomalias"] >= 1
        assert hist.ocupacion_por_hora(banda)
    runner = RecipeRunner({"pasos": []}, dry_run=True)
    runner.ctx.update({"picos": [], "canal_tranquilo": {"freq": 14.2},
                       "banda": "HF 20 m (14.0-14.35)", "piso_ruido": -44.5})
    runner._step_seleccionar_escucha({"snr_min_db": 10})
    assert runner.ctx["sin_picos"] and runner.ctx["freq"] == 14.2
    runner._step_escuchar({"segundos": 1})  # omite, no truena
    runner433 = RecipeRunner({"pasos": []}, dry_run=True)
    runner433.ctx.update({"freq": 433.92, "mode": "AM"})
    runner433._step_escuchar({"segundos": 1})
    assert runner433.ctx["comando_escucha"].startswith("rtl_433"), \
        runner433.ctx["comando_escucha"]
    holders = parse_pgrep("1234 rtl_tcp -a 127.0.0.1\n5678 /usr/bin/gqrx\n"
                          "9999 python3 panel.py\n")
    assert [h["nombre"] for h in holders] == ["rtl_tcp", "gqrx"]
    assert classify_line("[10:00:00] $ rtl_power -f 433M") == "comando"
    assert classify_line("[10:00:00] paso 1/4: escanear") == "paso"
    assert classify_line("✓ receta terminada") == "ok"
    assert classify_line("⚠ batería baja id 999") == "alerta"
    assert classify_line("⚠ anomalía salto: 434.5 MHz") == "anomalia"
    assert classify_line("✗ receta falló: dongle ocupado") == "error"
    assert classify_line("[rtl_fm] rtl_fm -f 98.5M") == "comando"
    service, timer = systemd_units("vigilancia-433")
    assert "--auto vigilancia-433" in service and "OnCalendar" in timer
    print("self-test OK: ganancia discreta, antena 433.92, comandos FT8+upconverter, "
          "avisos HF/868, SNR, filtro rtl_433 -R/id/channel, calibración/piso de ruido, "
          "escaneo/picos, motor de recetas dry-run x4, systemd")
    return 0


# ----------------------------------------------------------------------------
# Interfaz Tkinter
# ----------------------------------------------------------------------------

BG, PANEL, PANEL2 = "#071014", "#0d1b22", "#12242e"
TEAL, MAGENTA, AMBER, TEXT, MUTED = "#19e3c2", "#ff3ea5", "#ffb347", "#e8f4f2", "#8fb3ad"
CONFIG_PATH = os.path.expanduser("~/.panel_rf.json")
# Etiquetas CORTAS a propósito: ttk.Notebook no desplaza pestañas; con
# etiquetas largas la última (NiceMCU Media OS) quedaba fuera de pantalla
# en ventanas <1280 px o con fuente grande. No alargar sin medir.
TAB_LABELS = ["Panel RF", "Filtro rtl_433", "Calibrar", "Escaneo",
              "Automatización", "Historial", "NiceMCU Media OS"]


class PanelRF(tk.Tk if tk else object):
    def __init__(self, start_tab=None):
        super().__init__()
        self.title("Panel RF — 433/868/915 MHz · HF SSB/CW/FT8")
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(1280, sw - 20)}x{min(820, sh - 70)}")
        self.minsize(880, 540)

        cfg = {}
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fh:
                cfg = json.load(fh)
        except (OSError, ValueError):
            pass

        self.freq_var = tk.StringVar(value=str(cfg.get("freq", 433.92)))
        self.mode_var = tk.StringVar(value=cfg.get("mode", "AM"))
        self.env_var = tk.StringVar(value=cfg.get("env", ENVIRONMENTS[1]))
        self.gain_var = tk.DoubleVar(value=cfg.get("gain", 32.8))
        self.ppm_var = tk.StringVar(value=str(cfg.get("ppm", -9)))  # tu dongle: -9
        self.offset_var = tk.StringVar(value=str(cfg.get("offset", 0)))
        self.noise_var = tk.StringVar(value="")
        self.peak_var = tk.StringVar(value="")
        # Filtro rtl_433: protocolo(s) -R, modelo, id, channel, broker MQTT
        self.proto_var = tk.StringVar(value=str(cfg.get("proto", "")))
        self.model_var = tk.StringVar(value=str(cfg.get("model", "")))
        self.sensor_id_var = tk.StringVar(value=str(cfg.get("sensor_id", "")))
        self.channel_var = tk.StringVar(value=str(cfg.get("channel", "")))
        self.broker_var = tk.StringVar(value=str(cfg.get("broker", "localhost:1883")))
        self.output_var = tk.StringVar(value=str(cfg.get("output", "jq (JSON)")))
        self.scan_band_var = tk.StringVar(value=list(SCAN_BANDS)[0])
        self.scan_threshold_var = tk.StringVar(value="10")
        self.scan_status_var = tk.StringVar(value="Sin escaneo todavía.")
        self.listen_seconds_var = tk.StringVar(value="30")
        self._scan_points = []
        self._scan_floor = None
        self._scan_quiet = None
        self._scan_selected = None
        self._listen_proc = None
        self._listen_sink = None
        self._live_stop = threading.Event()
        self._live_thread = None
        self._waterfall = []
        self.guardar_historial_var = tk.BooleanVar(value=True)
        self._anomalias = []
        self._live_count = 0
        self.recipe_var = tk.StringVar(value=list(RECIPES)[0])
        self.dry_run_var = tk.BooleanVar(value=True)
        self.auto_status_var = tk.StringVar(value="Sin receta en curso.")
        self._pending_ui = []  # hilos -> ventana, solo el hilo principal toca Tk
        self.ghosts_var = tk.BooleanVar(value=False)
        self.lost_var = tk.BooleanVar(value=False)
        self.note_var = tk.StringVar(value="Elige un preset o escribe la frecuencia. Solo recepción.")
        self.status_var = tk.StringVar(value="Listo.")
        self._zones = []

        self._build()
        if start_tab == "media":
            self._show_media_tab()
        self.update_panel()
        self.protocol("WM_DELETE_WINDOW", self._close)

    # -- construcción ---------------------------------------------------------
    def _label(self, parent, text, **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", PANEL), fg=kw.pop("fg", TEXT),
                        font=kw.pop("font", ("DejaVu Sans", 10)), **kw)

    def _build(self):
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=12, pady=(10, 2))
        tk.Label(header, text="📡 PANEL RF", bg=BG, fg=TEAL,
                 font=("DejaVu Sans", 20, "bold")).pack(side="left")
        # Acceso directo visible siempre, aunque las pestañas no quepan.
        # Se empaqueta ANTES que el subtítulo para que nunca se corte.
        tk.Button(header, text="▶ NiceMCU Media OS", command=self._show_media_tab,
                  bg="#14333b", fg=TEAL, activebackground=PANEL2,
                  activeforeground=TEAL, font=("DejaVu Sans", 10, "bold"),
                  padx=10, pady=4).pack(side="right", pady=(4, 0))
        tk.Label(header, text=" 433 / 868 / 915 MHz · HF 3–30 MHz SSB/CW/FT8 · RTL2832/R828D",
                 bg=BG, fg=MUTED, font=("DejaVu Sans", 11)).pack(side="left", pady=(8, 0))

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL2, foreground=MUTED,
                        padding=(8, 6), font=("DejaVu Sans", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#14333b")],
                  foreground=[("selected", TEAL)])
        style.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                        foreground=TEXT, arrowcolor=TEAL, selectbackground=PANEL2,
                        selectforeground=TEAL)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL2)],
                  foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", PANEL2)],
                  selectforeground=[("readonly", TEAL)])

        tk.Label(self, textvariable=self.status_var, bg=BG, fg=MUTED,
                 font=("DejaVu Sans", 9)).pack(side="bottom", anchor="w", padx=12, pady=(2, 8))
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(4, 0))
        outer_panel, tab_panel = self._scrollable_tab()
        outer_filter, tab_filter = self._scrollable_tab()
        outer_cal, tab_cal = self._scrollable_tab()
        outer_scan, tab_scan = self._scrollable_tab()
        outer_auto, tab_auto = self._scrollable_tab()
        outer_hist, tab_hist = self._scrollable_tab()
        outer_media, tab_media = self._scrollable_tab()
        for outer, label in zip(
                (outer_panel, outer_filter, outer_cal, outer_scan,
                 outer_auto, outer_hist, outer_media), TAB_LABELS):
            self.notebook.add(outer, text=f"  {label}  ")
        self._tab_filter = tab_filter
        self._tab_media_outer = outer_media

        self.canvas = tk.Canvas(tab_panel, height=62, bg=PANEL, highlightthickness=1,
                                highlightbackground="#1d3a44")
        self.canvas.pack(fill="x", pady=6)
        self.canvas.bind("<Configure>", lambda _e: self._draw_map())
        self.canvas.bind("<Button-1>", self._map_click)

        main = tk.Frame(tab_panel, bg=BG)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=0, minsize=262)
        main.columnconfigure(1, weight=1, minsize=368)
        main.columnconfigure(2, weight=1, minsize=430)
        main.rowconfigure(0, weight=1)

        self._build_presets(main)
        self._build_controls(main)
        self._build_results(main)
        self._build_commands(tab_panel)
        self._build_filter(tab_filter)
        self._build_calibration(tab_cal)
        self._build_scan(tab_scan)
        self._build_auto(tab_auto)
        self._build_historial(tab_hist)
        self._build_nicemcu_media(tab_media)

    def _show_media_tab(self):
        """Salta a la pestaña NiceMCU Media OS (botón del encabezado/--media)."""
        outer = getattr(self, "_tab_media_outer", None)
        if outer is not None and hasattr(self, "notebook"):
            self.notebook.select(outer)

    def _build_nicemcu_media(self, parent):
        """Flashear Frijol Media OS en NiceMCU_32S: unzip, SHA, respaldo, esptool."""
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, padx=6, pady=6)
        self._label(frame, "NICEMCU MEDIA OS — JPG / MJPEG / UNZIP en placa",
                    fg=TEAL, font=("DejaVu Sans", 12, "bold")).pack(anchor="w", padx=10, pady=(8, 2))
        self._label(frame, "⚠ Flashear REEMPLAZA Marauder/Bruce. Primero respaldo completo (4 MB).",
                    fg="#ffb347").pack(anchor="w", padx=10)
        self._media_bin = None
        self._media_port = tk.StringVar(value="")
        self._media_log = tk.Text(frame, height=16, bg=PANEL2, fg=TEXT,
                                  font=("DejaVu Sans Mono", 9))
        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", padx=10, pady=6)
        tk.Label(row, text="Puerto:", bg=PANEL, fg=TEXT).pack(side="left")
        ports = nicemcu_media.list_serial_ports() if nicemcu_media else []
        if ports:
            self._media_port.set(ports[0])
        ttk.Combobox(row, textvariable=self._media_port, values=ports,
                     width=18).pack(side="left", padx=6)
        def log(msg):
            self._media_log.insert("end", msg + "\n"); self._media_log.see("end")
        def run(cmd, done):
            log("$ " + " ".join(cmd))
            def work():
                try:
                    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                    self.after(0, log, (p.stdout or "")[-3000:] + (p.stderr or "")[-1000:])
                    self.after(0, done, p.returncode == 0)
                except Exception as e:  # noqa: BLE001
                    self.after(0, log, f"✗ {e}"); self.after(0, done, False)
            threading.Thread(target=work, daemon=True).start()
        def use_included():
            try:
                dest = os.path.join(tempfile.gettempdir(), "frijol-media-os")
                path, sha = nicemcu_media.materialize_included_firmware(dest)
                self._media_bin = path
                log(f"✓ Firmware incluido listo: {path}\n  SHA-256 {sha}")
            except Exception as e:  # noqa: BLE001
                log(f"✗ {e}")
        def unzip_zip():
            zp = filedialog.askopenfilename(title="ZIP de Media OS / media",
                                            filetypes=[("ZIP", "*.zip")])
            if not zp:
                return
            try:
                dest = os.path.join(os.path.dirname(zp),
                                    os.path.splitext(os.path.basename(zp))[0] + "-extraido")
                got = nicemcu_media.safe_extract_zip(zp, dest)
                log(f"✓ Descomprimidos {len(got)} archivos en {dest}")
                for g in got[:30]:
                    log("  " + g)
                found = nicemcu_media.find_merged_bin(dest)
                if found:
                    self._media_bin = found
                    log(f"✓ merged.bin: {found}\n  SHA-256 {nicemcu_media.sha256_file(found)}")
            except Exception as e:  # noqa: BLE001
                log(f"✗ unzip: {e}")
        def backup():
            port = self._media_port.get().strip()
            if not port:
                log("✗ Elige puerto (conecta la NiceMCU por USB)"); return
            dest = filedialog.asksaveasfilename(title="Respaldo flash completo",
                                                defaultextension=".bin",
                                                initialfile="nicemcu-respaldo.bin")
            if not dest:
                return
            run(nicemcu_media.backup_command(port, dest),
                lambda ok: log("✓ Respaldo listo: " + dest if ok else "✗ Respaldo falló"))
        def flash():
            port = self._media_port.get().strip()
            if not port or not self._media_bin:
                log("✗ Falta puerto o firmware (usa el incluido o descomprime un ZIP)"); return
            if not messagebox.askyesno(
                    "Flashear Media OS",
                    f"Se reemplaza el firmware actual (Marauder/Bruce) en {port}.\n"
                    f"Bin: {self._media_bin}\n¿Ya tienes respaldo completo?"):
                return
            run(nicemcu_media.flash_command(port, self._media_bin),
                lambda ok: log("✓ Flasheado. Reinicia la placa." if ok else "✗ Flasheo falló"))
        row2 = tk.Frame(frame, bg=PANEL); row2.pack(fill="x", padx=10, pady=(0, 6))
        for text, fn in (("Firmware incluido (SHA)", use_included),
                         ("Descomprimir ZIP… (unzip)", unzip_zip),
                         ("1) Respaldo completo…", backup),
                         ("2) Flashear Media OS", flash)):
            tk.Button(row2, text=text, command=fn, bg=PANEL2, fg=TEAL,
                      font=("DejaVu Sans", 9, "bold")).pack(side="left", padx=4)
        self._media_log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        if nicemcu_media is None:
            log("✗ Falta panel/nicemcu_media.py junto al panel")
        elif not nicemcu_media.esptool_cmd():
            log("⚠ esptool no encontrado: pip install esptool")

    def _build_presets(self, main):
        frame = tk.Frame(main, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._label(frame, "PRESETS", fg=TEAL, font=("DejaVu Sans", 11, "bold")).pack(
            anchor="w", padx=10, pady=(8, 4))
        canvas = tk.Canvas(frame, bg=PANEL, highlightthickness=0, width=238)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=PANEL)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=(0, 8))
        scroll.pack(side="right", fill="y", pady=(0, 8))
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))
        last_group = None
        for label, freq, mode, group, note in PRESETS:
            if group != last_group:
                self._label(inner, {"ISM": "— ISM / LoRa —", "FT8": "— FT8 (USB) —",
                                    "HF": "— HF SSB/CW —", "AM": "— AM / WFM —"}[group],
                            fg=GROUP_COLORS[group], font=("DejaVu Sans", 9, "bold")).pack(
                    anchor="w", padx=6, pady=(8, 2))
                last_group = group
            tk.Button(inner, text=label, anchor="w", bg=PANEL2, fg=TEXT, relief="flat",
                      activebackground="#1a3542", activeforeground=GROUP_COLORS[group],
                      font=("DejaVu Sans Mono", 9), width=30,
                      command=lambda f=freq, m=mode, n=note: self._preset(f, m, n)).pack(
                fill="x", padx=6, pady=1)

    def _build_controls(self, main):
        frame = tk.Frame(main, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.grid(row=0, column=1, sticky="nsew", padx=(0, 8))
        pad = {"padx": 12, "pady": 3}
        self._label(frame, "SINTONÍA", fg=TEAL, font=("DejaVu Sans", 11, "bold")).pack(
            anchor="w", padx=12, pady=(10, 2))

        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
        self._label(row, "Frecuencia (MHz)").pack(side="left")
        entry = tk.Entry(row, textvariable=self.freq_var, width=14, bg=PANEL2, fg=TEAL,
                         insertbackground=TEAL, relief="flat", font=("DejaVu Sans Mono", 13, "bold"))
        entry.pack(side="right")
        entry.bind("<Return>", lambda _e: self.update_panel())
        entry.bind("<FocusOut>", lambda _e: self.update_panel())

        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
        self._label(row, "Demodulación").pack(side="left")
        mode_box = ttk.Combobox(row, textvariable=self.mode_var, values=list(MODES),
                                state="readonly", width=13)
        mode_box.pack(side="right")
        mode_box.bind("<<ComboboxSelected>>", lambda _e: self.update_panel())

        self._label(frame, "AM: banda aérea/onda corta · NFM: canales estrechos "
                           "VHF/UHF · WFM: FM comercial · SSB: LSB <10, USB ≥10 MHz",
                    fg=MUTED, font=("DejaVu Sans", 9), justify="left",
                    wraplength=340).pack(anchor="w", padx=12)

        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
        self._label(row, "Upconverter HF (MHz)").pack(side="left")
        off_box = ttk.Combobox(row, textvariable=self.offset_var, values=["0", "100", "125"],
                               state="readonly", width=13)
        off_box.pack(side="right")
        off_box.bind("<<ComboboxSelected>>", lambda _e: self.update_panel())

        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
        self._label(row, "Corrección PPM").pack(side="left")
        ppm_entry = tk.Entry(row, textvariable=self.ppm_var, width=14, bg=PANEL2, fg=TEXT,
                             insertbackground=TEAL, relief="flat", font=("DejaVu Sans Mono", 11))
        ppm_entry.pack(side="right")
        ppm_entry.bind("<Return>", lambda _e: self.update_panel())
        ppm_entry.bind("<FocusOut>", lambda _e: self.update_panel())

        self._label(frame, "GANANCIA (sin AGC)", fg=MAGENTA,
                    font=("DejaVu Sans", 11, "bold")).pack(anchor="w", padx=12, pady=(14, 0))
        self._label(frame, "Ajústala mirando el piso de ruido, no al máximo.",
                    fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w", padx=12, pady=(0, 2))
        row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
        self._label(row, "Entorno").pack(side="left")
        env_box = ttk.Combobox(row, textvariable=self.env_var, values=ENVIRONMENTS,
                               state="readonly", width=26)
        env_box.pack(side="right")
        env_box.bind("<<ComboboxSelected>>", lambda _e: self.update_panel())

        self.gain_label = self._label(frame, "", fg=AMBER, font=("DejaVu Sans Mono", 12, "bold"))
        self.gain_label.pack(anchor="w", padx=12)
        slider = tk.Scale(frame, from_=0, to=49.6, resolution=0.1, orient="horizontal",
                          length=340, variable=self.gain_var, bg=PANEL, fg=TEXT,
                          troughcolor=PANEL2, highlightthickness=0, showvalue=False,
                          command=lambda _v: self.update_panel(snap=False))
        slider.pack(fill="x", padx=12)
        slider.bind("<ButtonRelease-1>", lambda _e: self.update_panel(snap=True))
        tk.Button(frame, text="Aplicar ganancia sugerida", bg="#14333b", fg=TEAL, relief="flat",
                  activebackground="#1a4550", command=self._apply_suggested).pack(
            anchor="w", padx=12, pady=4)

        self._label(frame, "MEDICIÓN (opcional, de GQRX)", fg=TEAL,
                    font=("DejaVu Sans", 11, "bold")).pack(anchor="w", padx=12, pady=(12, 2))
        for text, var in (("Piso de ruido (dB)", self.noise_var), ("Pico de señal (dB)", self.peak_var)):
            row = tk.Frame(frame, bg=PANEL); row.pack(fill="x", **pad)
            self._label(row, text).pack(side="left")
            e = tk.Entry(row, textvariable=var, width=14, bg=PANEL2, fg=TEXT,
                         insertbackground=TEAL, relief="flat", font=("DejaVu Sans Mono", 11))
            e.pack(side="right")
            e.bind("<Return>", lambda _e: self.update_panel())
            e.bind("<FocusOut>", lambda _e: self.update_panel())

        self._label(frame, "", textvariable=self.note_var, fg=AMBER, wraplength=330,
                    justify="left", font=("DejaVu Sans", 9)).pack(anchor="w", padx=12, pady=(12, 10))

    def _scrollable_tab(self):
        """Pestaña de deslizamiento: scroll vertical + horizontal con rueda.
        Devuelve (exterior para el notebook, interior para construir)."""
        outer = tk.Frame(self.notebook, bg=BG)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        vbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        hbar = ttk.Scrollbar(outer, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        vbar.pack(side="right", fill="y")
        hbar.pack(side="bottom", fill="x")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>",
                   lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(window, width=max(e.width, 920)))

        def wheel(event, delta):
            if isinstance(event.widget, (tk.Text, tk.Listbox)):
                return  # esos monitores tienen su propio deslizamiento
            canvas.yview_scroll(delta, "units")

        def bind_wheel(_event):
            canvas.bind_all("<MouseWheel>",
                            lambda e: wheel(e, -1 if e.delta > 0 else 1))
            canvas.bind_all("<Button-4>", lambda e: wheel(e, -3))
            canvas.bind_all("<Button-5>", lambda e: wheel(e, 3))
            canvas.bind_all("<Shift-MouseWheel>",
                            lambda e: canvas.xview_scroll(
                                -1 if e.delta > 0 else 1, "units"))

        def unbind_wheel(_event):
            for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>",
                        "<Shift-MouseWheel>"):
                canvas.unbind_all(seq)

        canvas.bind("<Enter>", bind_wheel)
        canvas.bind("<Leave>", unbind_wheel)
        self._tab_canvases = getattr(self, "_tab_canvases", []) + [canvas]
        return outer, inner

    def _with_scrollbar(self, parent, create, **pack_kwargs):
        """Monitor con su propia pestaña de deslizamiento vertical."""
        container = tk.Frame(parent, bg=parent.cget("bg"))
        container.pack(**pack_kwargs)
        widget = create(container)
        bar = ttk.Scrollbar(container, orient="vertical", command=widget.yview)
        widget.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        return widget

    def _color_tags(self, widget):
        for tag, color in MONITOR_COLORS.items():
            widget.tag_configure(tag, foreground=color,
                                 font=("DejaVu Sans Mono", 10, "bold")
                                 if tag in ("comando", "paso", "titulo", "error")
                                 else ("DejaVu Sans Mono", 10))

    def _set_text(self, widget, text):
        """Llena un monitor coloreando cada línea por su tipo."""
        self._color_tags(widget)
        widget.delete("1.0", "end")
        for line in text.splitlines():
            widget.insert("end", line + "\n", classify_line(line))

    @staticmethod
    def _peak_color(snr):
        return "#ff2d96" if snr >= 25 else "#f5b041" if snr >= 18 else \
            "#19e3c2" if snr >= 12 else "#9fe8d8"

    def _append_colored(self, widget, line):
        self._color_tags(widget)
        widget.insert("end", line + "\n", classify_line(line))

    def _build_results(self, main):
        frame = tk.Frame(main, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.grid(row=0, column=2, sticky="nsew")
        self._label(frame, "RECOMENDACIÓN", fg=TEAL, font=("DejaVu Sans", 11, "bold")).pack(
            anchor="w", padx=12, pady=(10, 4))
        self.result = self._with_scrollbar(
            frame, lambda c: tk.Text(c, width=58, height=14, bg=PANEL, fg=TEXT,
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 10), padx=12, pady=4),
            fill="both", expand=True, padx=4, pady=(0, 8))

    def _build_commands(self, parent):
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="x", pady=(8, 4))
        head = tk.Frame(frame, bg=PANEL); head.pack(fill="x", padx=12, pady=(8, 2))
        self._label(head, "COMANDOS PARA LA HP 205 (pegar en terminal; cierra antes lo que use el dongle)",
                    fg=MAGENTA, font=("DejaVu Sans", 10, "bold")).pack(side="left")
        for text, key in (("Copiar rtl_fm", "rtl_fm"), ("Copiar rtl_433", "rtl_433"),
                          ("Copiar barrido", "rtl_power"), ("Copiar todo", None)):
            tk.Button(head, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550",
                      command=lambda k=key: self._copy(k)).pack(side="right", padx=3)
        self.commands = self._with_scrollbar(
            frame, lambda c: tk.Text(c, height=4, width=110, bg="#050c0f", fg="#9fe8d8",
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 9), padx=12, pady=6),
            fill="x", padx=4, pady=(0, 8))

    def _build_filter(self, parent):
        """Pestaña: aislar un sensor/modelo concreto en rtl_433, automático."""
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, pady=6)
        self._label(frame, "AISLAR UN SENSOR EN rtl_433", fg=TEAL,
                    font=("DejaVu Sans", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        self._label(frame,
                    "1) Descubre quién transmite (60 s en JSON) y mira el resumen por modelo/id/channel.   "
                    "2) Busca el número de protocolo de tu modelo con -R help.   "
                    "3) Rellena protocolo/modelo/id/channel y copia el comando ya filtrado.\n"
                    "-R positivo = SOLO esos decodificadores · -R negativo = todos menos esos · "
                    "id/channel aceptan listas (12345,67890 y 1,2) y separan tus unidades "
                    "entre varias del mismo modelo. Usa la frecuencia y ganancia del Panel RF.",
                    fg=MUTED, font=("DejaVu Sans", 10), justify="left",
                    wraplength=900).pack(anchor="w", padx=14, pady=(0, 10))

        grid = tk.Frame(frame, bg=PANEL)
        grid.pack(fill="x", padx=14)
        fields = [
            ("Protocolos -R (ej. 19 o -8,-19)", self.proto_var, 22),
            ("Modelo contiene (ej. Nexus)", self.model_var, 22),
            ("id(s) — ej. 12345,67890", self.sensor_id_var, 20),
            ("channel(s) — ej. 1,2", self.channel_var, 14),
            ("Broker MQTT", self.broker_var, 20),
        ]
        for col, (text, var, width) in enumerate(fields):
            cell = tk.Frame(grid, bg=PANEL)
            cell.grid(row=0, column=col, sticky="w", padx=(0, 14))
            self._label(cell, text, fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w")
            entry = tk.Entry(cell, textvariable=var, width=width, bg=PANEL2, fg=TEAL,
                             insertbackground=TEAL, relief="flat",
                             font=("DejaVu Sans Mono", 12))
            entry.pack(anchor="w", pady=2)
            entry.bind("<KeyRelease>", lambda _e: self._update_filter())
            entry.bind("<FocusOut>", lambda _e: self._update_filter())

        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(10, 4))
        self._label(row, "Salida:").pack(side="left")
        out_box = ttk.Combobox(row, textvariable=self.output_var, state="readonly", width=18,
                               values=["jq (JSON)", "Python", "MQTT", "Home Assistant"])
        out_box.pack(side="left", padx=8)
        out_box.bind("<<ComboboxSelected>>", lambda _e: self._update_filter())
        for text, key in (("Copiar descubrimiento", "descubrimiento"),
                          ("Copiar resumen", "resumen"),
                          ("Copiar -R help", "protocolos"),
                          ("Copiar comando filtrado", "filtrado")):
            tk.Button(row, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550",
                      command=lambda k=key: self._copy_filter(k)).pack(side="right", padx=3)

        self.filter_text = self._with_scrollbar(
            frame, lambda c: tk.Text(c, height=11, width=104, bg="#050c0f", fg="#9fe8d8",
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 10), padx=12, pady=8),
            fill="both", expand=True, padx=10, pady=(4, 12))

    def _update_filter(self):
        if not hasattr(self, "filter_text"):
            return
        freq, _mode, gain, _env, ppm, _off = self._values()
        try:
            cmds = build_rtl433_filter(freq, gain, ppm, self.proto_var.get(),
                                       self.model_var.get(), self.sensor_id_var.get(),
                                       self.channel_var.get(), self.broker_var.get())
        except ValueError as exc:
            self.filter_text.configure(state="normal")
            self._set_text(self.filter_text, f"✗ {exc}")
            self.filter_text.configure(state="disabled")
            self._filter_cmds = {}
            return
        key = {"jq (JSON)": "jq", "Python": "python", "MQTT": "mqtt",
               "Home Assistant": "home_assistant"}.get(self.output_var.get(), "jq")
        cmds["filtrado"] = cmds[key]
        self._filter_cmds = cmds
        warn = ""
        if not (300 <= freq <= 1000):
            warn = ("\n⚠ La frecuencia del panel no es ISM (433/868/915): rtl_433 "
                    "decodifica sensores ISM; elige un preset ISM en el Panel RF.\n")
        text = (f"[1 · protocolos] {cmds['protocolos']}\n\n"
                f"[2 · descubrimiento 60 s] {cmds['descubrimiento']}\n\n"
                f"[3 · resumen] {cmds['resumen']}\n\n"
                f"[4 · filtrado · {self.output_var.get()}] {cmds['filtrado']}\n{warn}")
        self.filter_text.configure(state="normal")
        self._set_text(self.filter_text, text)
        self.filter_text.configure(state="disabled")

    def _copy_filter(self, key):
        cmds = getattr(self, "_filter_cmds", {})
        if key not in cmds:
            self.status_var.set("Corrige los protocolos -R antes de copiar.")
            return
        self.clipboard_clear()
        self.clipboard_append(cmds[key])
        self.status_var.set(f"Copiado ({key}). Pégalo en la terminal de la HP 205.")

    def _build_calibration(self, parent):
        """Pestaña: calibrar -g y medir el piso de ruido sin saturar."""
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, pady=6)
        self._label(frame, "CALIBRAR GANANCIA Y PISO DE RUIDO", fg=TEAL,
                    font=("DejaVu Sans", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        self._label(frame,
                    "Sin AGC: la automática sube de más o se satura cerca de FM/celular y crea "
                    "fantasmas. Ganancia manual moderada = lecturas limpias y repetibles.\n"
                    "1) Lista los pasos reales de tu dongle.  2) Prueba ganancia media-baja y "
                    "media-alta con rtl_power y analiza cada CSV (piso = mediana de bins).  "
                    "3) Mide fino con integración/recorte y confirma con rtl_433 -M level "
                    "(rssi/snr/noise por paquete). Usa frecuencia, ganancia y entorno del Panel RF.",
                    fg=MUTED, font=("DejaVu Sans", 10), justify="left",
                    wraplength=900).pack(anchor="w", padx=14, pady=(0, 8))
        self._label(frame, "Pasos de tu R828D (dB): " +
                    " ".join(f"{g:g}" for g in VALID_GAINS),
                    fg=AMBER, font=("DejaVu Sans Mono", 9), wraplength=900,
                    justify="left").pack(anchor="w", padx=14, pady=(0, 8))

        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 4))
        for text, var in (("Veo fantasmas / todo el espectro salta", self.ghosts_var),
                          ("Pierdo paquetes de un sensor cercano", self.lost_var)):
            tk.Checkbutton(row, text=text, variable=var, bg=PANEL, fg=TEXT,
                           selectcolor=PANEL2, activebackground=PANEL,
                           activeforeground=TEAL,
                           command=self._update_calibration).pack(side="left", padx=(0, 18))
        brow = tk.Frame(frame, bg=PANEL)
        brow.pack(fill="x", padx=14, pady=(0, 4))
        for text, key in (("Copiar lista ganancias", "ganancias"),
                          ("Copiar pruebas", "pruebas"),
                          ("Copiar análisis CSV", "analizar_alta"),
                          ("Copiar medición fina", "fina"),
                          ("Copiar -M level", "nivel_433")):
            tk.Button(brow, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550",
                      command=lambda k=key: self._copy_cal(k)).pack(side="left", padx=(0, 6))

        self.cal_text = self._with_scrollbar(
            frame, lambda c: tk.Text(c, height=12, width=104, bg="#050c0f", fg="#9fe8d8",
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 10), padx=12, pady=8),
            fill="both", expand=True, padx=10, pady=(4, 12))

    def _update_calibration(self):
        if not hasattr(self, "cal_text"):
            return
        freq, _mode, gain, env, ppm, _off = self._values()

        def opt(var):
            try:
                return float(str(var.get()).replace(",", "."))
            except ValueError:
                return None
        cmds = build_calibration(freq, gain, ppm, env)
        cmds["pruebas"] = cmds["prueba_baja"] + "\n" + cmds["prueba_alta"]
        self._cal_cmds = cmds
        advice = calibration_advice(gain, env, noise=opt(self.noise_var),
                                    peak=opt(self.peak_var),
                                    ghosts=self.ghosts_var.get(), lost=self.lost_var.get())
        text = (f"[1 · pasos reales] {cmds['ganancias']}\n\n"
                f"[2a · prueba media-baja {cmds['_g_low']:.1f} dB] {cmds['prueba_baja']}\n"
                f"[2b · prueba media-alta {cmds['_g_high']:.1f} dB] {cmds['prueba_alta']}\n"
                f"[2c · piso de cada prueba] {cmds['analizar_baja']}\n"
                f"                            {cmds['analizar_alta']}\n"
                "     Bien: la señal real crece más que el piso. Mal: todo salta, líneas "
                "falsas repetidas o el piso sube desproporcionado → saturación, baja -g.\n\n"
                f"[3a · medición fina rtl_power] {cmds['fina']}\n"
                f"[3b · nivel por paquete rtl_433] {cmds['nivel_433']}\n\n"
                f"CONSEJO: {advice}")
        self.cal_text.configure(state="normal")
        self._set_text(self.cal_text, text)
        self.cal_text.configure(state="disabled")

    def _copy_cal(self, key):
        cmds = getattr(self, "_cal_cmds", {})
        if key not in cmds:
            return
        self.clipboard_clear()
        self.clipboard_append(cmds[key])
        self.status_var.set(f"Copiado ({key}). Pégalo en la terminal de la HP 205.")

    def _build_scan(self, parent):
        """Pestaña: escaneo automático y selección de frecuencia de escucha."""
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, pady=6)
        self._label(frame, "ESCANEO Y SELECCIÓN DE ESCUCHA", fg=TEAL,
                    font=("DejaVu Sans", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        self._label(frame,
                    "Barre la banda con rtl_power (dongle libre, sin rtl_tcp/GQRX abiertos), "
                    "detecta picos sobre el piso de ruido y los rankea. El espectro se dibuja "
                    "abajo: clic en "
                    "un pico (o en cualquier punto) lo selecciona y «▶ Escuchar seleccionada» "
                    "lo escucha en vivo aquí mismo; doble clic en el espectro escucha directo. "
                    "También puedes cargar un CSV de rtl_power ya guardado.",
                    fg=MUTED, font=("DejaVu Sans", 10), justify="left",
                    wraplength=900).pack(anchor="w", padx=14, pady=(0, 10))

        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 4))
        self._label(row, "Banda:").pack(side="left")
        band_box = ttk.Combobox(row, textvariable=self.scan_band_var, state="readonly",
                                values=list(SCAN_BANDS), width=28)
        band_box.pack(side="left", padx=8)
        band_box.bind("<<ComboboxSelected>>", lambda _e: self._update_scan())
        tk.Checkbutton(row, text="Guardar historial", variable=self.guardar_historial_var,
                       bg=PANEL, fg=TEXT, selectcolor=PANEL2, activebackground=PANEL,
                       activeforeground=TEAL).pack(side="left", padx=(10, 0))
        self._label(row, "Umbral (dB):").pack(side="left", padx=(6, 0))
        thr = tk.Entry(row, textvariable=self.scan_threshold_var, width=6, bg=PANEL2,
                       fg=TEAL, insertbackground=TEAL, relief="flat",
                       font=("DejaVu Sans Mono", 11))
        thr.pack(side="left", padx=6)
        for text, cmd in (("▶ Escanear", self._run_scan),
                          ("🔴 Tiempo real", self._start_live),
                          ("■ Parar vivo", self._stop_live),
                          ("Cargar CSV…", self._load_scan_csv),
                          ("🔓 Liberar dongle", self._liberar_dongle),
                          ("Copiar", lambda: self._copy_scan("comando"))):
            tk.Button(row, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550", command=cmd).pack(side="left", padx=3)

        self._label(frame, "", textvariable=self.scan_status_var, fg=AMBER,
                    font=("DejaVu Sans", 10), wraplength=900, justify="left").pack(
            anchor="w", padx=14, pady=(4, 4))
        self.scan_cmd_label = self._label(frame, "", fg=MUTED,
                                          font=("DejaVu Sans Mono", 9), wraplength=900,
                                          justify="left")
        self.scan_cmd_label.pack(anchor="w", padx=14, pady=(0, 6))

        self.spectrum = tk.Canvas(frame, height=148, bg="#050c0f",
                                  highlightthickness=1, highlightbackground="#1d3a44")
        self.spectrum.pack(fill="x", padx=10, pady=(0, 6))
        self.spectrum.bind("<Button-1>", self._spectrum_click)
        self.spectrum.bind("<Double-Button-1>",
                           lambda e: (self._spectrum_click(e), self._listen_selected()))
        self.spectrum.bind("<Configure>", lambda _e: self._draw_spectrum())
        self.waterfall = tk.Canvas(frame, height=68, bg="#050c0f",
                                   highlightthickness=1, highlightbackground="#1d3a44")
        self.waterfall.pack(fill="x", padx=10, pady=(0, 6))
        self.waterfall.bind("<Configure>", lambda _e: self._draw_waterfall())
        self.peak_list = self._with_scrollbar(
            frame, lambda c: tk.Listbox(c, height=4, bg="#050c0f", fg="#9fe8d8",
                                        selectbackground="#14333b",
                                        selectforeground=TEAL, relief="flat",
                                        font=("DejaVu Sans Mono", 11),
                                        activestyle="none"),
            fill="both", expand=True, padx=10, pady=(0, 6))
        self.peak_list.bind("<Double-Button-1>", lambda _e: self._use_peak())

        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        for text, cmd in (("▶ Escuchar", self._listen_selected),
                          ("■ Parar", self._stop_listen),
                          ("Usar frecuencia seleccionada", self._use_peak),
                          ("Copiar comando de escucha", lambda: self._copy_scan("escucha")),
                          ("▶ Escucha en terminal", self._launch_listen)):
            tk.Button(row, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550", command=cmd).pack(side="left", padx=(0, 6))
        self._label(row, "Segundos (0=continuo):").pack(side="left", padx=(8, 0))
        tk.Entry(row, textvariable=self.listen_seconds_var, width=5, bg=PANEL2, fg=TEAL,
                 insertbackground=TEAL, relief="flat",
                 font=("DejaVu Sans Mono", 11)).pack(side="left", padx=6)
        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 12))
        for text, cmd in (("🔊 Bocinas", self._speaker_deps),
                          ("🔔 Probar", self._test_speakers)):
            tk.Button(row, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550", command=cmd).pack(side="left", padx=(0, 6))
        self._peaks = []
        self._draw_spectrum()

    def _update_scan(self):
        if not hasattr(self, "scan_cmd_label"):
            return
        _freq, _mode, gain, _env, ppm, offset = self._values()
        scan = build_scan(self.scan_band_var.get(), gain, ppm, offset)
        self._scan = scan
        self.scan_cmd_label.configure(text=scan["comando"].replace("\n", " "))

    def _copy_scan(self, key):
        if key == "escucha":
            text = self._listen_command()
            if not text:
                self.status_var.set("Primero escanea y selecciona un pico.")
                return
        else:
            self._update_scan()
            text = self._scan["comando"]
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status_var.set("Copiado. Pégalo en la terminal de la HP 205.")

    def _analyze_scan(self, text, origin):
        try:
            threshold = float(str(self.scan_threshold_var.get()).replace(",", "."))
        except ValueError:
            threshold = 10.0
        points = parse_rtl_power_csv(text)
        if not points:
            self.scan_status_var.set(f"{origin}: no se leyeron bins válidos del CSV.")
            return
        band = SCAN_BANDS[self.scan_band_var.get()]
        floor, peaks, quiet = find_peaks(
            points, threshold_db=threshold,
            min_separation_mhz=max(band[3] * 3, 25) / 1000.0)
        self._peaks = peaks
        self._scan_points = points
        self._scan_floor = floor
        self._scan_quiet = quiet
        self._scan_selected = peaks[0] if peaks else None
        self._draw_spectrum()
        self.peak_list.delete(0, "end")
        for i, peak in enumerate(peaks, 1):
            self.peak_list.insert(
                "end", f"{i:2d}. {peak['freq']:10.4f} MHz   {peak['level']:6.1f} dB   "
                       f"SNR {peak['snr']:5.1f} dB   escucha en {band[2]}")
            self.peak_list.itemconfig("end", foreground=self._peak_color(peak["snr"]))
        if peaks:
            self.peak_list.selection_set(0)
        nota = ""
        if self.guardar_historial_var.get():
            self._anomalias = self._historial().registrar_barrido(
                self.scan_band_var.get(), points, floor, peaks, origen=origin)
            nota = (f" · ⚠ {len(self._anomalias)} anomalía(s) vs línea base"
                    if self._anomalias else " · historial guardado, sin anomalías")
            self._draw_spectrum()
        self.scan_status_var.set(
            f"{origin}: {len(points)} bins · piso de ruido {floor:.1f} dB · "
            f"{len(peaks)} pico(s) sobre +{threshold:g} dB · canal más tranquilo "
            f"{quiet['freq']:.4f} MHz ({quiet['level']:.1f} dB){nota}. "
            "Clic en el espectro para seleccionar; ▶ Escuchar seleccionada para oírla.")

    def _load_scan_csv(self):
        path = filedialog.askopenfilename(
            title="CSV de rtl_power", filetypes=[("CSV", "*.csv"), ("Todos", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                self._analyze_scan(fh.read(), os.path.basename(path))
        except OSError as exc:
            self.scan_status_var.set(f"No se pudo leer el CSV: {exc}")

    def _run_scan(self):
        self._stop_live()
        if not shutil.which("rtl_power"):
            self.scan_status_var.set(
                "rtl_power no está en esta máquina: copia el comando y córrelo en la HP 205, "
                "o carga el CSV resultante con «Cargar CSV…».")
            return
        _freq, _mode, gain, _env, ppm, offset = self._values()
        scan = build_scan(self.scan_band_var.get(), gain, ppm, offset)
        lo, hi, _m, bin_khz = SCAN_BANDS[self.scan_band_var.get()]
        shift = offset if hi < 30 else 0
        out = os.path.join(tempfile.gettempdir(), "panel_rf_escaneo.csv")
        argv = ["rtl_power", "-f", f"{lo + shift:.3f}M:{hi + shift:.3f}M:{bin_khz}k",
                "-g", f"{gain:.1f}", "-p", f"{ppm:.0f}", "-c", "20%", "-1", out]
        self.scan_status_var.set(f"Escaneando {self.scan_band_var.get()}… "
                                 "(dongle libre; puede tardar según el ancho)")

        def work():
            try:
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=300)
                if proc.returncode != 0:
                    msg = (proc.stderr or proc.stdout or "error").strip().splitlines()
                    self._pending_ui.append(lambda: self.scan_status_var.set(
                        "rtl_power falló: " + (msg[-1] if msg else "sin detalle") +
                        " (¿dongle ocupado por rtl_tcp/GQRX?)"))
                    return
                with open(out, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                self._pending_ui.append(lambda: self._analyze_scan(text, "Escaneo"))
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._pending_ui.append(
                    lambda exc=exc: self.scan_status_var.set(f"Escaneo detenido: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _selected_peak(self):
        if self._scan_selected:
            return self._scan_selected
        sel = self.peak_list.curselection()
        if sel and sel[0] < len(self._peaks):
            return self._peaks[sel[0]]
        return self._peaks[0] if self._peaks else None

    def _listen_command(self):
        peak = self._selected_peak()
        if not peak:
            return ""
        _freq, _mode, gain, _env, ppm, offset = self._values()
        mode = SCAN_BANDS[self.scan_band_var.get()][2]
        cmds = build_commands(peak["freq"], mode, gain, ppm, offset)
        return cmds.get("rtl_433") if 300 <= peak["freq"] <= 1000 and mode == "AM" \
            else cmds["rtl_fm"]

    def _use_peak(self):
        peak = self._selected_peak()
        if not peak:
            self.status_var.set("Primero escanea y selecciona un pico.")
            return
        mode = SCAN_BANDS[self.scan_band_var.get()][2]
        self._preset(round(peak["freq"], 4), mode,
                     f"Pico del escaneo: {peak['level']:.1f} dB, SNR {peak['snr']:.1f} dB.")
        self.notebook.select(0)
        self.status_var.set(f"Sintonizado {peak['freq']:.4f} MHz en {mode}. "
                            "Comando de escucha listo abajo.")

    def _launch_listen(self):
        cmd = self._listen_command()
        if not cmd:
            self.status_var.set("Primero escanea y selecciona un pico.")
            return
        self._use_peak()
        for term in ("gnome-terminal", "xfce4-terminal", "konsole", "xterm"):
            if shutil.which(term):
                shell = f"{cmd}; echo; echo '— escucha terminada, Enter para cerrar —'; read"
                args = [term, "--", "bash", "-lc", shell] if term != "xterm" \
                    else [term, "-e", "bash", "-lc", shell]
                try:
                    subprocess.Popen(args)
                    self.status_var.set(f"Escucha lanzada en {term}: {cmd}")
                    return
                except OSError:
                    break
        self.clipboard_clear()
        self.clipboard_append(cmd)
        self.status_var.set("Sin terminal gráfica detectada: comando copiado, pégalo en tu terminal.")

    # -- visualización del escaneo y escucha en vivo ---------------------------
    def _draw_spectrum(self):
        if not hasattr(self, "spectrum"):
            return
        canvas = self.spectrum
        canvas.delete("all")
        width = max(canvas.winfo_width(), 400)
        height = max(canvas.winfo_height(), 120)
        if not self._scan_points:
            canvas.create_text(width / 2, height / 2, fill=MUTED,
                               font=("DejaVu Sans", 11),
                               text="Sin escaneo todavía: ▶ Escanear ahora o Cargar CSV…")
            return
        coords, lo_f, hi_f, lo_db, hi_db = spectrum_geometry(
            self._scan_points, width, height, self._scan_floor)
        x0, x1, y0, y1 = 56, width - 16, 18, height - 34

        def y_of(db):
            return y1 - (db - lo_db) / (hi_db - lo_db) * (y1 - y0)

        def x_of(freq):
            return x0 + (freq - lo_f) / (hi_f - lo_f) * (x1 - x0)

        for i in range(5):  # rejilla horizontal + etiquetas dB
            db = lo_db + (hi_db - lo_db) * i / 4
            y = y_of(db)
            canvas.create_line(x0, y, x1, y, fill="#12303a")
            canvas.create_text(x0 - 6, y, anchor="e", fill=MUTED,
                               font=("DejaVu Sans Mono", 9), text=f"{db:.0f}")
        for i in range(6):  # etiquetas de frecuencia
            freq = lo_f + (hi_f - lo_f) * i / 5
            canvas.create_text(x_of(freq), y1 + 14, fill=MUTED,
                               font=("DejaVu Sans Mono", 9),
                               text=f"{freq:.3f}" if hi_f - lo_f < 5 else f"{freq:.1f}")
        canvas.create_text(x1 - 2, y1 + 26, anchor="e", fill=MUTED,
                           font=("DejaVu Sans", 9), text="MHz")
        if self._scan_floor is not None:  # piso de ruido
            y = y_of(self._scan_floor)
            canvas.create_line(x0, y, x1, y, fill=AMBER, dash=(4, 3))
            canvas.create_text(x1 - 4, y - 8, anchor="e", fill=AMBER,
                               font=("DejaVu Sans", 9),
                               text=f"piso {self._scan_floor:.1f} dB")
        step = max(1, len(coords) // max(1, (x1 - x0)))
        flat = [c for xy in coords[::step] for c in xy]
        if len(flat) >= 4:
            canvas.create_line(*flat, fill=TEAL, width=1)
        if self._scan_quiet:  # canal más tranquilo
            x = x_of(self._scan_quiet["freq"])
            canvas.create_line(x, y0, x, y1, fill="#2e7d6b", dash=(2, 4))
            canvas.create_text(x + 3, y0 + 6, anchor="w", fill="#2e7d6b",
                               font=("DejaVu Sans", 9), text="tranquilo")
        for peak in self._peaks[:8]:  # picos rankeados
            x, y = x_of(peak["freq"]), y_of(peak["level"])
            canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=AMBER, outline="")
            canvas.create_text(x, y - 12, fill=AMBER, font=("DejaVu Sans Mono", 9),
                               text=f"{peak['freq']:.4f}")
        for a in getattr(self, "_anomalias", []):  # anomalías vs línea base
            x = x_of(a["freq"])
            canvas.create_line(x, y0, x, y1, fill="#ff2d96", dash=(3, 3))
            canvas.create_text(x, y1 - 10, fill="#ff2d96",
                               font=("DejaVu Sans", 10, "bold"), text="⚠")
        if self._scan_selected:  # selección actual
            sel = self._scan_selected
            x = x_of(sel["freq"])
            canvas.create_line(x, y0, x, y1, fill=MAGENTA, width=2)
            canvas.create_text(x, y0 - 8, fill=MAGENTA,
                               font=("DejaVu Sans Mono", 10, "bold"),
                               text=f"{sel['freq']:.4f} MHz · {sel['level']:.1f} dB")

    def _spectrum_click(self, event):
        if not self._scan_points:
            return
        width = max(self.spectrum.winfo_width(), 400)
        lo_f, hi_f = self._scan_points[0][0], self._scan_points[-1][0]
        freq = freq_at_x(event.x, width, lo_f, hi_f)
        tolerance = (hi_f - lo_f) * 0.015
        peak = min(self._peaks, key=lambda p: abs(p["freq"] - freq), default=None)
        if peak and abs(peak["freq"] - freq) <= tolerance:
            self._scan_selected = peak
        else:
            nearest = min(self._scan_points, key=lambda pt: abs(pt[0] - freq))
            floor = self._scan_floor if self._scan_floor is not None else nearest[1]
            self._scan_selected = {"freq": nearest[0], "level": nearest[1],
                                   "snr": nearest[1] - floor}
        sel = self._scan_selected
        mode = SCAN_BANDS[self.scan_band_var.get()][2]
        self.scan_status_var.set(
            f"Seleccionada {sel['freq']:.4f} MHz · {sel['level']:.1f} dB · "
            f"SNR {sel['snr']:.1f} dB · escucha en {mode}. "
            "▶ Escuchar seleccionada para oírla en vivo.")
        self._draw_spectrum()

    def _listen_selected(self):
        self._stop_live()
        peak = self._selected_peak()
        if not peak:
            self.scan_status_var.set("Primero escanea (o carga un CSV) y selecciona "
                                     "una frecuencia en el espectro.")
            return
        if self._listen_proc is not None:
            self._stop_listen()
        _freq, _mode, gain, _env, ppm, offset = self._values()
        mode = SCAN_BANDS[self.scan_band_var.get()][2]
        argv = build_listen_argv(peak["freq"], mode, gain, ppm, offset)
        if not shutil.which(argv[0]):
            self.scan_status_var.set(
                f"{argv[0]} no está en esta máquina: copia el comando de escucha y "
                "córrelo en la HP 205.")
            return
        try:
            seconds = int(float(self.listen_seconds_var.get()))
        except ValueError:
            seconds = 30
        self._listen_proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, start_new_session=True)
        if argv[0] == "rtl_433":
            self.scan_status_var.set(
                f"Escuchando sensores en {peak['freq']:.4f} MHz con rtl_433… "
                "los mensajes salen aquí. ■ Parar escucha para detener.")

            def read_events(proc=self._listen_proc):
                for line in proc.stdout:
                    text = line.strip()
                    if text:
                        self._pending_ui.append(
                            lambda t=text: self.scan_status_var.set("rtl_433: " + t[:180]))

            threading.Thread(target=read_events, daemon=True).start()
        elif build_speaker_sink():
            sink_argv = build_speaker_sink()
            self._listen_sink = subprocess.Popen(
                sink_argv, stdin=self._listen_proc.stdout,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.scan_status_var.set(
                f"▶ Escuchando {peak['freq']:.4f} MHz en {mode} "
                f"vía {sink_argv[0]}… ■ Parar escucha para detener.")
        else:
            self._stop_listen()
            self.scan_status_var.set(
                "Sin salida de bocinas (play/paplay/aplay): pulsa «🔊 Dependencias "
                "bocinas» para el comando de instalación.")
            return
        if seconds > 0:
            self.after(seconds * 1000, self._listen_timeout)

    def _listen_timeout(self):
        if self._listen_proc is not None:
            self._stop_listen()
            self.scan_status_var.set("Escucha terminada (tiempo cumplido). "
                                     "Selecciona otra frecuencia o escucha de nuevo.")

    def _stop_listen(self):
        if self._listen_proc is not None:
            try:
                os.killpg(self._listen_proc.pid, 15)
            except (ProcessLookupError, PermissionError):
                self._listen_proc.terminate()
            self._listen_proc = None
        if self._listen_sink is not None:
            self._listen_sink.terminate()
            self._listen_sink = None

    def _load_scan_result(self, ctx):
        """Trae el escaneo de una receta a la visualización de esta pestaña."""
        if not ctx.get("puntos"):
            return False
        self._scan_points = ctx["puntos"]
        self._scan_floor = ctx.get("piso_ruido")
        self._scan_quiet = ctx.get("canal_tranquilo")
        self._peaks = ctx.get("picos", [])
        self._scan_selected = next(
            (p for p in self._peaks if abs(p["freq"] - ctx["freq"]) < 0.01),
            self._peaks[0] if self._peaks else None)
        self.peak_list.delete(0, "end")
        for i, peak in enumerate(self._peaks, 1):
            self.peak_list.insert(
                "end", f"{i:2d}. {peak['freq']:10.4f} MHz   {peak['level']:6.1f} dB   "
                       f"SNR {peak['snr']:5.1f} dB   escucha en {ctx['mode']}")
            self.peak_list.itemconfig("end", foreground=self._peak_color(peak["snr"]))
        self.scan_status_var.set(
            f"Escaneo de la receta {ctx.get('receta')}: piso "
            f"{self._scan_floor:.1f} dB · {len(self._peaks)} pico(s). "
            "Clic en el espectro y ▶ Escuchar seleccionada.")
        self._draw_spectrum()
        return True

    # -- tiempo real (espectro vivo + cascada) y bocinas ------------------------
    def _start_live(self):
        if self._live_thread is not None and self._live_thread.is_alive():
            self.scan_status_var.set("El tiempo real ya está corriendo.")
            return
        if not shutil.which("rtl_power"):
            self.scan_status_var.set(
                "rtl_power no está en esta máquina: el tiempo real corre en la HP 205 "
                "con el dongle libre.")
            return
        self._stop_listen()
        self._live_stop.clear()
        self._waterfall = []
        self.guardar_historial_var = tk.BooleanVar(value=True)
        self._anomalias = []
        self._live_count = 0
        band_label = self.scan_band_var.get()
        _freq, _mode, gain, _env, ppm, offset = self._values()
        lo, hi, _m, bin_khz = SCAN_BANDS[band_label]
        shift = offset if hi < 30 else 0
        out = os.path.join(tempfile.gettempdir(), "panel_rf_vivo.csv")
        argv = ["rtl_power", "-f", f"{lo + shift:.3f}M:{hi + shift:.3f}M:{bin_khz}k",
                "-g", f"{gain:.1f}", "-p", f"{ppm:.0f}", "-c", "20%", "-1", out]
        self.scan_status_var.set(f"🔴 Tiempo real {band_label}: barriendo en vivo… "
                                 "clic en un pico y ▶ Escuchar (eso para el vivo).")

        def work():
            while not self._live_stop.is_set():
                try:
                    proc = subprocess.run(argv, capture_output=True, text=True,
                                          timeout=300)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self._pending_ui.append(
                        lambda exc=exc: self.scan_status_var.set(
                            f"Tiempo real detenido: {exc}"))
                    return
                if proc.returncode != 0:
                    msg = (proc.stderr or proc.stdout or "error").strip().splitlines()
                    self._pending_ui.append(lambda: self.scan_status_var.set(
                        "rtl_power falló en vivo: " + (msg[-1] if msg else "sin detalle") +
                        " (¿dongle ocupado por rtl_tcp/GQRX?)"))
                    return
                try:
                    with open(out, encoding="utf-8", errors="replace") as fh:
                        points = parse_rtl_power_csv(fh.read())
                except OSError:
                    points = []
                if shift:
                    points = [(f - shift, v) for f, v in points]
                if points:
                    self._pending_ui.append(
                        lambda pts=points: self._analyze_live(pts, band_label))

        self._live_thread = threading.Thread(target=work, daemon=True)
        self._live_thread.start()

    def _stop_live(self):
        self._live_stop.set()

    def _analyze_live(self, points, band_label):
        try:
            threshold = float(str(self.scan_threshold_var.get()).replace(",", "."))
        except ValueError:
            threshold = 10.0
        band = SCAN_BANDS[band_label]
        floor, peaks, quiet = find_peaks(
            points, threshold_db=threshold,
            min_separation_mhz=max(band[3] * 3, 25) / 1000.0)
        selected_freq = self._scan_selected["freq"] if self._scan_selected else None
        self._scan_points = points
        self._scan_floor = floor
        self._scan_quiet = quiet
        self._peaks = peaks
        if selected_freq is not None:  # conservar la selección entre barridos
            nearest = min(points, key=lambda pt: abs(pt[0] - selected_freq))
            self._scan_selected = {"freq": nearest[0], "level": nearest[1],
                                   "snr": nearest[1] - floor}
        elif peaks:
            self._scan_selected = peaks[0]
        self._waterfall.append([v for _f, v in points])
        self._waterfall = self._waterfall[-48:]
        self.peak_list.delete(0, "end")
        for i, peak in enumerate(peaks, 1):
            self.peak_list.insert(
                "end", f"{i:2d}. {peak['freq']:10.4f} MHz   {peak['level']:6.1f} dB   "
                       f"SNR {peak['snr']:5.1f} dB   escucha en {band[2]}")
            self.peak_list.itemconfig("end", foreground=self._peak_color(peak["snr"]))
        top = f" · pico {peaks[0]['freq']:.4f} MHz SNR {peaks[0]['snr']:.1f} dB" \
            if peaks else ""
        self._live_count += 1
        if self.guardar_historial_var.get() and self._live_count % 10 == 1:
            self._anomalias = self._historial().registrar_barrido(
                band_label, points, floor, peaks, origen="tiempo-real")
        nota = f" · ⚠ {len(self._anomalias)} anomalía(s)" if self._anomalias else ""
        self.scan_status_var.set(
            f"🔴 En vivo {band_label} · {time.strftime('%H:%M:%S')} · piso "
            f"{floor:.1f} dB · {len(peaks)} pico(s){top}{nota}")
        self._draw_spectrum()
        self._draw_waterfall()

    def _draw_waterfall(self):
        if not hasattr(self, "waterfall"):
            return
        canvas = self.waterfall
        canvas.delete("all")
        width = max(canvas.winfo_width(), 400)
        height = max(canvas.winfo_height(), 60)
        if not self._waterfall or self._scan_floor is None:
            canvas.create_text(width / 2, height / 2, fill=MUTED,
                               font=("DejaVu Sans", 10),
                               text="Cascada: 🔴 Tiempo real la llena barrido a barrido")
            return
        rows = self._waterfall
        row_h = height / max(len(rows), 1)
        cols = min(len(rows[-1]), 220)
        col_w = (width - 72) / cols
        for r, levels in enumerate(rows):
            y = height - (r + 1) * row_h  # lo más nuevo abajo
            step = len(levels) / cols
            for c in range(cols):
                level = levels[min(len(levels) - 1, int(c * step))]
                x = 56 + c * col_w
                canvas.create_rectangle(
                    x, y, x + col_w + 1, y + row_h + 1,
                    fill=waterfall_color(level, self._scan_floor), outline="")
        canvas.create_text(52, 10, anchor="e", fill=MUTED,
                           font=("DejaVu Sans", 9), text="antes")
        canvas.create_text(52, height - 10, anchor="e", fill=MUTED,
                           font=("DejaVu Sans", 9), text="ahora")

    def _speaker_deps(self):
        lines = ["Dependencias de bocinas / escucha:"]
        for tool, pkg, use, ok in speaker_dependencies():
            lines.append(f"{'✓' if ok else '✗'} {tool} ({pkg}) — {use}")
        sink = build_speaker_sink()
        lines.append("")
        lines.append("Salida que usará el panel: " +
                     (sink[0] if sink else "ninguna — instala las dependencias"))
        lines.append("")
        lines.append("Instalar en la HP 205:")
        lines.append(SPEAKER_INSTALL)
        lines.append("")
        lines.append("Ver tus salidas: pactl list short sinks · "
                      "volumen: alsamixer / pavucontrol")
        self.clipboard_clear()
        self.clipboard_append(SPEAKER_INSTALL)
        messagebox.showinfo("Dependencias de bocinas", "\n".join(lines))
        self.scan_status_var.set("Comando de instalación de bocinas copiado.")

    def _test_speakers(self):
        if shutil.which("play"):
            subprocess.Popen(["play", "-q", "-n", "synth", "1", "sine", "880",
                              "gain", "-12"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.scan_status_var.set("🔔 Tono 880 Hz por play (sox)… ¿se oyó?")
        elif shutil.which("speaker-test"):
            subprocess.Popen(["speaker-test", "-t", "sine", "-f", "880", "-l", "1"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.scan_status_var.set("🔔 Tono 880 Hz por speaker-test… ¿se oyó?")
        else:
            self.scan_status_var.set(
                "Sin play ni speaker-test: pulsa «🔊 Dependencias bocinas».")

    # -- historial y anomalías ---------------------------------------------------
    def _historial(self):
        salida = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capturas")
        return HistorialRF(historial_path(salida))

    def _build_historial(self, parent):
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, pady=6)
        self._label(frame, "HISTORIAL Y ANOMALÍAS VS LÍNEA BASE", fg=TEAL,
                    font=("DejaVu Sans", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        self._label(frame,
                    "Cada escaneo y cada 10 barridos en vivo se guardan en "
                    "capturas/historial_rf.sqlite. La línea base aprende el nivel típico "
                    "por bin (desde 3 muestras juzga): ⚠ salto = un emisor subió ≥12 dB "
                    "sobre su base, nuevo = pico fuerte donde no había nada, "
                    "desapareció = un emisor fuerte de la base ya no está. "
                    "Las anomalías se marcan en el espectro de Escaneo y escucha.",
                    fg=MUTED, font=("DejaVu Sans", 10), justify="left",
                    wraplength=900).pack(anchor="w", padx=14, pady=(0, 10))
        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 6))
        self._label(row, "Banda:").pack(side="left")
        ttk.Combobox(row, textvariable=self.scan_band_var, state="readonly",
                     values=list(SCAN_BANDS), width=28).pack(side="left", padx=8)
        for text, cmd in (("↻ Actualizar historial", self._refresh_historial),
                          ("🗑 Borrar historial de la banda", self._clear_historial)):
            tk.Button(row, text=text, bg="#14333b", fg=TEAL, relief="flat",
                      activebackground="#1a4550", command=cmd).pack(side="left", padx=3)
        self.hist_status_var = tk.StringVar(value="Sin actualizar todavía.")
        self._label(frame, "", textvariable=self.hist_status_var, fg=AMBER,
                    font=("DejaVu Sans", 10), wraplength=900, justify="left").pack(
            anchor="w", padx=14, pady=(0, 4))
        self._label(frame, "OCUPACIÓN POR HORA (picos guardados: hora × frecuencia)",
                    fg=MAGENTA, font=("DejaVu Sans", 10, "bold")).pack(
            anchor="w", padx=14, pady=(4, 2))
        self.heatmap = tk.Canvas(frame, height=140, bg="#050c0f",
                                 highlightthickness=1, highlightbackground="#1d3a44")
        self.heatmap.pack(fill="x", padx=10, pady=(0, 6))
        self.heatmap.bind("<Configure>", lambda _e: self._draw_heatmap())
        self._label(frame, "ANOMALÍAS RECIENTES", fg=MAGENTA,
                    font=("DejaVu Sans", 10, "bold")).pack(anchor="w", padx=14, pady=(4, 2))
        self.anomalia_list = self._with_scrollbar(
            frame, lambda c: tk.Listbox(c, height=5, bg="#050c0f", fg="#ffb3d9",
                                        selectbackground="#14333b",
                                        selectforeground=MAGENTA, relief="flat",
                                        font=("DejaVu Sans Mono", 10),
                                        activestyle="none"),
            fill="both", expand=True, padx=10, pady=(0, 6))
        self.anomalia_list.bind("<Double-Button-1>", self._use_anomalia)
        self.hist_text = self._with_scrollbar(
            frame, lambda c: tk.Text(c, height=5, width=104, bg="#050c0f", fg="#9fe8d8",
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 10), padx=12, pady=8),
            fill="x", padx=10, pady=(0, 12))
        self._hist_anomalias = []
        self._refresh_historial()

    def _refresh_historial(self):
        if not hasattr(self, "hist_status_var"):
            return
        banda = self.scan_band_var.get()
        hist = self._historial()
        resumen = hist.resumen(banda)
        self._hist_anomalias = hist.anomalias_recientes(banda, 50)
        self._anomalias = self._hist_anomalias[:20]
        self.hist_status_var.set(
            f"{banda}: {resumen['barridos']} barrido(s) guardado(s) · línea base "
            f"{resumen['bins_base']} bins (hasta {resumen['muestras_max']} muestras) · "
            f"{resumen['anomalias']} anomalía(s) en total. "
            + ("La base aún aprende: hacen falta 3 barridos para juzgar."
               if resumen["muestras_max"] < 3 else
               "Doble clic en una anomalía para sintonizarla."))
        self.anomalia_list.delete(0, "end")
        for a in self._hist_anomalias:
            self.anomalia_list.insert(
                "end", f"⚠ {a['fecha']}  {a['tipo']:11s} {a['freq']:10.4f} MHz  "
                       f"{a['nivel']:6.1f} dB  vs base {a['base_nivel']:6.1f} dB  "
                       f"Δ {a['delta']:+6.1f} dB  SNR {a['snr']:.1f}")
            self.anomalia_list.itemconfig(
                "end", foreground={"salto": "#ff2d96", "nuevo": "#f5b041",
                                   "desaparecio": "#ff2d6b"}.get(a["tipo"], "#ff7ac3"))
        lines = [f"Historial {banda}: {resumen['desde']} → {resumen['hasta']}",
                 "Frecuencias más vistas:"]
        for top in resumen["top"]:
            lines.append(f"  {top['freq']:.4f} MHz · x{top['veces']} · "
                         f"máx {top['nivel_max']:.1f} dB")
        if not resumen["top"]:
            lines.append("  (sin picos todavía: escanea con «Guardar historial» activo)")
        self.hist_text.configure(state="normal")
        self._set_text(self.hist_text, "\n".join(lines))
        self.hist_text.configure(state="disabled")
        self._draw_heatmap()
        self._draw_spectrum()

    def _draw_heatmap(self):
        if not hasattr(self, "heatmap"):
            return
        canvas = self.heatmap
        canvas.delete("all")
        width = max(canvas.winfo_width(), 400)
        height = max(canvas.winfo_height(), 100)
        banda = self.scan_band_var.get()
        heat = self._historial().ocupacion_por_hora(banda)
        lo, hi, _mode, _bin = SCAN_BANDS[banda]
        x0, x1, y0, y1 = 46, width - 16, 14, height - 30
        for hora in range(24):
            y = y0 + (y1 - y0) * hora / 24
            if hora % 3 == 0:
                canvas.create_text(x0 - 6, y + 4, anchor="e", fill=MUTED,
                                   font=("DejaVu Sans Mono", 9), text=f"{hora:02d}h")
            canvas.create_line(x0, y, x1, y, fill="#0d242e")
        for i in range(6):
            freq = lo + (hi - lo) * i / 5
            x = x0 + (x1 - x0) * i / 5
            canvas.create_text(x, y1 + 14, fill=MUTED,
                               font=("DejaVu Sans Mono", 9),
                               text=f"{freq:.3f}" if hi - lo < 5 else f"{freq:.1f}")
        if not heat:
            canvas.create_text(width / 2, height / 2, fill=MUTED,
                               font=("DejaVu Sans", 11),
                               text="Sin picos guardados en esta banda todavía")
            return
        max_veces = max(heat.values())
        cell_h = (y1 - y0) / 24
        for (hora, freq), veces in heat.items():
            x = x0 + (freq - lo) / (hi - lo) * (x1 - x0)
            y = y0 + (y1 - y0) * hora / 24
            intensidad = -70 + 35 * (veces / max_veces)
            canvas.create_rectangle(x - 3, y, x + 3, y + cell_h,
                                    fill=waterfall_color(intensidad, -70),
                                    outline="")

    def _use_anomalia(self, _event=None):
        sel = self.anomalia_list.curselection()
        if not sel or sel[0] >= len(self._hist_anomalias):
            return
        a = self._hist_anomalias[sel[0]]
        mode = SCAN_BANDS[self.scan_band_var.get()][2]
        self._preset(round(a["freq"], 4), mode,
                     f"Anomalía {a['tipo']} del {a['fecha']}: Δ {a['delta']:+.1f} dB.")
        self.notebook.select(0)

    def _clear_historial(self):
        banda = self.scan_band_var.get()
        if not messagebox.askyesno(
                "Borrar historial",
                f"¿Borrar barridos, línea base y anomalías de {banda}?"):
            return
        self._historial().borrar_banda(banda)
        self._anomalias = []
        self._refresh_historial()

    def _build_auto(self, parent):
        """Pestaña Automatización (Fase 1): recetas con log, paro y dry-run."""
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1, highlightbackground="#1d3a44")
        frame.pack(fill="both", expand=True, pady=6)
        self._label(frame, "AUTOMATIZACIÓN — RECETAS", fg=TEAL,
                    font=("DejaVu Sans", 14, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        self._label(frame,
                    "El motor ejecuta la receta paso a paso con los valores del Panel RF "
                    "(frecuencia, ganancia, entorno, PPM, banda de escaneo y filtro rtl_433). "
                    "Solo recepción, un dongle = una tarea, paro limpio. "
                    "Dry-run usa datos sintéticos sin tocar el dongle. "
                    "Sin ventana: python3 panel/panel_rf_tkinter.py --auto <receta> [--dry-run]",
                    fg=MUTED, font=("DejaVu Sans", 10), justify="left",
                    wraplength=900).pack(anchor="w", padx=14, pady=(0, 10))
        row = tk.Frame(frame, bg=PANEL)
        row.pack(fill="x", padx=14, pady=(0, 4))
        self._label(row, "Receta:").pack(side="left")
        recipe_box = ttk.Combobox(row, textvariable=self.recipe_var, state="readonly",
                                  values=list(RECIPES), width=26)
        recipe_box.pack(side="left", padx=8)
        recipe_box.bind("<<ComboboxSelected>>", lambda _e: self._auto_describe())
        tk.Checkbutton(row, text="Dry-run (sin dongle)", variable=self.dry_run_var,
                       bg=PANEL, fg=TEXT, selectcolor=PANEL2, activebackground=PANEL,
                       activeforeground=TEAL).pack(side="left", padx=8)
        tk.Button(row, text="▶ Ejecutar receta", bg="#14333b", fg=TEAL, relief="flat",
                  activebackground="#1a4550", command=self._run_recipe).pack(side="left", padx=3)
        tk.Button(row, text="■ Parar", bg="#3b1428", fg=MAGENTA, relief="flat",
                  activebackground="#501a35", command=self._stop_recipe).pack(side="left", padx=3)
        tk.Button(row, text="🔓 Liberar dongle", bg="#14333b", fg=AMBER, relief="flat",
                  activebackground="#1a4550",
                  command=self._liberar_dongle).pack(side="left", padx=3)
        tk.Button(row, text="Copiar comando CLI", bg="#14333b", fg=TEAL, relief="flat",
                  activebackground="#1a4550", command=self._copy_auto_cli).pack(side="left", padx=3)
        tk.Button(row, text="📈 Ver escaneo / escuchar", bg="#14333b", fg=TEAL, relief="flat",
                  activebackground="#1a4550", command=self._view_recipe_scan).pack(side="left", padx=3)
        self._label(frame,
                    "Colores del monitor:  comando ejecutado · paso en curso · "
                    "✓ realizado · ⚠ alerta · anomalía · ✗ error",
                    fg=MUTED, font=("DejaVu Sans", 9)).pack(anchor="w", padx=14, pady=(0, 2))
        self.auto_desc = self._label(frame, "", fg=AMBER, font=("DejaVu Sans", 10),
                                     wraplength=900, justify="left")
        self.auto_desc.pack(anchor="w", padx=14, pady=(4, 2))
        self._label(frame, "", textvariable=self.auto_status_var, fg=MUTED,
                    font=("DejaVu Sans", 10)).pack(anchor="w", padx=14, pady=(0, 4))
        self.auto_log = self._with_scrollbar(
            frame, lambda c: tk.Text(c, height=13, width=104, bg="#050c0f", fg="#9fe8d8",
                                     relief="flat", wrap="word",
                                     font=("DejaVu Sans Mono", 10), padx=12, pady=8),
            fill="both", expand=True, padx=10, pady=(0, 12))
        self._runner = None
        self._auto_queue = []
        self._auto_describe()
        self.after(150, self._poll_ui)

    def _auto_describe(self):
        if hasattr(self, "auto_desc"):
            self.auto_desc.configure(
                text=RECIPES[self.recipe_var.get()]["descripcion"])

    def _auto_context(self):
        freq, mode, gain, env, ppm, offset = self._values()
        return {"freq": freq, "mode": mode, "gain": gain, "env": env, "ppm": ppm,
                "offset": offset, "banda": self.scan_band_var.get(),
                "protocolos": self.proto_var.get(), "model": self.model_var.get(),
                "ids": self.sensor_id_var.get(), "canales": self.channel_var.get(),
                "broker": self.broker_var.get()}

    def _liberar_dongle(self):
        self._stop_live()
        holders = dongle_holders()
        if not holders:
            messagebox.showinfo("Dongle libre",
                                "Ningún proceso ocupa el dongle. ✅")
            return
        detalle = "\n".join(f"• {h['nombre']} (PID {h['pid']})" for h in holders)
        if not messagebox.askyesno(
                "Liberar dongle",
                f"Estos procesos ocupan el dongle:\n{detalle}\n\n"
                "¿Cerrarlos para liberar el dongle?"):
            return
        cerrados = liberar_dongle(holders)
        self.after(600, lambda: messagebox.showinfo(
            "Dongle liberado",
            "Cerrados: " + ", ".join(h["nombre"] for h in cerrados)
            + "\nYa puedes escanear o correr la receta."))

    def _run_recipe(self):
        self._stop_live()
        if self._runner is not None:
            self.auto_status_var.set("Ya hay una receta en curso; párala primero.")
            return
        name = self.recipe_var.get()
        recipe = {"nombre": name, **RECIPES[name]}
        salida = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capturas")
        self._runner = RecipeRunner(self._auto_context(),
                                    dry_run=self.dry_run_var.get(),
                                    log=self._auto_queue.append, salida=salida)
        self.auto_status_var.set(f"Ejecutando {name}…")
        self._drain_auto_log()

        def work():
            result = self._runner.run(recipe)
            self._pending_ui.append(lambda: self._recipe_done(result))

        threading.Thread(target=work, daemon=True).start()

    def _poll_ui(self):
        self._drain_auto_log()
        while self._pending_ui:
            self._pending_ui.pop(0)()
        self.after(150, self._poll_ui)

    def _drain_auto_log(self):
        while self._auto_queue:
            self._append_colored(self.auto_log, self._auto_queue.pop(0))
            self.auto_log.see("end")

    def _view_recipe_scan(self):
        ctx = getattr(self, "_last_recipe_ctx", None)
        if ctx and self._load_scan_result(ctx):
            self.notebook.select(3)
        else:
            self.auto_status_var.set("Corre primero una receta con escaneo "
                                     "(escaneo-escucha) para ver su espectro.")

    def _recipe_done(self, result):
        self._drain_auto_log()
        ctx = result["contexto"]
        self._last_recipe_ctx = ctx
        if result["ok"]:
            self.auto_status_var.set(
                f"✓ {ctx.get('receta')} terminada · {ctx['freq']} MHz · "
                f"ganancia {ctx['gain']:.1f} dB")
            self.freq_var.set(f"{ctx['freq']:g}")
            self.mode_var.set(ctx["mode"])
            self.gain_var.set(ctx["gain"])
            self.update_panel()
        else:
            self.auto_status_var.set(f"Receta no completada: {result.get('error')}")
        self._runner = None

    def _stop_recipe(self):
        if self._runner is not None:
            self._runner.stop()
            self.auto_status_var.set("Parando la receta…")

    def _copy_auto_cli(self):
        dry = " --dry-run" if self.dry_run_var.get() else ""
        cmd = (f"python3 panel/panel_rf_tkinter.py --auto "
               f"{self.recipe_var.get()}{dry} --salida panel/capturas")
        self.clipboard_clear()
        self.clipboard_append(cmd)
        self.status_var.set("Comando CLI copiado.")

    # -- mapa de bandas ---------------------------------------------------------
    def _draw_map(self):
        c = self.canvas
        c.delete("all")
        self._zones = []
        w = max(c.winfo_width(), 600)
        # HF 3-30 logarítmica
        x0, x1, y = 70, int(w * 0.62), 30
        c.create_text(12, y, text="HF", fill=AMBER, anchor="w", font=("DejaVu Sans", 11, "bold"))
        c.create_line(x0, y, x1, y, fill="#2a4a55", width=3)
        for f in (3, 3.5, 7, 10, 14, 18, 21, 24, 28, 30):
            x = x0 + (math.log10(f / 3) / math.log10(10)) * (x1 - x0)
            c.create_line(x, y - 6, x, y + 6, fill=AMBER)
            c.create_text(x, y + 16, text=f"{f:g}", fill=MUTED, font=("DejaVu Sans", 8))
        c.create_text(x0, 12, text="3–30 MHz SSB/CW/FT8 (clic para sintonizar; <24 MHz pide upconverter)",
                      fill=MUTED, anchor="w", font=("DejaVu Sans", 9))
        self._zones.append((x0, x1, y - 14, y + 14, "HF", None))
        # ISM
        freq, _mode, _gain, _env, _ppm, _off = self._values()
        for i, (f, label, color) in enumerate([(433.92, "433", TEAL), (868.1, "868", MAGENTA),
                                               (915.0, "915", "#b78cff")]):
            bx = int(w * 0.68) + i * int(w * 0.105)
            active = abs(freq - f) < 2
            c.create_rectangle(bx, 12, bx + 78, 56, outline=color, width=3 if active else 1,
                               fill="#14333b" if active else PANEL2)
            c.create_text(bx + 39, 29, text=label, fill=color, font=("DejaVu Sans", 15, "bold"))
            c.create_text(bx + 39, 47, text="MHz", fill=MUTED, font=("DejaVu Sans", 8))
            self._zones.append((bx, bx + 78, 12, 56, f, "NFM" if f > 800 else "AM"))
        if 3 <= freq <= 30:
            x = x0 + (math.log10(freq / 3) / math.log10(10)) * (x1 - x0)
            c.create_polygon(x - 6, y - 16, x + 6, y - 16, x, y - 6, fill=MAGENTA)
        c.create_text(12, 70, text="868 = EU868 · en México LoRa/ISM es 915 (902–928) · solo recepción",
                      fill=MUTED, anchor="w", font=("DejaVu Sans", 9))

    def _map_click(self, event):
        for x0, x1, y0, y1, target, mode in self._zones:
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                if target == "HF":
                    frac = (event.x - x0) / max(x1 - x0, 1)
                    freq = 3 * (10 ** frac)
                    mode = "LSB" if freq < 10 else "USB"
                    self._preset(round(freq, 3), mode, "HF desde el mapa: ajusta fino en GQRX.")
                else:
                    self._preset(target, mode, "Preset ISM desde el mapa.")
                return

    # -- lógica de la vista -------------------------------------------------------
    def _values(self):
        def num(var, default):
            try:
                return float(str(var.get()).replace(",", "."))
            except (ValueError, tk.TclError):
                return default
        freq = min(max(num(self.freq_var, 433.92), 0.1), 1766.0)
        return (freq, self.mode_var.get() if self.mode_var.get() in MODES else "AM",
                nearest_gain(self.gain_var.get()), self.env_var.get(),
                num(self.ppm_var, -9), num(self.offset_var, 0))

    def _preset(self, freq, mode, note):
        self.freq_var.set(f"{freq:g}")
        self.mode_var.set(mode)
        self.note_var.set(note)
        start, _lo, _hi = suggested_gain(freq, mode, self.env_var.get())
        self.gain_var.set(start)
        self.update_panel()

    def _apply_suggested(self):
        freq, mode, _g, env, _p, _o = self._values()
        self.gain_var.set(suggested_gain(freq, mode, env)[0])
        self.update_panel()

    def update_panel(self, snap=True):
        freq, mode, gain, env, ppm, offset = self._values()
        if snap:
            self.gain_var.set(gain)
        self.gain_label.configure(text=f"Ganancia: {gain:.1f} dB (paso real del R828D)")

        def opt(var):
            try:
                return float(str(var.get()).replace(",", "."))
            except ValueError:
                return None
        text = recommendation(freq, mode, gain, env, ppm, offset,
                              noise=opt(self.noise_var), peak=opt(self.peak_var))
        self.result.configure(state="normal")
        self._set_text(self.result, text)
        self.result.configure(state="disabled")

        cmds = build_commands(freq, mode, gain, ppm, offset)
        self._cmds = cmds
        self.commands.configure(state="normal")
        self._set_text(self.commands,
                       "\n".join(f"[{k}] {v}" for k, v in cmds.items()))
        self.commands.configure(state="disabled")
        self._draw_map()
        self._update_filter()
        self._update_calibration()
        self._update_scan()

    def _copy(self, key):
        cmds = getattr(self, "_cmds", {})
        if key is None:
            text = "\n".join(cmds.values())
        elif key in cmds:
            text = cmds[key]
        else:
            self.status_var.set(f"{key} no aplica a esta frecuencia.")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status_var.set("Copiado al portapapeles. Pégalo en la terminal de la HP 205.")

    def _close(self):
        self._stop_live()
        self._stop_listen()
        freq, mode, gain, env, ppm, offset = self._values()
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump({"freq": freq, "mode": mode, "gain": gain, "env": env,
                           "ppm": ppm, "offset": offset,
                           "proto": self.proto_var.get(), "model": self.model_var.get(),
                           "sensor_id": self.sensor_id_var.get(),
                           "channel": self.channel_var.get(),
                           "broker": self.broker_var.get(),
                           "output": self.output_var.get()}, fh)
        except OSError:
            pass
        self.destroy()


def cli_auto(argv):
    """CLI headless del motor: --auto-lista, --auto <receta>, --auto-receta
    <archivo.json>, --auto-systemd <receta> [OnCalendar]. Opciones:
    --dry-run, --salida <dir>, --banda <etiqueta>, --segundos <n>."""
    def opt(name, default=None):
        return argv[argv.index(name) + 1] if name in argv and \
            argv.index(name) + 1 < len(argv) else default

    if "--historial" in argv:
        banda = opt("--historial")
        if banda and banda.startswith("--"):
            banda = None
        hist = HistorialRF(historial_path(opt("--salida", "capturas")))
        resumen = hist.resumen(banda)
        print(f"Historial {banda or 'todas las bandas'}: {resumen['barridos']} barrido(s) "
              f"({resumen['desde']} → {resumen['hasta']}) · línea base "
              f"{resumen['bins_base']} bins, hasta {resumen['muestras_max']} muestras · "
              f"{resumen['anomalias']} anomalía(s)")
        for top in resumen["top"]:
            print(f"  {top['freq']:.4f} MHz · x{top['veces']} · máx {top['nivel_max']:.1f} dB")
        for a in hist.anomalias_recientes(banda, 20):
            print(f"⚠ {a['fecha']} {a['tipo']} {a['freq']:.4f} MHz {a['nivel']:.1f} dB "
                  f"vs base {a['base_nivel']:.1f} dB (Δ {a['delta']:+.1f})")
        return 0
    if "--auto-lista" in argv:
        for name, recipe in RECIPES.items():
            print(f"{name:26s} {recipe['descripcion']}")
        return 0
    if "--auto-systemd" in argv:
        name = opt("--auto-systemd")
        if name not in RECIPES:
            print(f"Receta desconocida: {name}. Usa --auto-lista")
            return 2
        calendar = argv[argv.index("--auto-systemd") + 2] \
            if len(argv) > argv.index("--auto-systemd") + 2 and \
            not argv[argv.index("--auto-systemd") + 2].startswith("--") \
            else "*-*-* 07:00:00"
        service, timer = systemd_units(name, calendar)
        print(f"# ~/.config/systemd/user/panel-rf-{name}.service\n{service}")
        print(f"# ~/.config/systemd/user/panel-rf-{name}.timer\n{timer}")
        print(f"# activar: systemctl --user daemon-reload && "
              f"systemctl --user enable --now panel-rf-{name}.timer")
        return 0

    if "--auto-receta" in argv:
        try:
            recipe = load_recipe_file(opt("--auto-receta"))
        except (OSError, ValueError) as exc:
            print(f"No se pudo cargar la receta: {exc}")
            return 2
    elif "--auto" in argv:
        name = opt("--auto")
        if name not in RECIPES:
            print(f"Receta desconocida: {name}. Usa --auto-lista")
            return 2
        recipe = {"nombre": name, **RECIPES[name]}
    else:
        return None

    context = {}
    if opt("--banda"):
        if opt("--banda") not in SCAN_BANDS:
            print("Banda desconocida. Opciones: " + ", ".join(SCAN_BANDS))
            return 2
        context["banda"] = opt("--banda")
    if opt("--segundos"):
        for step in recipe["pasos"]:
            if "segundos" in step:
                step["segundos"] = int(opt("--segundos"))
    runner = RecipeRunner(context, dry_run="--dry-run" in argv,
                          salida=opt("--salida", "capturas"))
    result = runner.run(recipe)
    return 0 if result["ok"] else 1


def main():
    if "--self-test" in sys.argv:
        return self_test()
    auto_rc = cli_auto(sys.argv[1:])
    if auto_rc is not None:
        return auto_rc
    if tk is None:
        print("Falta Tkinter. En Ubuntu:  sudo apt install python3-tk")
        return 2
    PanelRF(start_tab="media" if "--media" in sys.argv else None).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

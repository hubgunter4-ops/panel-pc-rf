#!/usr/bin/env bash
# Dependencias de bocinas/escucha para el Panel RF Tkinter (HP 205, Ubuntu).
# Uso:  bash dependencias-bocinas.sh            -> solo revisa
#       bash dependencias-bocinas.sh --instalar -> instala con apt (pide sudo)
set -u

check() {
  if command -v "$1" >/dev/null 2>&1; then
    printf '✓ %-14s %s\n' "$1" "$2"
  else
    printf '✗ %-14s falta (%s)\n' "$1" "$2"
    MISSING=1
  fi
}

MISSING=0
echo "== Dependencias de bocinas / escucha =="
check play         "sox — audio rtl_fm -> bocinas (principal)"
check paplay       "pulseaudio-utils — respaldo PulseAudio/PipeWire"
check aplay        "alsa-utils — respaldo ALSA directo"
check pactl        "pulseaudio-utils — ver salidas (sinks)"
check speaker-test "alsa-utils — tono de prueba"
check rtl_fm       "rtl-sdr — demodulación"
check rtl_433      "rtl-433 — sensores 433/868/915"
check rtl_power    "rtl-sdr — escaneo / tiempo real"

if [ "${1:-}" = "--instalar" ]; then
  echo
  echo "== Instalando =="
  sudo apt update
  sudo apt install -y sox alsa-utils pulseaudio-utils rtl-sdr rtl-433
  echo
  exec "$0"
fi

echo
if command -v pactl >/dev/null 2>&1; then
  echo "== Salidas de audio (sinks) =="
  pactl list short sinks || echo "(sin servidor de audio en esta sesión)"
  echo
fi

if [ "$MISSING" = "1" ]; then
  echo "Faltan dependencias. Instala con:"
  echo "  bash dependencias-bocinas.sh --instalar"
  echo "o directo:"
  echo "  sudo apt update && sudo apt install -y sox alsa-utils pulseaudio-utils rtl-sdr rtl-433"
else
  echo "Todo presente. Prueba de tono (880 Hz, 1 s):"
  echo "  play -q -n synth 1 sine 880 gain -12"
  echo "Volumen: alsamixer  ·  salida por defecto: pavucontrol"
fi

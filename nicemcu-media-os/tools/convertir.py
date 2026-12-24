#!/usr/bin/env python3
"""MP4 -> MJPEG 320x240 12fps para NiceMCU; JPG/PNG -> JPG 320x240.
Uso: python3 convertir.py video.mp4 foto.png  -> crea carpeta media/"""
import subprocess, sys, os
os.makedirs("media", exist_ok=True)
for src in sys.argv[1:]:
    base = os.path.splitext(os.path.basename(src))[0]
    ext = os.path.splitext(src)[1].lower()
    if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi"):
        out = f"media/{base}.mjpeg"
        cmd = ["ffmpeg","-y","-i",src,"-vf","fps=12,scale=320:240:force_original_aspect_ratio=decrease,pad=320:240:(ow-iw)/2:(oh-ih)/2",
               "-q:v","6","-an","-f","mjpeg",out]
    else:
        out = f"media/{base}.jpg"
        cmd = ["ffmpeg","-y","-i",src,"-vf","scale=320:240:force_original_aspect_ratio=decrease,pad=320:240:(ow-iw)/2:(oh-ih)/2",
               "-q:v","4",out]
    subprocess.run(cmd, check=True); print("OK", out)
print("Copia la carpeta media/ a la raiz de la SD (exFAT tal cual, no formatear).")

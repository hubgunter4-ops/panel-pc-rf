#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NiceMCU Media OS: unzip + verificacion SHA + respaldo + flasheo (esptool).

Logica sin GUI (probable): el Panel Tkinter la usa en la pestana
"NiceMCU Media OS". No flashea nada por si sola: solo construye comandos;
la GUI pide confirmacion explicita antes de ejecutar respaldo/flasheo.
"""
import base64
import glob
import hashlib
import os
import shutil
import zipfile

# Firmware incluido en el repo como base64 (push_files es UTF-8):
# panel/firmware/frijol-media-os-merged.bin.b64  (+ .sha256)
FIRMWARE_B64 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "firmware", "frijol-media-os-merged.bin.b64")
FLASH_SIZE = "0x400000"          # NiceMCU_32S: 4 MB
MERGED_NAME = "frijol-media-os-merged.bin"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_extract_zip(zip_path, dest_dir):
    """Descomprime con proteccion anti path-traversal y anti zip-bomb basica.

    Devuelve lista de rutas extraidas (relativas). Rechaza entradas que
    escapen de dest_dir, enlaces simbolicos y total > 512 MB.
    """
    dest = os.path.realpath(dest_dir)
    os.makedirs(dest, exist_ok=True)
    out, total = [], 0
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(f"ZIP corrupto en: {bad}")
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Enlace simbolico rechazado: {name}")
            target = os.path.realpath(os.path.join(dest, name))
            if target != dest and not target.startswith(dest + os.sep):
                raise ValueError(f"Ruta fuera de destino rechazada: {name}")
            total += info.file_size
            if total > 512 * 1024 * 1024:
                raise ValueError("ZIP demasiado grande (>512 MB descomprimido)")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 65536)
            out.append(os.path.relpath(target, dest))
    return out


def find_merged_bin(root):
    """Busca el merged.bin dentro de lo descomprimido (o root si es archivo)."""
    if os.path.isfile(root) and root.endswith(".bin"):
        return root
    hits = sorted(glob.glob(os.path.join(root, "**", MERGED_NAME), recursive=True))
    if not hits:
        hits = sorted(glob.glob(os.path.join(root, "**", "*-merged.bin"), recursive=True))
    return hits[0] if hits else None


def materialize_included_firmware(dest_dir):
    """Reconstruye el merged.bin incluido en el repo y verifica su SHA."""
    if not os.path.isfile(FIRMWARE_B64):
        raise FileNotFoundError(f"No esta el firmware incluido: {FIRMWARE_B64}")
    os.makedirs(dest_dir, exist_ok=True)
    target = os.path.join(dest_dir, MERGED_NAME)
    with open(FIRMWARE_B64, "rb") as src, open(target, "wb") as dst:
        for line in src:
            line = line.strip()
            if line:
                dst.write(base64.b64decode(line))
    sha_file = FIRMWARE_B64 + ".sha256"
    expected = None
    if os.path.isfile(sha_file):
        expected = open(sha_file).read().split()[0].strip().lower()
    actual = sha256_file(target)
    if expected and actual != expected:
        raise ValueError(f"SHA no coincide: esperado {expected}, obtenido {actual}")
    return target, actual


def list_serial_ports():
    ports = []
    for pat in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        ports.extend(sorted(glob.glob(pat)))
    return ports


def esptool_cmd():
    for name in ("esptool.py", "esptool"):
        path = shutil.which(name)
        if path:
            return [path]
    return None


def backup_command(port, backup_path):
    tool = esptool_cmd() or ["esptool.py"]
    return tool + ["--chip", "esp32", "--port", port,
                   "read_flash", "0x0", FLASH_SIZE, backup_path]


def flash_command(port, merged_bin):
    tool = esptool_cmd() or ["esptool.py"]
    return tool + ["--chip", "esp32", "--port", port,
                   "write_flash", "0x0", merged_bin]


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "media.zip")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("media/prueba.jpg", b"\xff\xd8fake\xff\xd9")
            z.writestr("nicemcu-media-os/" + MERGED_NAME, b"\xe9" + b"\x00" * 100)
        dest = os.path.join(td, "out")
        got = safe_extract_zip(zp, dest)
        assert "media/prueba.jpg" in got, got
        assert find_merged_bin(dest).endswith(MERGED_NAME)
        # path-traversal rechazado
        zp2 = os.path.join(td, "evil.zip")
        with zipfile.ZipFile(zp2, "w") as z:
            z.writestr("../fuera.txt", b"x")
        try:
            safe_extract_zip(zp2, os.path.join(td, "out2"))
            raise AssertionError("path-traversal no rechazado")
        except ValueError:
            pass
        # comandos
        assert backup_command("/dev/ttyUSB0", "b.bin")[-4:] == ["read_flash", "0x0", FLASH_SIZE, "b.bin"]
        assert flash_command("/dev/ttyUSB0", "m.bin")[-3:] == ["write_flash", "0x0", "m.bin"]
        assert len(sha256_file(zp)) == 64
    print("nicemcu_media self-test OK")


if __name__ == "__main__":
    self_test()

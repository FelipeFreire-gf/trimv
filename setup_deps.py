"""Baixa os binários externos usados pelo TrimV para a pasta ./bin:

* FFmpeg / FFprobe  (exportação e análise dos vídeos)
* libmpv-2.dll      (Windows: motor de reprodução; no Linux usa a libmpv do sistema)

Uso:  python setup_deps.py
"""
from __future__ import annotations

import io
import json
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BIN = ROOT / "bin"

IS_WINDOWS = sys.platform == "win32"
_BTBN = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
# Windows: build "shared" (ffmpeg e ffprobe dividem as DLLs: metade do tamanho do estático).
FFMPEG_URL = _BTBN + ("ffmpeg-master-latest-win64-gpl-shared.zip" if IS_WINDOWS
                      else "ffmpeg-master-latest-linux64-gpl.tar.xz")
EXE = ".exe" if IS_WINDOWS else ""
MPV_RELEASES_API = "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest"

UA = {"User-Agent": "trimv-setup"}


def _download(url: str) -> bytes:
    print(f"  baixando {url}")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        buf = io.BytesIO()
        done = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            buf.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done * 100 // total:3d}%  ({done >> 20} / {total >> 20} MiB)", end="")
        print()
        return buf.getvalue()


def get_ffmpeg() -> None:
    wanted = {"ffmpeg" + EXE, "ffprobe" + EXE}
    marker = BIN / ".ffmpeg-shared"
    if all((BIN / w).exists() for w in wanted) and (marker.exists() or not IS_WINDOWS):
        print("FFmpeg já instalado.")
        return
    print("Instalando FFmpeg...")
    data = _download(FFMPEG_URL)
    if IS_WINDOWS:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                base = name.rsplit("/", 1)[-1]
                if "/bin/" in name and (base in wanted or base.lower().endswith(".dll")):
                    with zf.open(name) as src, open(BIN / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
        marker.write_text("shared")
    else:
        import tarfile
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as tf:
            for m in tf.getmembers():
                base = m.name.rsplit("/", 1)[-1]
                if base in wanted and m.isfile():
                    with tf.extractfile(m) as src, open(BIN / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    (BIN / base).chmod(0o755)
    print("FFmpeg OK.")


def get_libmpv() -> None:
    if not IS_WINDOWS:
        import ctypes.util
        if ctypes.util.find_library("mpv"):
            print("libmpv do sistema encontrada.")
        else:
            print("libmpv não encontrada. Instale pelo gerenciador de pacotes:\n"
                  "  Ubuntu/Debian: sudo apt install libmpv2   (ou libmpv1)\n"
                  "  Fedora:        sudo dnf install mpv-libs\n"
                  "  Arch:          sudo pacman -S mpv")
        return
    if (BIN / "libmpv-2.dll").exists():
        print("libmpv já instalada.")
        return
    print("Instalando libmpv...")
    req = urllib.request.Request(MPV_RELEASES_API, headers=UA)
    with urllib.request.urlopen(req) as resp:
        release = json.load(resp)
    asset = next(
        (a for a in release["assets"]
         if re.match(r"^mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z$", a["name"])),
        None,
    )
    if asset is None:
        sys.exit("Não encontrei o pacote mpv-dev-x86_64 na última release do mpv-winbuild-cmake.")
    data = _download(asset["browser_download_url"])

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        archive = Path(tmp) / "mpv.7z"
        archive.write_bytes(data)
        out = Path(tmp) / "out"
        out.mkdir()
        _extract_7z(archive, out)
        dll = next(out.rglob("libmpv-2.dll"), None)
        if dll is None:
            sys.exit("Falha ao extrair libmpv-2.dll do pacote do mpv.")
        shutil.copy2(dll, BIN / "libmpv-2.dll")
    print("libmpv OK.")


def _extract_7z(archive: Path, dest: Path) -> None:
    """O pacote usa o filtro BCJ2; tenta 7-Zip, depois o tar nativo do Windows."""
    import os
    import subprocess

    candidates = [
        [str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe"),
         "x", "-y", f"-o{dest}", str(archive)],
        [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"),
         "-xf", str(archive), "-C", str(dest)],
    ]
    for cmd in candidates:
        if Path(cmd[0]).exists():
            if subprocess.run(cmd, capture_output=True).returncode == 0:
                return
    sys.exit("Não consegui extrair o .7z. Instale o 7-Zip (https://7-zip.org) e rode de novo.")


def main() -> None:
    BIN.mkdir(exist_ok=True)
    get_ffmpeg()
    get_libmpv()
    print("\nTudo pronto. Rode:  python main.py")


if __name__ == "__main__":
    main()

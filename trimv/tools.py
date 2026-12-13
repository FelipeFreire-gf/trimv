"""Localização dos binários externos e utilidades gerais."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

if getattr(sys, "frozen", False):  # executável empacotado (PyInstaller)
    APP_DIR = Path(sys.executable).resolve().parent
    BIN_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "bin"
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    BIN_DIR = APP_DIR / "bin"

IS_WINDOWS = sys.platform == "win32"

# Extensões oferecidas no diálogo "Abrir". O mpv/FFmpeg abrem muito mais coisa;
# a opção "Todos os arquivos" continua disponível.
VIDEO_EXTS = (
    "mp4 m4v mkv webm avi mov qt wmv asf flv f4v mpg mpeg mpe m2v ts mts m2ts "
    "vob 3gp 3g2 ogv ogm rm rmvb divx xvid dv mxf nut y4m hevc h264 264 265 ivf"
).split()
AUDIO_EXTS = "mp3 m4a aac flac wav ogg opus wma ac3 eac3 dts mka".split()
SUB_EXTS = "srt ass ssa vtt sub idx sup smi sami txt mks".split()

NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def setup_environment() -> None:
    """Prepara o ambiente antes de importar a libmpv e o Qt."""
    if BIN_DIR.is_dir():
        os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(BIN_DIR))
    if not IS_WINDOWS:
        # O vídeo do mpv é embutido pelo ID da janela, o que exige X11 (no Wayland roda via XWayland).
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
        # Usa a libmpv da pasta bin, se houver; senão, a do sistema (apt install libmpv2).
        local = sorted(BIN_DIR.glob("libmpv.so*")) if BIN_DIR.is_dir() else []
        if local:
            import ctypes.util
            orig = ctypes.util.find_library
            ctypes.util.find_library = lambda name: str(local[0]) if name == "mpv" else orig(name)


def reveal_in_file_manager(path: str) -> None:
    """Abre o gerenciador de arquivos mostrando o arquivo."""
    if IS_WINDOWS:
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", str(Path(path).parent)])


def libmpv_install_hint() -> str:
    if IS_WINDOWS:
        return "Rode no terminal:\n    python setup_deps.py"
    return ("Instale a libmpv pelo gerenciador de pacotes:\n"
            "    Ubuntu/Debian/Mint:  sudo apt install libmpv2   (ou libmpv1)\n"
            "    Fedora:              sudo dnf install mpv-libs\n"
            "    Arch/Manjaro:        sudo pacman -S mpv")


def find_binary(name: str) -> str | None:
    exe = name + (".exe" if sys.platform == "win32" else "")
    local = BIN_DIR / exe
    if local.exists():
        return str(local)
    return shutil.which(name)


def ffmpeg_path() -> str | None:
    return find_binary("ffmpeg")


def ffprobe_path() -> str | None:
    return find_binary("ffprobe")


def fmt_time(seconds: float, ms: bool = True) -> str:
    if seconds is None or seconds != seconds:  # None ou NaN
        seconds = 0.0
    seconds = max(0.0, seconds)
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, msec = divmod(rem, 1000)
    if ms:
        return f"{h:02d}:{m:02d}:{s:02d}.{msec:03d}"
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"

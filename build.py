"""Gera o pacote distribuível do TrimV para o sistema atual (Windows ou Linux).

Uso:  python build.py            -> dist/TrimV-<versão>-<sistema>-x64.(zip|tar.gz)
      python build.py --selftest -> idem, e roda o autoteste no executável gerado

Requer: pip install -r requirements.txt pyinstaller
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
IS_WINDOWS = sys.platform == "win32"
EXE = ".exe" if IS_WINDOWS else ""
SEP = ";" if IS_WINDOWS else ":"


def version() -> str:
    ns: dict = {}
    exec((ROOT / "trimv" / "__init__.py").read_text(encoding="utf-8"), ns)
    return ns["__version__"]


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def build() -> Path:
    run([sys.executable, "setup_deps.py"])

    binaries = [f"bin/ffmpeg{EXE}", f"bin/ffprobe{EXE}"]
    if IS_WINDOWS:
        # libmpv-2.dll + DLLs do FFmpeg shared (avcodec, avformat...). No Linux a libmpv vem do sistema.
        binaries += [f"bin/{p.name}" for p in sorted((ROOT / "bin").glob("*.dll"))]

    args = [
        sys.executable, "-m", "PyInstaller", "main.py",
        "--name", "TrimV", "--onedir", "--windowed", "--noconfirm", "--clean",
        "--add-data", f"assets{SEP}assets",
        # Módulos do Qt que o app não usa (deixa o pacote bem menor).
        *sum((["--exclude-module", m] for m in (
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml",
            "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization",
            "PySide6.QtMultimedia", "PySide6.QtPdf", "PySide6.QtSql", "PySide6.QtTest", "tkinter")), []),
    ]
    for b in binaries:
        args += ["--add-binary", f"{b}{SEP}bin"]
    if IS_WINDOWS:
        args += ["--icon", "assets/trimv.ico"]
    run(args)

    app_dir = DIST / "TrimV"
    # O PyInstaller copia as DLLs do FFmpeg uma segunda vez (dependências do ffmpeg.exe) para fora
    # de bin/. Só a cópia em bin/ é usada: remove as duplicadas (~180 MB).
    internal = app_dir / "_internal"
    for dup in internal.glob("*"):
        if dup.is_file() and (internal / "bin" / dup.name).exists():
            dup.unlink()
    for f in ("README.md", "LICENSE", "THIRD_PARTY.md"):
        shutil.copy2(ROOT / f, app_dir / f)
    if not IS_WINDOWS:
        for f in ("trimv.desktop", "install.sh"):
            shutil.copy2(ROOT / "packaging" / "linux" / f, app_dir / f)
        (app_dir / "install.sh").chmod(0o755)
        shutil.copy2(ROOT / "assets" / "trimv.png", app_dir / "trimv.png")
    return app_dir


def archive(app_dir: Path) -> Path:
    name = f"TrimV-{version()}-{'windows' if IS_WINDOWS else 'linux'}-x64"
    if IS_WINDOWS:
        out = DIST / f"{name}.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for p in sorted(app_dir.rglob("*")):
                zf.write(p, Path("TrimV") / p.relative_to(app_dir))
    else:
        out = DIST / f"{name}.tar.gz"
        with tarfile.open(out, "w:gz") as tf:
            tf.add(app_dir, arcname="TrimV")
    print(f"\nPacote gerado: {out}  ({out.stat().st_size / 1048576:.1f} MB)")
    return out


def selftest(app_dir: Path) -> None:
    exe = app_dir / f"TrimV{EXE}"
    print(f"\nAutoteste: {exe} --selftest", flush=True)
    code = subprocess.run([str(exe), "--selftest"], timeout=120).returncode
    if code != 0:
        sys.exit(f"Autoteste FALHOU (código {code})")
    print("Autoteste OK")


if __name__ == "__main__":
    app = build()
    if "--selftest" in sys.argv:
        selftest(app)
    archive(app)
